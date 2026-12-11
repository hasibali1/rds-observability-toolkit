# Example fleet. Copy to terraform.tfvars and replace with your instances.
# All identifiers below are fictional.

region = "us-east-1"

instances = [
  { identifier = "prod-orders-pg-01", engine = "postgres", tier = "prod" },
  { identifier = "prod-orders-pg-01-replica", engine = "postgres", tier = "prod", is_replica = true },
  { identifier = "prod-billing-sqlserver-01", engine = "sqlserver-se", tier = "prod" },
  { identifier = "staging-api-mysql-01", engine = "mysql", tier = "staging" },
]

# Override only what your workload disagrees with; the rest keep defaults.
thresholds = {
  cpu_utilization_percent = 85
  replica_lag_seconds     = 120
}

sns_topic_name = "rds-alerts"
dashboard_name = "rds-fleet-overview"

tags = {
  ManagedBy   = "terraform"
  Component   = "rds-observability"
  Environment = "prod"
  Owner       = "platform-db"
}
