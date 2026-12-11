"""Synthetic fleet for ``--demo``.

Every identifier here is invented. The fleet is shaped like the ones I have
actually inherited: one well-run prod primary, one replica missing its lag
alarm, one legacy SQL Server box nobody tagged, backups measured in hours,
and a dev instance quietly holding the only copy of something important.
"""

from __future__ import annotations

from .checks import required_metrics
from .models import Alarm, Instance

_FULL_TAGS_PROD = {
    "Environment": "prod",
    "Owner": "platform-db",
    "CostCenter": "cc-100",
    "Tier": "prod",
}


def demo_fleet() -> tuple[list[Instance], list[Alarm]]:
    instances = [
        Instance(
            identifier="prod-orders-pg-01",
            engine="postgres",
            engine_version="15.4",
            instance_class="db.r6g.2xlarge",
            multi_az=True,
            storage_encrypted=True,
            deletion_protection=True,
            backup_retention_days=14,
            preferred_backup_window="06:00-06:30",
            allocated_storage_gb=500,
            arn="arn:aws:rds:us-east-1:<account-id>:db:prod-orders-pg-01",
            tags=dict(_FULL_TAGS_PROD),
        ),
        Instance(
            identifier="prod-orders-pg-01-replica",
            engine="postgres",
            engine_version="15.4",
            instance_class="db.r6g.xlarge",
            multi_az=False,
            storage_encrypted=True,
            deletion_protection=True,
            backup_retention_days=7,
            preferred_backup_window="06:00-06:30",
            allocated_storage_gb=500,
            is_read_replica=True,
            source_instance="prod-orders-pg-01",
            arn="arn:aws:rds:us-east-1:<account-id>:db:prod-orders-pg-01-replica",
            tags=dict(_FULL_TAGS_PROD),
        ),
        Instance(
            identifier="prod-billing-sqlserver-01",
            engine="sqlserver-se",
            engine_version="15.00.4073.23.v1",
            instance_class="db.m5.xlarge",
            multi_az=False,
            storage_encrypted=True,
            deletion_protection=False,
            backup_retention_days=1,
            preferred_backup_window="",
            allocated_storage_gb=200,
            arn="arn:aws:rds:us-east-1:<account-id>:db:prod-billing-sqlserver-01",
            tags={"Environment": "prod"},  # Owner/CostCenter/Tier never set
        ),
        Instance(
            identifier="staging-api-mysql-01",
            engine="mysql",
            engine_version="8.0.36",
            instance_class="db.t3.medium",
            multi_az=False,
            storage_encrypted=True,
            deletion_protection=False,
            backup_retention_days=3,
            preferred_backup_window="07:00-07:30",
            allocated_storage_gb=100,
            arn="arn:aws:rds:us-east-1:<account-id>:db:staging-api-mysql-01",
            tags={
                "Environment": "staging",
                "Owner": "api-team",
                "CostCenter": "cc-200",
                "Tier": "staging",
            },
        ),
        Instance(
            identifier="dev-sandbox-pg-01",
            engine="postgres",
            engine_version="14.9",
            instance_class="db.t3.small",
            multi_az=False,
            storage_encrypted=False,
            deletion_protection=False,
            backup_retention_days=0,
            preferred_backup_window="",
            allocated_storage_gb=20,
            arn="arn:aws:rds:us-east-1:<account-id>:db:dev-sandbox-pg-01",
            tags={
                "Environment": "dev",
                "Owner": "unassigned",
                "CostCenter": "cc-999",
                "Tier": "dev",
            },
        ),
    ]

    # Alarm coverage: prod primary is complete; the replica is missing
    # ReplicaLag; billing has CPU only; staging/dev have none.
    coverage: dict[str, set[str]] = {
        "prod-orders-pg-01": set(required_metrics(instances[0])),
        "prod-orders-pg-01-replica": set(required_metrics(instances[1]))
        - {"ReplicaLag"},
        "prod-billing-sqlserver-01": {"CPUUtilization"},
        "staging-api-mysql-01": set(),
        "dev-sandbox-pg-01": set(),
    }
    alarms = [
        Alarm(
            name=f"rds-{instance_id}-{metric.lower()}",
            metric_name=metric,
            instance_id=instance_id,
        )
        for instance_id, metrics in coverage.items()
        for metric in sorted(metrics)
    ]
    return instances, alarms
