# GitHub Actions deploys with short-lived credentials: the workflow asks
# GitHub for a signed token, and AWS trades it for this role, only for the
# main branch of this repository. No AWS key is stored in GitHub.
# Terraform itself is not run from CI: infrastructure changes go through a
# person reading the plan.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

locals {
  # owner@id/name@id, as in the token: repo:CesiaCastilla@114033611/stockpilot-ai@1465500749:...
  github_subject_repo = format(
    "%s@%d/%s@%d",
    split("/", var.github_repository)[0], var.github_owner_id,
    split("/", var.github_repository)[1], var.github_repository_id,
  )
}

resource "aws_iam_role" "deploy" {
  name = "${local.name}-github-deploy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:${local.github_subject_repo}:ref:refs/heads/main"
        }
      }
    }]
  })
}

locals {
  function_arns = [for function in aws_lambda_function.function : function.arn]
}

resource "aws_iam_role_policy" "deploy" {
  name = "${local.name}-github-deploy"
  role = aws_iam_role.deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "EcrLogin"
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*" # this action has no resource to narrow it to
      },
      {
        Sid    = "PushImages"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:BatchGetImage",
          "ecr:CompleteLayerUpload",
          # Whether this commit's image is already there (tags cannot be pushed twice).
          "ecr:DescribeImages",
          # Read access, as for creating a function from the image.
          "ecr:GetDownloadUrlForLayer",
          "ecr:InitiateLayerUpload",
          "ecr:PutImage",
          "ecr:UploadLayerPart",
        ]
        Resource = data.aws_ecr_repository.app.arn
      },
      {
        Sid      = "UpdateFunctions"
        Effect   = "Allow"
        Action   = ["lambda:GetFunction", "lambda:GetFunctionConfiguration", "lambda:UpdateFunctionCode"]
        Resource = local.function_arns
      },
      {
        Sid      = "RunMigrations"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = aws_lambda_function.function["task"].arn
      },
      {
        Sid      = "FindTheApiUrl"
        Effect   = "Allow"
        Action   = "lambda:GetFunctionUrlConfig"
        Resource = aws_lambda_function.function["api"].arn
      },
      {
        Sid      = "CheckHealth"
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunctionUrl", "lambda:InvokeFunction"]
        Resource = aws_lambda_function.function["api"].arn
        # Through the URL only, not as a direct invocation.
        Condition = { Bool = { "lambda:InvokedViaFunctionUrl" = "true" } }
      },
    ]
  })
}
