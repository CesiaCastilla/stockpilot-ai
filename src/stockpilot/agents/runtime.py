"""What an agent run needs outside the API, opened and closed together.

Used by the daily detection and by the agent's Lambda function. Everything is
closed on the way out: on AWS, a connection left open after an invocation
keeps Aurora from pausing, and the database would be billed all day.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from stockpilot.agents.checkpoints import CheckpointStore
from stockpilot.agents.tools import build_tool_context, build_tools
from stockpilot.core.config import Settings
from stockpilot.core.database import build_engine, build_session_factory, database_token_provider
from stockpilot.integrations.http import build_http_client
from stockpilot.services.agent_runs import AgentRunService


@dataclass(frozen=True)
class AgentRuntime:
    session_factory: Callable[[], Session]
    runs: AgentRunService


def now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def agent_runtime(settings: Settings) -> Iterator[AgentRuntime]:
    """Opens nothing yet: the first query, tool call or checkpoint connects."""
    tokens = database_token_provider(settings)
    engine = build_engine(settings, tokens)
    checkpoints = CheckpointStore(settings.database_url, tokens)
    try:
        session_factory = build_session_factory(engine)
        with build_http_client(settings) as http:
            runs = AgentRunService(
                session_factory,
                build_tools(build_tool_context(settings, session_factory, http)),
                checkpointer=checkpoints.saver,
                clock=now,
                max_model_calls=settings.agent_max_model_calls,
            )
            yield AgentRuntime(session_factory, runs)
    finally:
        checkpoints.close()
        engine.dispose()
