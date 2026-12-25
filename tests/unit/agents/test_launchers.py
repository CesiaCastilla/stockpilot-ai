"""Launching agent runs: in the API process, or in the agent's Lambda function.

Lambda is never called: botocore's Stubber answers in its place and checks
that each request is exactly the expected one.
"""

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.stub import Stubber
from fastapi import BackgroundTasks

from stockpilot.agents.launchers import (
    BackgroundRunLauncher,
    LambdaRunLauncher,
    build_lambda_launcher,
)
from stockpilot.core.config import Settings
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.services.agent_runs import AgentRunService

if TYPE_CHECKING:
    from types_boto3_lambda import LambdaClient

FUNCTION = "stockpilot-agent"
TASK = AgentRunTask(action="execute", run_id=7)


@pytest.fixture
def client() -> "LambdaClient":
    return boto3.client("lambda", region_name="us-east-2")


@pytest.fixture
def stub(client: "LambdaClient") -> Iterator[Stubber]:
    with Stubber(client) as stubber:
        yield stubber
        stubber.assert_no_pending_responses()


def _expected(task: AgentRunTask = TASK) -> dict[str, Any]:
    return {
        "FunctionName": FUNCTION,
        # Queued: the API does not wait for the run.
        "InvocationType": "Event",
        "Payload": task.model_dump_json().encode(),
    }


@pytest.mark.parametrize(
    "task", [TASK, AgentRunTask(action="resume", run_id=12)], ids=["execute", "resume"]
)
def test_the_task_is_queued_in_the_agent_function(
    client: "LambdaClient", stub: Stubber, task: AgentRunTask
) -> None:
    stub.add_response("invoke", {"StatusCode": 202}, _expected(task))

    LambdaRunLauncher(client, FUNCTION).launch(task)


def test_the_event_is_the_task_as_json() -> None:
    assert TASK.model_dump_json() == '{"action":"execute","run_id":7}'


@pytest.mark.parametrize(
    "code", ["AccessDeniedException", "ResourceNotFoundException", "TooManyRequestsException"]
)
def test_an_error_from_lambda_is_an_external_service_error(
    client: "LambdaClient", stub: Stubber, code: str
) -> None:
    stub.add_client_error("invoke", service_error_code=code, expected_params=_expected())

    with pytest.raises(ExternalServiceError) as caught:
        LambdaRunLauncher(client, FUNCTION).launch(TASK)

    assert caught.value.service == "AWS Lambda"
    assert code in caught.value.reason


def test_an_answer_other_than_queued_is_an_error(client: "LambdaClient", stub: Stubber) -> None:
    # 200 would mean the function ran while the API waited: not what was asked.
    stub.add_response("invoke", {"StatusCode": 200}, _expected())

    with pytest.raises(ExternalServiceError, match="status 200, not queued"):
        LambdaRunLauncher(client, FUNCTION).launch(TASK)


def test_lambda_out_of_reach_is_an_external_service_error() -> None:
    client = Mock()
    client.invoke.side_effect = EndpointConnectionError(endpoint_url="https://lambda.example")

    with pytest.raises(ExternalServiceError, match="Could not connect"):
        LambdaRunLauncher(client, FUNCTION).launch(TASK)


def test_locally_the_task_runs_after_the_response() -> None:
    background = BackgroundTasks()
    service = cast(AgentRunService, Mock(spec=AgentRunService))

    def model() -> Any:
        raise AssertionError("not before the task runs")

    BackgroundRunLauncher(background, service, model).launch(TASK)

    [queued] = background.tasks
    assert queued.func == service.perform
    assert queued.args == (TASK, model)


def test_without_a_function_name_there_is_no_lambda_launcher() -> None:
    assert build_lambda_launcher(Settings(_env_file=None)) is None


def test_the_lambda_client_has_the_limits_of_every_external_api() -> None:
    settings = Settings(
        _env_file=None,
        agent_function_name=FUNCTION,
        aws_region="us-east-2",
        http_connect_timeout_seconds=2,
        http_timeout_seconds=5,
        http_max_attempts=3,
    )

    launcher = build_lambda_launcher(settings)

    assert launcher is not None
    client: LambdaClient = launcher._client
    assert client.meta.region_name == "us-east-2"
    # The stubs do not declare Config's attributes, which are set from its arguments.
    config: Any = client.meta.config
    assert (config.connect_timeout, config.read_timeout) == (2, 5)
    assert config.retries == {"mode": "standard", "total_max_attempts": 3}
