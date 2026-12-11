"""Live inventory via boto3.

boto3 is imported lazily, inside the one function that needs it. That keeps
``--help``, ``--demo`` and the entire test suite runnable on a laptop with
zero AWS setup -- the fastest way to evaluate a tool is to run it, and the
fastest way to kill adoption is a credential error on first contact.

Clients are injectable (``rds_client=`` / ``cw_client=``) so tests drive this
module with ``unittest.mock`` fakes shaped like real boto3 responses.
"""

from __future__ import annotations

from typing import Any

from .models import Alarm, Instance


def _paginate(client: Any, operation: str, result_key: str, **kwargs: Any):
    paginator = client.get_paginator(operation)
    for page in paginator.paginate(**kwargs):
        yield from page.get(result_key, [])


def normalise_instance(raw: dict, tags: dict[str, str]) -> Instance:
    """Map one ``describe_db_instances`` record onto the internal model."""
    return Instance(
        identifier=raw.get("DBInstanceIdentifier", ""),
        engine=raw.get("Engine", ""),
        engine_version=raw.get("EngineVersion", ""),
        instance_class=raw.get("DBInstanceClass", ""),
        status=raw.get("DBInstanceStatus", ""),
        multi_az=bool(raw.get("MultiAZ", False)),
        storage_encrypted=bool(raw.get("StorageEncrypted", False)),
        deletion_protection=bool(raw.get("DeletionProtection", False)),
        backup_retention_days=int(raw.get("BackupRetentionPeriod") or 0),
        preferred_backup_window=raw.get("PreferredBackupWindow", "") or "",
        allocated_storage_gb=int(raw.get("AllocatedStorage") or 0),
        is_read_replica=bool(raw.get("ReadReplicaSourceDBInstanceIdentifier")),
        source_instance=raw.get("ReadReplicaSourceDBInstanceIdentifier", "") or "",
        arn=raw.get("DBInstanceArn", "") or "",
        tags=dict(tags),
    )


def fetch_instances(rds_client: Any) -> list[Instance]:
    instances: list[Instance] = []
    for raw in _paginate(rds_client, "describe_db_instances", "DBInstances"):
        tags: dict[str, str] = {}
        arn = raw.get("DBInstanceArn")
        if arn:
            resp = rds_client.list_tags_for_resource(ResourceName=arn)
            tags = {
                t["Key"]: t.get("Value", "")
                for t in resp.get("TagList", [])
                if t.get("Key")
            }
        instances.append(normalise_instance(raw, tags))
    return sorted(instances, key=lambda i: i.identifier)


def fetch_alarms(cw_client: Any) -> list[Alarm]:
    """All metric alarms, reduced to (instance, metric) coverage.

    Composite alarms are ignored on purpose: a composite that wraps missing
    children pages nobody. Coverage must come from real metric alarms.
    """
    alarms: list[Alarm] = []
    for raw in _paginate(cw_client, "describe_alarms", "MetricAlarms"):
        if raw.get("Namespace") != "AWS/RDS":
            continue
        instance_id = ""
        for dim in raw.get("Dimensions", []):
            if dim.get("Name") == "DBInstanceIdentifier":
                instance_id = dim.get("Value", "")
        alarms.append(
            Alarm(
                name=raw.get("AlarmName", ""),
                metric_name=raw.get("MetricName", ""),
                instance_id=instance_id,
                state=raw.get("StateValue", ""),
            )
        )
    return alarms


def make_clients(region: str | None = None, profile: str | None = None):
    """Build real boto3 clients. The only boto3 import in the codebase."""
    try:
        import boto3  # noqa: PLC0415 - lazy by design, see module docstring
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise SystemExit(
            "boto3 is required for live mode: pip install -r requirements.txt\n"
            "(--demo runs without it.)"
        ) from exc
    session = boto3.Session(region_name=region, profile_name=profile)
    return session.client("rds"), session.client("cloudwatch")


def fetch_live(region: str | None = None, profile: str | None = None):
    rds_client, cw_client = make_clients(region=region, profile=profile)
    return fetch_instances(rds_client), fetch_alarms(cw_client)
