# RDS fleet observability: per-instance CloudWatch alarms, one SNS topic,
# one fleet dashboard.
#
# Design notes:
#  * Alarms are generated from var.instances with for_each, so adding an
#    instance to the fleet is a one-line tfvars change and the alarm set can
#    never silently drift from the inventory the CLI reports on.
#  * Every alarm notifies on ALARM *and* OK. Recovery notifications are what
#    let a responder stand down; without them people keep a war room open
#    for an incident that ended twenty minutes ago.
#  * treat_missing_data = "notBreaching": a stopped dev instance should not
#    page anyone. The trade-off -- a silently dead metric pipeline also will
#    not page -- is covered by the CLI's inventory check in CI, which flags
#    instances whose alarms do not exist at all.

locals {
  sns_topic_arn = var.create_sns_topic ? aws_sns_topic.alerts[0].arn : var.existing_sns_topic_arn

  # One spec per (instance, metric). ReplicaLag only for read replicas.
  alarm_specs = flatten([
    for inst in var.instances : concat(
      [
        {
          key            = "cpu"
          instance_id    = inst.identifier
          tier           = inst.tier
          metric_name    = "CPUUtilization"
          statistic      = "Average"
          comparison     = "GreaterThanThreshold"
          threshold      = var.thresholds.cpu_utilization_percent
          severity       = "high"
          description    = "CPU above ${var.thresholds.cpu_utilization_percent}% sustained. Check Performance Insights top SQL before scaling the instance class."
        },
        {
          key            = "freeable-memory"
          instance_id    = inst.identifier
          tier           = inst.tier
          metric_name    = "FreeableMemory"
          statistic      = "Average"
          comparison     = "LessThanThreshold"
          threshold      = var.thresholds.freeable_memory_bytes
          severity       = "high"
          description    = "Freeable memory below threshold. On Postgres check shared_buffers/work_mem pressure; on SQL Server check max server memory vs instance RAM."
        },
        {
          key            = "free-storage"
          instance_id    = inst.identifier
          tier           = inst.tier
          metric_name    = "FreeStorageSpace"
          statistic      = "Average"
          comparison     = "LessThanThreshold"
          threshold      = var.thresholds.free_storage_bytes
          severity       = "critical"
          description    = "Free storage below threshold. A full RDS volume stops writes; extend storage or enable storage autoscaling before it fills."
        },
        {
          key            = "connections"
          instance_id    = inst.identifier
          tier           = inst.tier
          metric_name    = "DatabaseConnections"
          statistic      = "Average"
          comparison     = "GreaterThanThreshold"
          threshold      = var.thresholds.database_connections
          severity       = "high"
          description    = "Connection count above threshold. Look for connection leaks / missing pooling (RDS Proxy, PgBouncer) before raising max_connections."
        },
      ],
      inst.is_replica ? [
        {
          key            = "replica-lag"
          instance_id    = inst.identifier
          tier           = inst.tier
          metric_name    = "ReplicaLag"
          statistic      = "Average"
          comparison     = "GreaterThanThreshold"
          threshold      = var.thresholds.replica_lag_seconds
          severity       = "high"
          description    = "Read replica lag above ${var.thresholds.replica_lag_seconds}s. Reads may be stale; check long-running transactions and replica instance class vs primary write load."
        },
      ] : []
    )
  ])

  alarms = { for spec in local.alarm_specs : "${spec.instance_id}:${spec.key}" => spec }

  replica_ids = [for inst in var.instances : inst.identifier if inst.is_replica]

  # Fleet dashboard: one widget per signal, every instance as a series.
  # At 100+ instances this stays readable because CloudWatch collapses the
  # legend; per-instance drill-down belongs in Performance Insights, not in
  # a wall of 100 identical widgets nobody opens during an incident.
  dashboard_widgets = concat(
    [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          title   = "CPU Utilization (%)"
          view    = "timeSeries"
          stacked = false
          region  = var.region
          period  = var.thresholds.period_seconds
          metrics = [for inst in var.instances : ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", inst.identifier, { label = inst.identifier }]]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          title   = "Freeable Memory (bytes)"
          view    = "timeSeries"
          stacked = false
          region  = var.region
          period  = var.thresholds.period_seconds
          metrics = [for inst in var.instances : ["AWS/RDS", "FreeableMemory", "DBInstanceIdentifier", inst.identifier, { label = inst.identifier }]]
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 12
        height = 6
        properties = {
          title   = "Free Storage Space (bytes)"
          view    = "timeSeries"
          stacked = false
          region  = var.region
          period  = var.thresholds.period_seconds
          metrics = [for inst in var.instances : ["AWS/RDS", "FreeStorageSpace", "DBInstanceIdentifier", inst.identifier, { label = inst.identifier }]]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 6
        width  = 12
        height = 6
        properties = {
          title   = "Database Connections"
          view    = "timeSeries"
          stacked = false
          region  = var.region
          period  = var.thresholds.period_seconds
          metrics = [for inst in var.instances : ["AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", inst.identifier, { label = inst.identifier }]]
        }
      },
    ],
    length(local.replica_ids) > 0 ? [
      {
        type   = "metric"
        x      = 0
        y      = 12
        width  = 24
        height = 6
        properties = {
          title   = "Replica Lag (seconds)"
          view    = "timeSeries"
          stacked = false
          region  = var.region
          period  = var.thresholds.period_seconds
          metrics = [for id in local.replica_ids : ["AWS/RDS", "ReplicaLag", "DBInstanceIdentifier", id, { label = id }]]
        }
      },
    ] : []
  )
}

resource "aws_sns_topic" "alerts" {
  count = var.create_sns_topic ? 1 : 0

  name = var.sns_topic_name
  tags = var.tags
}

resource "aws_cloudwatch_metric_alarm" "rds" {
  for_each = local.alarms

  alarm_name          = "rds-${each.value.instance_id}-${each.value.key}-${each.value.severity}"
  alarm_description   = "[${each.value.tier}] ${each.value.instance_id}: ${each.value.description}"
  namespace           = "AWS/RDS"
  metric_name         = each.value.metric_name
  statistic           = each.value.statistic
  comparison_operator = each.value.comparison
  threshold           = each.value.threshold
  period              = var.thresholds.period_seconds
  evaluation_periods  = var.thresholds.evaluation_periods
  datapoints_to_alarm = var.thresholds.datapoints_to_alarm
  treat_missing_data  = "notBreaching"

  dimensions = {
    DBInstanceIdentifier = each.value.instance_id
  }

  alarm_actions = [local.sns_topic_arn]
  ok_actions    = [local.sns_topic_arn]

  tags = merge(var.tags, {
    Instance = each.value.instance_id
    Severity = each.value.severity
    Tier     = each.value.tier
  })
}

resource "aws_cloudwatch_dashboard" "fleet" {
  count = var.create_dashboard ? 1 : 0

  dashboard_name = var.dashboard_name
  dashboard_body = jsonencode({ widgets = local.dashboard_widgets })
}
