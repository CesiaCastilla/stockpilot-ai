# Three functions from one arm64 image; each runs its own handler
# (src/stockpilot/lambda_handlers.py). No VPC: they reach Aurora, Gemini and
# the public APIs over the internet, so there is no NAT gateway to pay for.

locals {
  functions = {
    api = {
      description = "StockPilot API (FastAPI), behind a Function URL that only signed requests reach"
      # A first request may wait for Aurora to wake up (about 20 s) and connect.
      timeout = 60
    }
    agent = {
      description = "One agent run, started or resumed; invoked asynchronously by the API"
      # Lambda's maximum: a run makes at most 10 model calls, each up to 60 s
      # and 3 attempts.
      timeout = 1800
    }
    task = {
      description = "Scheduled jobs, migrations and seed: {\"task\": \"...\"}"
      # The daily detection may run the agent inside it.
      timeout = 1800
    }
  }

  google_api_key_parameter = "/${local.name}/google-api-key"

  environment = {
    ENVIRONMENT       = "aws"
    LOG_FORMAT        = "json"
    DATABASE_URL      = local.database_url
    DATABASE_IAM_AUTH = "true"
    # Aurora may be paused: waking it takes about 20 seconds.
    DATABASE_CONNECT_TIMEOUT = "30"
    GOOGLE_API_KEY_PARAMETER = local.google_api_key_parameter
    # A run cannot outlive the agent's 30-minute timeout: one still running
    # after an hour was cut off, and the next detection marks it failed.
    AGENT_RUN_ABANDONED_AFTER_MINUTES = "60"
  }
}

resource "aws_cloudwatch_log_group" "function" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 14
}

resource "aws_lambda_function" "function" {
  for_each      = local.functions
  function_name = "${local.name}-${each.key}"
  description   = each.value.description
  role          = aws_iam_role.function[each.key].arn

  package_type  = "Image"
  image_uri     = "${data.aws_ecr_repository.app.repository_url}:${var.image_tag}"
  architectures = ["arm64"] # Graviton: about 20% cheaper per second
  memory_size   = 1024
  timeout       = each.value.timeout

  image_config {
    command = ["stockpilot.lambda_handlers.${each.key}"]
  }

  environment {
    variables = merge(
      local.environment,
      # Only the API launches runs, in the agent's function.
      each.key == "api" ? { AGENT_FUNCTION_NAME = "${local.name}-agent" } : {},
    )
  }

  logging_config {
    log_format = "Text" # the app already writes one JSON object per line
    log_group  = aws_cloudwatch_log_group.function[each.key].name
  }

  lifecycle {
    # CI deploys new images (UpdateFunctionCode): Terraform sets only the
    # first one, and does not roll the functions back on the next apply.
    ignore_changes = [image_uri]
  }
}

# Asynchronous invocations (the agent from the API, the tasks from the
# schedules) are never retried: a retried run or detection would start again
# what may have half happened. A failure is recorded and logged instead.
resource "aws_lambda_function_event_invoke_config" "no_retries" {
  for_each                     = toset(["agent", "task"])
  function_name                = aws_lambda_function.function[each.key].function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 3600
}

# Only signed requests: callers need lambda:InvokeFunctionUrl and
# lambda:InvokeFunction in their IAM policies. In this account, that is the
# author's role and the deploy role below; nobody else can call it.
resource "aws_lambda_function_url" "api" {
  function_name      = aws_lambda_function.function["api"].function_name
  authorization_type = "AWS_IAM"
}

# --- Roles: one per function, each with only what it uses -------------------------

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "function" {
  for_each           = local.functions
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "function" {
  for_each = local.functions

  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.function[each.key].arn}:*"]
  }

  statement {
    sid       = "Database"
    actions   = ["rds-db:connect"]
    resources = [local.database_user_arn]
  }

  # Decrypted with the account's AWS managed key for Parameter Store, whose
  # key policy already lets the account's roles use it through SSM.
  statement {
    sid       = "AiKey"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.google_api_key.arn]
  }

  dynamic "statement" {
    for_each = each.key == "api" ? [1] : []
    content {
      sid       = "LaunchAgentRuns"
      actions   = ["lambda:InvokeFunction"]
      resources = [aws_lambda_function.function["agent"].arn]
    }
  }
}

resource "aws_iam_role_policy" "function" {
  for_each = local.functions
  name     = "${local.name}-${each.key}"
  role     = aws_iam_role.function[each.key].id
  policy   = data.aws_iam_policy_document.function[each.key].json
}
