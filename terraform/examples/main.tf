# Minimal root module showing how a team consumes the observability module.
# Run from this directory: terraform init && terraform plan

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
}

module "rds_observability" {
  source = "../"

  region = "us-east-1"

  instances = [
    { identifier = "prod-orders-pg-01", engine = "postgres", tier = "prod" },
    { identifier = "prod-orders-pg-01-replica", engine = "postgres", tier = "prod", is_replica = true },
  ]
}

output "sns_topic_arn" {
  value = module.rds_observability.sns_topic_arn
}

output "alarm_names" {
  value = module.rds_observability.alarm_names
}
