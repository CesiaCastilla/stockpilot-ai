# StockPilot on AWS: three Lambda functions from one image, Aurora Serverless v2
# with express configuration, the schedules, the AI key and GitHub's deploy role.
#
#   terraform -chdir=deploy/terraform init \
#     -backend-config="bucket=$(terraform -chdir=deploy/terraform/bootstrap output -raw state_bucket)"
#   terraform -chdir=deploy/terraform plan -out=stockpilot.tfplan
#   terraform -chdir=deploy/terraform apply stockpilot.tfplan

terraform {
  required_version = ">= 1.17"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    # Aurora's express configuration exists only in AWS's own provider so far,
    # which follows CloudFormation's resource schemas.
    awscc = {
      source  = "hashicorp/awscc"
      version = "~> 1.112"
    }
  }

  # The bucket comes from the bootstrap configuration, at init: it holds the
  # account id, which stays out of the repository.
  backend "s3" {
    key          = "stockpilot/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true # a lock file in the bucket: two applies never run at once
  }
}

provider "aws" {
  region = local.region

  default_tags {
    tags = local.tags
  }
}

provider "awscc" {
  region = local.region
}
