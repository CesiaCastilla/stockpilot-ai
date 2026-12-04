"""IAM authentication for Aurora, without a database or AWS."""

import socket
from typing import Any

import certifi
import pytest

from stockpilot.core.config import Settings
from stockpilot.core.database import (
    database_token_provider,
    iam_connect_params,
    rds_token_provider,
)


class RecordingTokens:
    """A token provider that remembers what it was asked for."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, str]] = []

    def __call__(self, host: str, port: int, user: str) -> str:
        self.calls.append((host, port, user))
        return f"token-{len(self.calls)}"


def test_the_token_is_the_password_of_that_host_port_and_user() -> None:
    tokens = RecordingTokens()

    params = iam_connect_params(
        {"host": "aurora.example.com", "port": 5433, "user": "stockpilot"}, tokens
    )

    assert params["password"] == "token-1"
    assert tokens.calls == [("aurora.example.com", 5433, "stockpilot")]


def test_every_connection_gets_a_new_token() -> None:
    tokens = RecordingTokens()
    url_params = {"host": "aurora.example.com", "user": "stockpilot"}

    first = iam_connect_params(url_params, tokens)["password"]
    second = iam_connect_params(url_params, tokens)["password"]

    assert first != second


@pytest.mark.parametrize("port", [None, "", "6543"])
def test_the_port_defaults_to_postgres_and_may_come_as_text(port: str | None) -> None:
    tokens = RecordingTokens()
    params: dict[str, Any] = {"host": "aurora.example.com", "user": "stockpilot"}
    if port is not None:
        params["port"] = port

    iam_connect_params(params, tokens)

    assert tokens.calls[0][1] == (int(port) if port else 5432)


def test_tls_is_required_and_checked_against_certifi_by_default() -> None:
    params = iam_connect_params({"host": "h", "user": "u"}, RecordingTokens())

    assert params["sslmode"] == "verify-full"
    assert params["sslrootcert"] == certifi.where()


def test_the_url_can_choose_its_own_tls_settings() -> None:
    url_params = {"host": "h", "user": "u", "sslmode": "require", "sslrootcert": "/ca.pem"}

    params = iam_connect_params(url_params, RecordingTokens())

    assert params["sslmode"] == "require"
    assert params["sslrootcert"] == "/ca.pem"


@pytest.mark.parametrize("missing", ["host", "user"])
def test_a_token_needs_a_host_and_a_user(missing: str) -> None:
    url_params = {"host": "h", "user": "u"}
    del url_params[missing]
    tokens = RecordingTokens()

    with pytest.raises(ValueError, match="needs a host and a user"):
        iam_connect_params(url_params, tokens)
    assert tokens.calls == []


def test_rds_tokens_are_signed_locally_for_that_database(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args: object) -> None:
        raise AssertionError("signing a token must not call AWS")

    monkeypatch.setattr(socket.socket, "connect", no_network)

    token = rds_token_provider("us-east-2")("aurora.example.com", 5432, "stockpilot")

    assert token.startswith("aurora.example.com:5432/?Action=connect&DBUser=stockpilot&")
    # Signed for RDS in that region, with the test's made-up key, for 15 minutes.
    assert "X-Amz-Credential=testing%2F" in token
    assert "%2Fus-east-2%2Frds-db%2Faws4_request" in token
    assert "X-Amz-Expires=900" in token


def test_passwords_are_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_IAM_AUTH")

    assert database_token_provider(Settings(_env_file=None)) is None


def test_the_settings_turn_iam_tokens_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_IAM_AUTH", "true")
    # Lambda sets this variable itself.
    monkeypatch.setenv("AWS_REGION", "us-east-2")

    settings = Settings(_env_file=None)
    tokens = database_token_provider(settings)

    assert settings.aws_region == "us-east-2"
    assert tokens is not None
    assert "%2Fus-east-2%2Frds-db%2F" in tokens("h", 5432, "u")
