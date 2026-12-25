"""AWS clients, with the same limits as every other external API.

Credentials come from boto3's usual chain: the Lambda function's role on AWS,
AWS_PROFILE or a login elsewhere. Nothing here holds a key.
"""

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from stockpilot.core.config import Settings
from stockpilot.domain.errors import ExternalServiceError

PARAMETER_STORE = "AWS Systems Manager Parameter Store"


def client_config(settings: Settings) -> Config:
    """Timeouts per attempt and a cap on attempts, so a request never hangs."""
    return Config(
        connect_timeout=settings.http_connect_timeout_seconds,
        read_timeout=settings.http_timeout_seconds,
        retries={"mode": "standard", "total_max_attempts": settings.http_max_attempts},
    )


def read_secure_parameter(name: str, settings: Settings) -> str:
    """The decrypted value of a SecureString parameter. Reading a standard
    parameter costs nothing, and the value never goes through Terraform's
    state or the function's environment, where anyone with read access to
    the function would see it."""
    client = boto3.client("ssm", region_name=settings.aws_region, config=client_config(settings))
    try:
        parameter = client.get_parameter(Name=name, WithDecryption=True)["Parameter"]
    except (BotoCoreError, ClientError) as error:
        raise ExternalServiceError(PARAMETER_STORE, str(error)) from error
    value = parameter.get("Value", "")
    if not value.strip():
        raise ExternalServiceError(PARAMETER_STORE, f"parameter {name} is empty")
    return value
