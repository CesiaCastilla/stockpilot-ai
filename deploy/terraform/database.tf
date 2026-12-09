# Aurora Serverless v2 with express configuration: the only Aurora PostgreSQL
# the free plan offers. No VPC: it is reached over the internet through an
# internet access gateway, only with IAM tokens and TLS. PostgreSQL 17; AWS
# picks the minor version.

resource "awscc_rds_db_cluster" "main" {
  db_cluster_identifier      = local.name
  engine                     = "aurora-postgresql"
  with_express_configuration = true
  # No database_name: express configuration cannot create an initial
  # database. The app uses "postgres", which every cluster has; the cluster
  # holds nothing else, so a database of its own would isolate nothing.

  serverless_v2_scaling_configuration = {
    # 0 ACU: paused, billed only for storage. It pauses 5 minutes after the
    # last connection closes and takes about 20 seconds to wake up.
    min_capacity             = 0
    max_capacity             = 2
    seconds_until_auto_pause = 300
  }

  tags = [for key, value in local.tags : { key = key, value = value }]
}

locals {
  # Express configuration's master user, the one the functions connect as.
  database_user = "postgres"
  database_name = "postgres"
  database_host = awscc_rds_db_cluster.main.endpoint.address
  # No password: each new connection signs an IAM token (DATABASE_IAM_AUTH).
  database_url = "postgresql+psycopg://${local.database_user}@${local.database_host}:5432/${local.database_name}"
  # What rds-db:connect is granted on: this cluster, this user.
  database_user_arn = "arn:aws:rds-db:${local.region}:${data.aws_caller_identity.current.account_id}:dbuser:${awscc_rds_db_cluster.main.db_cluster_resource_id}/${local.database_user}"
}

# Express configuration creates the writer instance itself, so Terraform does
# not manage it, and a cluster with an instance cannot be deleted. On destroy,
# this deletes the instance first: it depends on the cluster, so Terraform
# destroys it before the cluster. It uses the AWS CLI with the same credentials.
resource "terraform_data" "writer_instance" {
  input = {
    instance = "${awscc_rds_db_cluster.main.db_cluster_identifier}-instance-1"
    region   = local.region
  }

  provisioner "local-exec" {
    when    = destroy
    command = <<-EOT
      if aws rds describe-db-instances --region ${self.input.region} --db-instance-identifier ${self.input.instance} >/dev/null 2>&1; then
        aws rds delete-db-instance --region ${self.input.region} --db-instance-identifier ${self.input.instance} >/dev/null
        aws rds wait db-instance-deleted --region ${self.input.region} --db-instance-identifier ${self.input.instance}
      fi
    EOT
  }
}
