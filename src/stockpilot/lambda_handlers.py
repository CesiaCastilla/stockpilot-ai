"""Entry points of the three Lambda functions, all in one image.

- api: the FastAPI app, behind a Function URL that only signed requests reach.
- agent: one agent run, started or resumed; the API invokes it asynchronously.
- task: the scheduled jobs, the migrations and the seed.

Each function's image command names its handler, for example
"stockpilot.lambda_handlers.api". Nothing connects to the database at import
or between invocations: an open connection keeps Aurora from pausing.
"""

import os
from pathlib import Path
from typing import Any, Literal

import structlog
from alembic import command
from alembic.config import Config
from mangum import Mangum
from pydantic import BaseModel, ConfigDict, SecretStr

from stockpilot.agents.llm import build_chat_model
from stockpilot.agents.runtime import agent_runtime
from stockpilot.core.config import Settings
from stockpilot.core.logging import configure_logging
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.integrations.aws import read_secure_parameter
from stockpilot.main import create_app
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.workflows import daily_detection, sync_dealer_locations

logger = structlog.get_logger(__name__)

_settings: Settings | None = None
# The app, with the settings it was built from.
_api: tuple[Settings, Mangum] | None = None


def settings() -> Settings:
    """The settings of this execution environment, read on its first invocation.

    The AI key comes from Parameter Store when only its parameter is given.
    If it cannot be read, the function goes on without it (the API answers
    everything except starting a run) and tries again on the next invocation.
    """
    global _settings
    if _settings is not None:
        return _settings
    loaded = Settings()
    key = loaded.google_api_key
    if loaded.google_api_key_parameter and not (key and key.get_secret_value().strip()):
        try:
            value = read_secure_parameter(loaded.google_api_key_parameter, loaded)
        except ExternalServiceError as error:
            configure_logging(loaded)
            logger.error("google_api_key_unavailable", error=str(error))
            return loaded
        loaded = loaded.model_copy(update={"google_api_key": SecretStr(value)})
    _settings = loaded
    return loaded


def api(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Mangum turns the Function URL's event into a request for FastAPI.

    It runs the app's lifespan around every invocation, so the engine and the
    checkpointer are closed after each request: nothing stays connected while
    Lambda freezes the environment between requests.
    """
    global _api
    current = settings()
    # Built again while the settings are not final (the key could not be read).
    if _api is None or _api[0] is not current:
        _api = (current, Mangum(create_app(current), lifespan="on"))
    return _api[1](event, context)


def agent(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Run the AgentRunTask that the API queued. The function has no retries:
    a failed run is recorded as failed, not tried again."""
    task = AgentRunTask.model_validate(event)
    current = settings()
    configure_logging(current)
    with (
        structlog.contextvars.bound_contextvars(correlation_id=context.aws_request_id),
        agent_runtime(current) as runtime,
    ):
        run = runtime.runs.perform(task, lambda: build_chat_model(current))
    return {
        "action": task.action,
        "run_id": task.run_id,
        "status": run.status.value if run is not None else None,
    }


class TaskEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: Literal["sync_dealer_locations", "daily_detection", "migrate", "seed"]


class TaskFailedError(Exception):
    """Raised so Lambda records the invocation as failed: it shows in the
    function's Errors metric, and in the schedule's failed invocations."""


def task(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Run one job, as the scheduler or a person asks:
    {"task": "daily_detection"}, or "sync_dealer_locations", "migrate", "seed"."""
    name = TaskEvent.model_validate(event).task
    current = settings()
    if name == "sync_dealer_locations":
        exit_code = sync_dealer_locations.run(current)
    elif name == "daily_detection":
        exit_code = daily_detection.run(current)
    elif name == "migrate":
        exit_code = _migrate(current)
    else:
        exit_code = _seed()
    if exit_code != 0:
        raise TaskFailedError(f"{name} failed with exit code {exit_code}: see its logs")
    return {"task": name, "exit_code": 0}


def _migrate(current: Settings) -> int:
    root = Path(os.environ.get("LAMBDA_TASK_ROOT", "."))
    config = Config(file_=root / "alembic.ini", toml_file=root / "pyproject.toml")
    # A "%" in the URL would be read as interpolation by alembic.ini's parser.
    config.set_main_option("sqlalchemy.url", current.database_url.replace("%", "%%"))
    command.upgrade(config, "head")
    return 0


def _seed() -> int:
    # Imported here: it is a script next to the package, not part of it.
    from scripts.seed import main

    # Never with --reset: wiping the data on AWS is done by hand, on purpose.
    return main([])
