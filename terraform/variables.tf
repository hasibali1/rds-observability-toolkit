variable "region" {
  description = "AWS region the RDS fleet lives in. Used for the dashboard widgets; configure the aws provider in the calling root module."
  type        = string
  default     = "us-east-1"
}

variable "instances" {
  description = <<-EOT
    The RDS fleet to observe. One entry per DB instance. Set is_replica = true
    for read replicas so they also get a ReplicaLag alarm -- alarming on a
    metric an instance never publishes trains on-call to ignore alarms.
    tier is carried into alarm descriptions/tags for routing context.
  EOT
  type = list(object({
    identifier = string
    engine     = optional(string, "postgres")
    is_replica = optional(bool, false)
    tier       = optional(string, "prod")
  }))
  default = []

  validation {
    condition     = length(var.instances) == length(distinct([for i in var.instances : i.identifier]))
    error_message = "Instance identifiers must be unique."
  }
}

variable "thresholds" {
  description = <<-EOT
    Alarm thresholds. Defaults are starting points from operating a 100+
    instance RDS fleet, not universal truths: tune per workload, and prefer
    alarming on symptoms (lag, connections, storage headroom) over causes.
    Byte thresholds are absolute because CloudWatch RDS metrics are absolute;
    for fleets with wildly different instance sizes, override per tier by
    instantiating the module once per tier.
  EOT
  type = object({
    cpu_utilization_percent   = optional(number, 85)
    freeable_memory_bytes     = optional(number, 536870912)   # 512 MiB
    free_storage_bytes        = optional(number, 10737418240) # 10 GiB
    database_connections      = optional(number, 500)
    replica_lag_seconds       = optional(number, 300)
    period_seconds            = optional(number, 300)
    evaluation_periods        = optional(number, 2)
    datapoints_to_alarm       = optional(number, 2)
  })
  default = {}
}

variable "create_sns_topic" {
  description = "Create the fleet alert SNS topic. Set false and pass existing_sns_topic_arn to route into a topic you already own."
  type        = bool
  default     = true
}

variable "sns_topic_name" {
  description = "Name of the SNS topic created when create_sns_topic is true."
  type        = string
  default     = "rds-alerts"
}

variable "existing_sns_topic_arn" {
  description = "ARN of an existing SNS topic to notify. Required when create_sns_topic is false."
  type        = string
  default     = null
}

variable "dashboard_name" {
  description = "Name of the CloudWatch fleet dashboard."
  type        = string
  default     = "rds-fleet-overview"
}

variable "create_dashboard" {
  description = "Create the CloudWatch dashboard. Disable if your team standardises on an external observability platform."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Tags applied to every resource this module creates."
  type        = map(string)
  default = {
    ManagedBy = "terraform"
    Component = "rds-observability"
  }
}
