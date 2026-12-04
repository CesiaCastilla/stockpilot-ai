"""Agent runs. Starting one answers at once; the agent works in the background."""

from typing import Any

from fastapi import APIRouter, Depends, status

from stockpilot.api.dependencies import (
    AgentRunServiceDep,
    RunLauncherDep,
    SettingsDep,
    get_chat_model,
)
from stockpilot.api.params import Limit, Offset
from stockpilot.domain.agent_runs import AgentRunTrigger
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.schemas.agent_runs import AgentRunRead, AgentRunRequest, AgentRunTask
from stockpilot.schemas.common import DatabaseId, ErrorResponse, Page

router = APIRouter(prefix="/agent/runs", tags=["agent"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Run not found"},
}


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "The run could not be launched: it is recorded as failed",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "No AI model configured",
        },
    },
    # Checked before the run is recorded: without a model it could only fail.
    dependencies=[Depends(get_chat_model)],
)
def start_agent_run(
    payload: AgentRunRequest,
    service: AgentRunServiceDep,
    launcher: RunLauncherDep,
    settings: SettingsDep,
) -> AgentRunRead:
    """Start a run and answer with it, still running. Follow it with GET /agent/runs/{id}.

    The transfers it proposes appear in /transfer-orders as pending, and the run
    waits (status "waiting") until every one is approved or rejected. Then it
    resumes by itself: for rejected ones it may propose a replacement, once."""
    run = service.start(
        payload,
        trigger=AgentRunTrigger.API,
        provider=settings.llm_provider,
        model=settings.llm_model,
    )
    # A model call can take many seconds: the response does not wait for it.
    try:
        launcher.launch(AgentRunTask(action="execute", run_id=run.id))
    except ExternalServiceError as error:
        service.fail_unlaunched(run.id, error.reason)
        raise
    return AgentRunRead.model_validate(run)


@router.get("")
def list_agent_runs(
    service: AgentRunServiceDep, limit: Limit = 50, offset: Offset = 0
) -> Page[AgentRunRead]:
    """Newest first."""
    items, total = service.search(limit=limit, offset=offset)
    return Page(
        items=[AgentRunRead.model_validate(r) for r in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{run_id}", responses=_NOT_FOUND)
def get_agent_run(run_id: DatabaseId, service: AgentRunServiceDep) -> AgentRunRead:
    return AgentRunRead.model_validate(service.get(run_id))
