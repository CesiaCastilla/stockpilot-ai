"""SQLAlchemy engine and session wiring, and IAM authentication for Aurora.

With IAM authentication there is no database password: every new connection
signs a token with the AWS credentials of whoever runs the code (the Lambda
role, or a person's login). A token is valid for 15 minutes, but only to open
a connection: one already open keeps working, so each new connection gets its
own token and nothing needs refreshing.
"""

from collections.abc import Callable, Iterator, Mapping
from typing import Any

import boto3
import certifi
from fastapi import Request
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from stockpilot.core.config import Settings

# Host, port and user in; a password for that connection out.
TokenProvider = Callable[[str, int, str], str]

POSTGRES_PORT = 5432


def rds_token_provider(region: str | None) -> TokenProvider:
    """Tokens signed by AWS's RDS client. Signing is done locally, without a
    call to AWS, so a token costs no request and adds no latency.

    The client is created once: creating it reads the credentials, which is
    the slow part. None as the region leaves it to boto3 (AWS_DEFAULT_REGION).
    """
    client = boto3.client("rds", region_name=region)

    def token(host: str, port: int, user: str) -> str:
        return client.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user)

    return token


def database_token_provider(settings: Settings) -> TokenProvider | None:
    """The provider the settings ask for: None means a password in the URL."""
    return rds_token_provider(settings.aws_region) if settings.database_iam_auth else None


def iam_connect_params(params: Mapping[str, Any], token_provider: TokenProvider) -> dict[str, Any]:
    """What a connection needs on top of its URL to authenticate with a token.

    A token travels as the password, so the connection must be encrypted and
    the server's certificate checked: verify-full unless the URL says otherwise.
    The CA bundle is certifi's, not the system's, because psycopg's binary
    package brings its own OpenSSL, which does not find the system's bundle;
    Aurora's certificate comes from Amazon's public CA, which certifi includes.
    """
    host, user = params.get("host"), params.get("user")
    if not host or not user:
        raise ValueError("IAM authentication needs a host and a user in DATABASE_URL")
    port = int(params.get("port") or POSTGRES_PORT)
    return {
        "password": token_provider(host, port, user),
        "sslmode": params.get("sslmode", "verify-full"),
        "sslrootcert": params.get("sslrootcert", certifi.where()),
    }


def use_iam_auth(engine: Engine, token_provider: TokenProvider) -> None:
    """Gives every new connection of the engine a fresh token."""

    @event.listens_for(engine, "do_connect")
    def _sign_token(
        dialect: Any, connection_record: Any, cargs: Any, cparams: dict[str, Any]
    ) -> None:
        cparams.update(iam_connect_params(cparams, token_provider))


def build_engine(settings: Settings, token_provider: TokenProvider | None = None) -> Engine:
    """The application's engine. Tests pass a token provider of their own;
    otherwise the settings decide between a password and IAM tokens."""
    # create_engine does not connect yet: the first query opens the first connection.
    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.database_connect_timeout},
    )
    token_provider = token_provider or database_token_provider(settings)
    if token_provider is not None:
        use_iam_auth(engine, token_provider)
    return engine


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    with session_factory() as session:
        yield session
