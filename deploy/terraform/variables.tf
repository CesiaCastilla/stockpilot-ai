variable "image_tag" {
  description = "Tag of the image in ECR that the functions are created with (the commit). Later deploys update the functions from CI, not from here."
  type        = string
}

variable "budget_email" {
  description = "Where AWS Budgets sends its alerts. Only in terraform.tfvars, which Git ignores."
  type        = string
  sensitive   = true
}

variable "github_repository" {
  description = "owner/name of the repository whose main branch may deploy."
  type        = string
  default     = "CesiaCastilla/stockpilot-ai"
}

# GitHub puts these immutable ids in the OIDC subject of repositories created
# after 2026-07-15, so a repository deleted and created again with the same
# name does not get its access. Both are public: GET /repos/{owner}/{name}.
variable "github_owner_id" {
  type    = number
  default = 114033611
}

variable "github_repository_id" {
  type    = number
  default = 1465500749
}

variable "monthly_budget_usd" {
  description = "Monthly cost, before credits, that the budget watches."
  type        = number
  default     = 10
}

locals {
  # The account's home region: services outside it are denied.
  region = "us-east-2"
  name   = "stockpilot"
  tags   = { project = "stockpilot", managed_by = "terraform" }
}

data "aws_caller_identity" "current" {}

data "aws_ecr_repository" "app" {
  name = local.name
}
