"""Where an agent run is done once the API has answered.

A run takes from seconds to minutes, so the request that starts or resumes it
only launches it. Locally the API process does it after the response, with
FastAPI's BackgroundTasks. On AWS the API is a Lambda function that stops
working once it answers, so the run goes to the agent's own function, invoked
asynchronously: Lambda queues the event and the API answers at once.

The same AgentRunTask reaches AgentRunService.perform either way.
"""

from typing import TYPE_CHECKING, Protocol

import boto3
import structlog
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import BackgroundTasks

from stockpilot.core.config import Settings
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.services.agent_runs import AgentRunService, ModelFactory

if TYPE_CHECKING:
    from types_boto3_lambda import LambdaClient

logger = structlog.get_logger(__name__)

LAMBDA = "AWS Lambda"


class RunLauncher(Protocol):
    def launch(self, task: AgentRunTask) -> None:
        """Hand the task over, without waiting for the run. Raises
        ExternalServiceError when it could not be handed over."""
        ...


class BackgroundRunLauncher:
    """In the API process, after the response is sent."""

    def __init__(
        self, background: BackgroundTasks, service: AgentRunService, model: ModelFactory
    ) -> None:
        self._background = background
        self._service = service
        self._model = model

    def launch(self, task: AgentRunTask) -> None:
        self._background.add_task(self._service.perform, task, self._model)


class LambdaRunLauncher:
    """In the agent's Lambda function. With InvocationType "Event" Lambda only
    queues the task and answers 202, so the API waits milliseconds, not the run.

    Lambda may deliver a queued event more than once: AgentRunService.perform
    does nothing with a run that was already started or resumed.
    """

    def __init__(self, client: "LambdaClient", function_name: str) -> None:
        self._client = client
        self._function_name = function_name

    def launch(self, task: AgentRunTask) -> None:
        try:
            response = self._client.invoke(
                FunctionName=self._function_name,
                InvocationType="Event",
                Payload=task.model_dump_json().encode(),
            )
        except (BotoCoreError, ClientError) as error:
            raise ExternalServiceError(LAMBDA, str(error)) from error
        if response["StatusCode"] != 202:
            raise ExternalServiceError(LAMBDA, f"status {response['StatusCode']}, not queued")
        logger.info("agent_run_launched", action=task.action, agent_run_id=task.run_id, on="lambda")


def build_lambda_launcher(settings: Settings) -> LambdaRunLauncher | None:
    """The Lambda launcher when AGENT_FUNCTION_NAME is set; None runs the agent
    in the API process. Built once: creating the client reads the credentials."""
    if not settings.agent_function_name:
        return None
    client = boto3.client(
        "lambda",
        region_name=settings.aws_region,
        # The same limits as every other external API: a request never hangs.
        config=Config(
            connect_timeout=settings.http_connect_timeout_seconds,
            read_timeout=settings.http_timeout_seconds,
            retries={"mode": "standard", "total_max_attempts": settings.http_max_attempts},
        ),
    )
    return LambdaRunLauncher(client, settings.agent_function_name)
