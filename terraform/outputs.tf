output "sns_topic_arn" {
  description = "ARN of the SNS topic alarms notify. Subscribe your pager/chat integration here, or pass it to the CLI via --sns-topic-arn."
  value       = local.sns_topic_arn
}

output "alarm_arns" {
  description = "Map of \"<instance>:<alarm-key>\" to alarm ARN."
  value       = { for key, alarm in aws_cloudwatch_metric_alarm.rds : key => alarm.arn }
}

output "alarm_names" {
  description = "Sorted list of alarm names created for the fleet."
  value       = sort([for alarm in aws_cloudwatch_metric_alarm.rds : alarm.alarm_name])
}

output "dashboard_name" {
  description = "Name of the CloudWatch fleet dashboard, or null if disabled."
  value       = var.create_dashboard ? aws_cloudwatch_dashboard.fleet[0].dashboard_name : null
}
