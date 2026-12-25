"""The Lambda entry points, without a database or AWS."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import boto3
import pytest
from botocore.stub import Stubber
from pydantic import ValidationError
from structlog.testing import capture_logs

from stockpilot import lambda_handlers
from stockpilot.core.config import Settings
from stockpilot.core.logging import configure_logging
from stockpilot.domain.agent_runs import AgentRunStatus
from stockpilot.domain.errors import ExternalServiceError
from stockpilot.integrations import aws
from stockpilot.schemas.agent_runs import AgentRunTask
from stockpilot.workflows import daily_detection, sync_dealer_locations

if TYPE_CHECKING:
    from types_boto3_ssm import SSMClient

CONTEXT = SimpleNamespace(aws_request_id="request-1")
PARAMETER = "/stockpilot/google-api-key"


@pytest.fixture(autouse=True)
def _new_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every test is a new execution environment: nothing kept from another."""
    monkeypatch.setattr(lambda_handlers, "_settings", None)
    monkeypatch.setattr(lambda_handlers, "_api", None)
    monkeypatch.setenv("LOG_FORMAT", "json")
    yield
    # The handlers configure logging as on AWS; the next tests get it back.
    configure_logging(Settings(_env_file=None))


# --- Settings and the AI key in Parameter Store ---------------------------------


class Parameters:
    """Stands in for read_secure_parameter, and counts the reads."""

    def __init__(self, answer: str | ExternalServiceError) -> None:
        self.answer = answer
        self.reads: list[str] = []

    def __call__(self, name: str, settings: Settings) -> str:
        self.reads.append(name)
        if isinstance(self.answer, ExternalServiceError):
            raise self.answer
        return self.answer


def test_the_key_is_read_from_parameter_store_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY_PARAMETER", PARAMETER)
    parameters = Parameters("key-from-ssm")
    monkeypatch.setattr(lambda_handlers, "read_secure_parameter", parameters)

    first = lambda_handlers.settings()

    assert lambda_handlers.settings() is first
    assert first.google_api_key is not None
    assert first.google_api_key.get_secret_value() == "key-from-ssm"
    assert parameters.reads == [PARAMETER]


def test_a_key_in_the_environment_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY_PARAMETER", PARAMETER)
    monkeypatch.setenv("GOOGLE_API_KEY", "key-from-env")
    parameters = Parameters("key-from-ssm")
    monkeypatch.setattr(lambda_handlers, "read_secure_parameter", parameters)

    key = lambda_handlers.settings().google_api_key

    assert key is not None and key.get_secret_value() == "key-from-env"
    assert parameters.reads == []


def test_without_a_parameter_nothing_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    parameters = Parameters("never")
    monkeypatch.setattr(lambda_handlers, "read_secure_parameter", parameters)

    lambda_handlers.settings()

    assert parameters.reads == []


def test_an_unreadable_key_is_logged_and_tried_again(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY_PARAMETER", PARAMETER)
    parameters = Parameters(ExternalServiceError(aws.PARAMETER_STORE, "AccessDenied"))
    monkeypatch.setattr(lambda_handlers, "read_secure_parameter", parameters)

    first = lambda_handlers.settings()
    # Logged as the function logs on AWS: JSON on stdout, which CloudWatch keeps.
    [log] = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    parameters.answer = "key-from-ssm"
    second = lambda_handlers.settings()

    assert first.google_api_key is not None and first.google_api_key.get_secret_value() == ""
    assert (log["message"], log["severity"]) == ("google_api_key_unavailable", "ERROR")
    assert "AccessDenied" in log["error"]
    assert second.google_api_key is not None
    assert second.google_api_key.get_secret_value() == "key-from-ssm"
    assert parameters.reads == [PARAMETER, PARAMETER]


@pytest.fixture
def ssm(monkeypatch: pytest.MonkeyPatch) -> Iterator[Stubber]:
    client: SSMClient = boto3.client("ssm", region_name="us-east-2")
    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: client)
    with Stubber(client) as stubber:
        yield stubber
        stubber.assert_no_pending_responses()


def _expected() -> dict[str, Any]:
    return {"Name": PARAMETER, "WithDecryption": True}


def test_the_parameter_is_read_decrypted(ssm: Stubber) -> None:
    ssm.add_response("get_parameter", {"Parameter": {"Value": "secret"}}, _expected())

    assert aws.read_secure_parameter(PARAMETER, Settings(_env_file=None)) == "secret"


def test_a_parameter_store_error_is_an_external_service_error(ssm: Stubber) -> None:
    ssm.add_client_error("get_parameter", "ParameterNotFound", expected_params=_expected())

    with pytest.raises(ExternalServiceError, match="ParameterNotFound") as caught:
        aws.read_secure_parameter(PARAMETER, Settings(_env_file=None))
    assert caught.value.service == aws.PARAMETER_STORE


def test_an_empty_parameter_is_an_error(ssm: Stubber) -> None:
    ssm.add_response("get_parameter", {"Parameter": {"Value": " "}}, _expected())

    with pytest.raises(ExternalServiceError, match="is empty"):
        aws.read_secure_parameter(PARAMETER, Settings(_env_file=None))


# --- The API function -------------------------------------------------------------


def _function_url_event(path: str) -> dict[str, Any]:
    """A request as a Lambda Function URL delivers it (payload format 2.0)."""
    host = "abc123.lambda-url.us-east-2.on.aws"
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": host},
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "abc123",
            "domainName": host,
            "http": {
                "method": "GET",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "request-1",
            "routeKey": "$default",
            "stage": "$default",
            "time": "04/Dec/2026:15:00:00 +0000",
            "timeEpoch": 1796396400000,
        },
        "isBase64Encoded": False,
    }


def test_the_api_answers_function_url_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    # No database: /health still answers, with 503, and fast.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://nobody:x@127.0.0.1:1/none")

    first = lambda_handlers.api(_function_url_event("/health"), CONTEXT)
    built = lambda_handlers._api
    second = lambda_handlers.api(_function_url_event("/health"), CONTEXT)

    assert first["statusCode"] == second["statusCode"] == 503
    assert json.loads(first["body"]) == {"status": "degraded", "database": "unavailable"}
    assert lambda_handlers._api is built  # the app is built once per environment


def test_the_api_is_built_again_while_the_key_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://nobody:x@127.0.0.1:1/none")
    monkeypatch.setenv("GOOGLE_API_KEY_PARAMETER", PARAMETER)
    parameters = Parameters(ExternalServiceError(aws.PARAMETER_STORE, "throttled"))
    monkeypatch.setattr(lambda_handlers, "read_secure_parameter", parameters)

    lambda_handlers.api(_function_url_event("/health"), CONTEXT)
    without_key = lambda_handlers._api
    parameters.answer = "key-from-ssm"
    lambda_handlers.api(_function_url_event("/health"), CONTEXT)

    assert lambda_handlers._api is not without_key
    assert lambda_handlers._api is not None
    key = lambda_handlers._api[0].google_api_key
    assert key is not None and key.get_secret_value() == "key-from-ssm"


# --- The agent function -----------------------------------------------------------


def test_the_agent_performs_the_queued_task(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = Mock()
    runs.perform.return_value = SimpleNamespace(status=AgentRunStatus.WAITING)
    opened: list[Settings] = []

    @contextmanager
    def runtime(settings: Settings) -> Iterator[SimpleNamespace]:
        opened.append(settings)
        yield SimpleNamespace(runs=runs)

    monkeypatch.setattr(lambda_handlers, "agent_runtime", runtime)

    with capture_logs():
        result = lambda_handlers.agent({"action": "resume", "run_id": 4}, CONTEXT)

    assert result == {"action": "resume", "run_id": 4, "status": "waiting"}
    [(task, model), _] = runs.perform.call_args
    assert task == AgentRunTask(action="resume", run_id=4)
    assert callable(model)
    assert opened == [lambda_handlers.settings()]


def test_the_agent_refuses_an_event_that_is_not_a_task() -> None:
    with pytest.raises(ValidationError):
        lambda_handlers.agent({"action": "execute", "run_id": 4, "sql": "DROP"}, CONTEXT)


# --- The task function ------------------------------------------------------------


@pytest.fixture
def jobs(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Exit codes for each job, which record that they ran."""
    codes = {"sync_dealer_locations": 0, "daily_detection": 0, "migrate": 0, "seed": 0}
    ran: list[str] = []

    def job(name: str) -> Any:
        def run(*args: Any) -> int:
            ran.append(name)
            return codes[name]

        return run

    monkeypatch.setattr(sync_dealer_locations, "run", job("sync_dealer_locations"))
    monkeypatch.setattr(daily_detection, "run", job("daily_detection"))
    monkeypatch.setattr(lambda_handlers, "_migrate", job("migrate"))
    monkeypatch.setattr(lambda_handlers, "_seed", job("seed"))
    codes["ran"] = ran  # type: ignore[assignment]
    return codes


@pytest.mark.parametrize("name", ["sync_dealer_locations", "daily_detection", "migrate", "seed"])
def test_each_task_runs_its_job(jobs: dict[str, Any], name: str) -> None:
    assert lambda_handlers.task({"task": name}, CONTEXT) == {"task": name, "exit_code": 0}
    assert jobs["ran"] == [name]


def test_a_failed_job_fails_the_invocation(jobs: dict[str, Any]) -> None:
    jobs["daily_detection"] = 1

    with pytest.raises(lambda_handlers.TaskFailedError, match="daily_detection failed"):
        lambda_handlers.task({"task": "daily_detection"}, CONTEXT)


@pytest.mark.parametrize(
    "event", [{"task": "drop_everything"}, {}, {"task": "seed", "reset": True}]
)
def test_only_known_tasks_run(jobs: dict[str, Any], event: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        lambda_handlers.task(event, CONTEXT)
    assert jobs["ran"] == []


def test_the_seed_never_wipes_the_data(monkeypatch: pytest.MonkeyPatch) -> None:
    main = Mock(return_value=0)
    monkeypatch.setattr("scripts.seed.main", main)

    assert lambda_handlers._seed() == 0
    main.assert_called_once_with([])
