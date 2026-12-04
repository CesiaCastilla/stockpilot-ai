"""Running a run once, whoever delivers its task: Lambda may deliver it twice,
and a launch can fail after the task was queued."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from stockpilot.domain.agent_runs import AgentRunOutcome, AgentRunStatus, AgentRunTrigger
from stockpilot.models import AgentRun
from stockpilot.repositories.agent_runs import AgentRunRepository
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.services.agent_runs import AgentRunService
from tests.fakes import says, scripted

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


class CountingModel:
    """A model factory that answers "nothing to move" and counts its uses."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> BaseChatModel:
        self.calls += 1
        return scripted(says("Nothing to move."))


@pytest.fixture
def service(session_factory: Callable[[], Session]) -> AgentRunService:
    checkpointer = InMemorySaver()
    return AgentRunService(
        session_factory,
        [],
        checkpointer=lambda: checkpointer,
        clock=lambda: NOW,
        max_model_calls=10,
    )


def _run(session: Session, status: AgentRunStatus = AgentRunStatus.RUNNING) -> AgentRun:
    run = AgentRun(
        status=status,
        trigger=AgentRunTrigger.API,
        request={},
        llm_provider="fake",
        llm_model="fake",
        tool_calls=[],
        submissions=[],
    )
    if status is AgentRunStatus.FAILED:
        run.error, run.finished_at = "earlier failure", NOW
    session.add(run)
    session.flush()
    return run


def test_a_run_is_executed_once_however_many_times_it_arrives(
    db_session: Session, service: AgentRunService
) -> None:
    run = _run(db_session)
    model = CountingModel()

    first = service.execute(run.id, model)
    with capture_logs() as logs:
        second = service.execute(run.id, model)

    assert model.calls == 1
    assert first.status is second.status is AgentRunStatus.COMPLETED
    assert second.outcome is AgentRunOutcome.NO_PROPOSAL
    assert second.started_at == NOW
    assert [log["event"] for log in logs] == ["agent_run_already_started"]


def test_the_start_is_claimed_only_by_the_first(db_session: Session) -> None:
    run = _run(db_session)
    runs = AgentRunRepository(db_session)

    assert runs.claim_start(run.id, NOW) is True
    assert runs.claim_start(run.id, NOW) is False


@pytest.mark.parametrize("status", [AgentRunStatus.WAITING, AgentRunStatus.FAILED])
def test_only_a_running_run_can_be_started(db_session: Session, status: AgentRunStatus) -> None:
    run = _run(db_session, status)

    assert AgentRunRepository(db_session).claim_start(run.id, NOW) is False


def test_a_run_that_was_not_launched_is_failed_and_never_executed(
    db_session: Session, service: AgentRunService
) -> None:
    run = _run(db_session)
    model = CountingModel()

    failed = service.fail_unlaunched(run.id, "AccessDeniedException")
    # The task arrives anyway: a launch can fail after Lambda queued it.
    service.execute(run.id, model)

    assert failed is not None
    db_session.refresh(run)
    assert run.status is AgentRunStatus.FAILED
    assert run.error == "Not launched: AccessDeniedException"
    assert run.finished_at == NOW
    assert model.calls == 0


def test_a_run_the_agent_already_started_is_not_failed(
    db_session: Session, service: AgentRunService
) -> None:
    run = _run(db_session)
    AgentRunRepository(db_session).claim_start(run.id, NOW)

    assert service.fail_unlaunched(run.id, "read timeout") is None
    db_session.refresh(run)
    assert run.status is AgentRunStatus.RUNNING


def test_failing_a_missing_or_finished_run_does_nothing(
    db_session: Session, service: AgentRunService
) -> None:
    finished = _run(db_session, AgentRunStatus.FAILED)

    assert service.fail_unlaunched(finished.id, "x") is None
    assert service.fail_unlaunched(10**9, "x") is None
    db_session.refresh(finished)
    assert finished.error == "earlier failure"


def test_a_task_does_what_its_action_says(db_session: Session, service: AgentRunService) -> None:
    run = _run(db_session)
    model = CountingModel()

    executed = service.perform(AgentRunTask(action="execute", run_id=run.id), model)
    # Not waiting for people: there is nothing to resume.
    resumed = service.perform(AgentRunTask(action="resume", run_id=run.id), model)

    assert executed is not None and executed.status is AgentRunStatus.COMPLETED
    assert resumed is None
    assert model.calls == 1
