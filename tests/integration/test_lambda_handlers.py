"""The Lambda functions against a real PostgreSQL, invoked as Lambda would.

Each uses its own engine, as on AWS, so this runs on a database of its own,
dropped afterwards. After every invocation no connection may stay open: on
AWS one would keep Aurora from pausing.
"""

from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, inspect, make_url, text

from stockpilot import lambda_handlers
from stockpilot.core.config import Settings
from stockpilot.core.logging import configure_logging
from tests.integration.conftest import PROJECT_ROOT

pytestmark = pytest.mark.integration

CONTEXT = SimpleNamespace(aws_request_id="request-1")


@pytest.fixture
def empty_database(
    postgres_url: str, migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """A new database, not migrated, that the functions find in DATABASE_URL."""
    name = f"lambda_{uuid4().hex[:12]}"
    admin = migrated_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    url = make_url(postgres_url).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setenv("LAMBDA_TASK_ROOT", str(PROJECT_ROOT))
    # A new execution environment: settings are read again.
    monkeypatch.setattr(lambda_handlers, "_settings", None)
    try:
        yield url
    finally:
        configure_logging(Settings(_env_file=None))
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


def _open_connections(url: str, engine: Engine) -> int:
    query = text("SELECT count(*) FROM pg_stat_activity WHERE datname = :name")
    with engine.connect() as connection:
        return int(connection.scalar(query, {"name": make_url(url).database}) or 0)


def test_the_task_function_migrates_an_empty_database(
    empty_database: str, migrated_engine: Engine
) -> None:
    result = lambda_handlers.task({"task": "migrate"}, CONTEXT)

    assert result == {"task": "migrate", "exit_code": 0}
    engine = create_engine(empty_database)
    try:
        assert "agent_runs" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
    assert _open_connections(empty_database, migrated_engine) == 0


def test_the_agent_function_runs_a_task_once_and_leaves_nothing_open(
    empty_database: str, migrated_engine: Engine
) -> None:
    lambda_handlers.task({"task": "migrate"}, CONTEXT)
    engine = create_engine(empty_database)
    try:
        with engine.begin() as connection:
            run_id = connection.scalar(
                text(
                    "INSERT INTO agent_runs (status, trigger, request, llm_provider, llm_model,"
                    " tool_calls, submissions, model_calls, input_tokens, output_tokens)"
                    " VALUES ('running', 'api', '{}', 'google_genai', 'gemini', '[]', '[]',"
                    " 0, 0, 0) RETURNING id"
                )
            )
        task = {"action": "execute", "run_id": run_id}

        # tests/conftest.py leaves the AI key empty: the run fails, and says why.
        first = lambda_handlers.agent(task, CONTEXT)
        again = lambda_handlers.agent(task, CONTEXT)  # Lambda delivered it twice

        with engine.connect() as connection:
            error = connection.scalar(
                text("SELECT error FROM agent_runs WHERE id = :id"), {"id": run_id}
            )
    finally:
        engine.dispose()
    assert first == again == {"action": "execute", "run_id": run_id, "status": "failed"}
    assert str(error).startswith("LlmNotConfiguredError: GOOGLE_API_KEY is not set")
    assert _open_connections(empty_database, migrated_engine) == 0
