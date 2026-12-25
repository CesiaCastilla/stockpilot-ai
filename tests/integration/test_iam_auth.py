"""IAM authentication wiring against a real PostgreSQL.

AWS is not needed to test it: the URL has no password, and a fake token
provider hands out the container's password as the token. Connecting proves
the token reached the server, the same way Aurora would receive it.
"""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url, text
from sqlalchemy.exc import OperationalError

from stockpilot.agents.checkpoints import CheckpointStore
from stockpilot.core import database
from stockpilot.core.config import Settings, get_settings
from stockpilot.core.database import build_engine
from tests.integration.conftest import PROJECT_ROOT

pytestmark = pytest.mark.integration


class ContainerTokens:
    """Hands out the container's password as the token, and records each request."""

    def __init__(self, password: str) -> None:
        self.password = password
        self.calls: list[tuple[str, int, str]] = []

    def __call__(self, host: str, port: int, user: str) -> str:
        self.calls.append((host, port, user))
        return self.password


@pytest.fixture
def tokens(postgres_url: str) -> ContainerTokens:
    return ContainerTokens(make_url(postgres_url).password or "")


@pytest.fixture
def url_without_password(postgres_url: str) -> str:
    # Built anew: URL.set(password=None) would keep the password, None meaning "unchanged".
    # The container has no TLS; Aurora's URL leaves sslmode out and gets verify-full.
    url = make_url(postgres_url)
    without_password = URL.create(
        url.drivername,
        username=url.username,
        host=url.host,
        port=url.port,
        database=url.database,
        query={"sslmode": "disable"},
    )
    assert without_password.password is None
    return without_password.render_as_string(hide_password=False)


def _expected_call(postgres_url: str) -> tuple[str, int, str]:
    url = make_url(postgres_url)
    assert url.host is not None and url.port is not None and url.username is not None
    return (url.host, url.port, url.username)


def test_without_a_token_the_database_refuses_the_connection(url_without_password: str) -> None:
    engine = build_engine(Settings(_env_file=None, database_url=url_without_password))
    try:
        with pytest.raises(OperationalError), engine.connect():
            pass
    finally:
        engine.dispose()


def test_the_engine_connects_with_a_token_per_new_connection(
    postgres_url: str, url_without_password: str, tokens: ContainerTokens
) -> None:
    engine = build_engine(Settings(_env_file=None, database_url=url_without_password), tokens)
    try:
        with engine.connect() as first, engine.connect() as second:
            assert first.scalar(text("SELECT 1")) == 1
            assert second.scalar(text("SELECT 1")) == 1
        # Back in the pool: reusing an open connection needs no new token.
        with engine.connect() as again:
            again.scalar(text("SELECT 1"))
    finally:
        engine.dispose()

    assert tokens.calls == [_expected_call(postgres_url)] * 2


def test_the_checkpointer_pool_connects_with_tokens(
    postgres_url: str, url_without_password: str, tokens: ContainerTokens
) -> None:
    store = CheckpointStore(url_without_password, tokens)
    try:
        store.saver()  # opens the pool and creates LangGraph's tables
    finally:
        store.close()

    assert tokens.calls
    assert set(tokens.calls) == {_expected_call(postgres_url)}


@pytest.fixture
def iam_settings(monkeypatch: pytest.MonkeyPatch, tokens: ContainerTokens) -> Iterator[None]:
    """DATABASE_IAM_AUTH on for code that reads get_settings(), with the
    container's tokens in place of AWS's."""
    monkeypatch.setenv("DATABASE_IAM_AUTH", "true")
    monkeypatch.setattr(database, "rds_token_provider", lambda region: tokens)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("iam_settings", "migrated_engine")
def test_migrations_connect_with_tokens(
    postgres_url: str, url_without_password: str, tokens: ContainerTokens
) -> None:
    config = Config(file_=PROJECT_ROOT / "alembic.ini", toml_file=PROJECT_ROOT / "pyproject.toml")
    config.set_main_option("sqlalchemy.url", url_without_password)

    command.upgrade(config, "head")  # already there: it only connects and checks

    assert tokens.calls == [_expected_call(postgres_url)]
