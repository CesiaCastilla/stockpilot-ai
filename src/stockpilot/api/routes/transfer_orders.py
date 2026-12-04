"""Transfer orders: proposed by the agent or by a person, decided by a person."""

from typing import Any

import structlog
from fastapi import APIRouter, status

from stockpilot.agents.launchers import RunLauncher
from stockpilot.api.dependencies import RunLauncherDep, TransferServiceDep
from stockpilot.api.params import Limit, Offset
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.domain.transfers import TransferOrderStatus
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.schemas.common import DatabaseId, ErrorResponse, Page
from stockpilot.schemas.transfers import (
    TransferErrorResponse,
    TransferOrderRead,
    TransferProposal,
    TransferRejection,
)

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/transfer-orders", tags=["transfer orders"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Order not found"},
}
_ERRORS: dict[int | str, dict[str, Any]] = {
    **_NOT_FOUND,
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": "Already decided, or it can no longer be executed "
        "(then with the broken rules, as in POST)",
    },
}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_409_CONFLICT: {
            "model": TransferErrorResponse,
            "description": "It breaks transfer rules: every one it breaks",
        }
    },
)
def propose_transfer_order(
    payload: TransferProposal, service: TransferServiceDep
) -> TransferOrderRead:
    """Propose a transfer by hand. The same rules as for the agent's proposals
    check it, and it waits as pending until someone approves or rejects it.

    409, not 422: the request is well formed, but the network does not allow
    it now (the unit is reserved, the yard is full)."""
    return TransferOrderRead.model_validate(service.propose(payload))


@router.get("")
def list_transfer_orders(
    service: TransferServiceDep,
    status: TransferOrderStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[TransferOrderRead]:
    """Oldest first."""
    items, total = service.search(status=status, limit=limit, offset=offset)
    return Page(
        items=[TransferOrderRead.model_validate(o) for o in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{order_id}", responses=_NOT_FOUND)
def get_transfer_order(order_id: DatabaseId, service: TransferServiceDep) -> TransferOrderRead:
    return TransferOrderRead.model_validate(service.get(order_id))


@router.post("/{order_id}/approve", responses=_ERRORS)
def approve_transfer_order(
    order_id: DatabaseId,
    service: TransferServiceDep,
    launcher: RunLauncherDep,
) -> TransferOrderRead:
    """The rules are checked again and the unit leaves for its destination.
    If it was the agent run's last pending order, the run resumes."""
    order = service.approve(order_id)
    _resume_its_run(order.agent_run_id, launcher)
    return TransferOrderRead.model_validate(order)


@router.post("/{order_id}/reject", responses=_ERRORS)
def reject_transfer_order(
    order_id: DatabaseId,
    payload: TransferRejection,
    service: TransferServiceDep,
    launcher: RunLauncherDep,
) -> TransferOrderRead:
    """The unit does not move and can be proposed again. The agent reads the
    reason, and may propose a replacement once the run's orders are all decided."""
    order = service.reject(order_id, payload.reason)
    _resume_its_run(order.agent_run_id, launcher)
    return TransferOrderRead.model_validate(order)


def _resume_its_run(run_id: int | None, launcher: RunLauncher) -> None:
    """Launched after every decision; only the last one of the run resumes it.

    The decision is already saved, so a launch that fails does not fail the
    request. The run stays waiting, without the replacements it could have
    proposed; the error is logged (see docs/runbooks/reprocess-an-agent-run.md).
    """
    if run_id is None:
        return
    try:
        launcher.launch(AgentRunTask(action="resume", run_id=run_id))
    except ExternalServiceError as error:
        logger.error("agent_run_resume_not_launched", agent_run_id=run_id, reason=error.reason)
