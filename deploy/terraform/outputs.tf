output "api_url" {
  description = "The API's Function URL. Requests must be signed (SigV4, service \"lambda\")."
  value       = aws_lambda_function_url.api.function_url
}

output "function_names" {
  value = { for key, function in aws_lambda_function.function : key => function.function_name }
}

output "database_endpoint" {
  value = local.database_host
}

output "deploy_role_arn" {
  description = "For GitHub Actions (aws-actions/configure-aws-credentials)."
  value       = aws_iam_role.deploy.arn
}
