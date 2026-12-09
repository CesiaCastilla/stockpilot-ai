# What must exist before the main configuration: the bucket that keeps its
# state, and the image repository (a Lambda function cannot be created before
# its image is pushed). This configuration keeps its own state locally, in
# terraform.tfstate next to this file, which Git ignores.
#
#   terraform -chdir=deploy/terraform/bootstrap init
#   terraform -chdir=deploy/terraform/bootstrap apply
#
# Taking everything down: destroy the main configuration first, then this one.

terraform {
  required_version = ">= 1.17"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
}

provider "aws" {
  # The account's home region: services outside it are denied.
  region = "us-east-2"

  default_tags {
    tags = { project = "stockpilot", managed_by = "terraform" }
  }
}

data "aws_caller_identity" "current" {}

# --- Terraform state of the main configuration -------------------------------

resource "aws_s3_bucket" "state" {
  # Bucket names are global: the account id makes this one unique.
  bucket = "stockpilot-tfstate-${data.aws_caller_identity.current.account_id}"
  # Lets `terraform destroy` here remove it with its old versions inside:
  # that is the last step of taking the deployment down, never a routine one.
  force_destroy = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  # Every state ever written is kept: a broken apply can be rolled back.
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    id     = "old-state-versions"
    status = "Enabled"
    filter {}
    # Old states are only for rolling back a recent mistake.
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}

# --- Image repository ----------------------------------------------------------

resource "aws_ecr_repository" "app" {
  name                 = "stockpilot"
  image_tag_mutability = "IMMUTABLE" # a tag (the commit) always means the same image
  # As with the bucket: only for taking the deployment down.
  force_delete = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  # Storage is billed per GB: keep the last images, enough to roll back.
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 5 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}

output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "repository_url" {
  value = aws_ecr_repository.app.repository_url
}
