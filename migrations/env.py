"""Alembic environment.

The database URL comes from the app Settings (DATABASE_URL), so the API and
the migrations always point to the same database, and authenticate the same
way (a password, or IAM tokens on AWS). Tests can override the URL with
config.set_main_option("sqlalchemy.url", ...).
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from stockpilot.agents.checkpoints import skip_checkpoint_tables
from stockpilot.core.config import get_settings
from stockpilot.core.database import database_token_provider, use_iam_auth
from stockpilot.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of running it (alembic upgrade --sql)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        include_object=skip_checkpoint_tables,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    token_provider = database_token_provider(get_settings())
    if token_provider is not None:
        use_iam_auth(engine, token_provider)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=skip_checkpoint_tables,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
