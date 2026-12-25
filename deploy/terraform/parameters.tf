# The Gemini key, encrypted in Parameter Store. Terraform creates the parameter
# with a placeholder and never reads or writes the real value, so the key is
# never in Terraform's state. Put it there once, from your shell:
#
#   grep '^GOOGLE_API_KEY=' .env | cut -d= -f2- | tr -d '\n' | aws ssm put-parameter \
#     --region us-east-2 --name /stockpilot/google-api-key --type SecureString \
#     --overwrite --value file:///dev/stdin

resource "aws_ssm_parameter" "google_api_key" {
  name        = local.google_api_key_parameter
  description = "Google AI Studio key for the agent (Gemini)"
  type        = "SecureString"
  value       = "set-with-the-aws-cli"

  lifecycle {
    ignore_changes = [value]
  }
}
