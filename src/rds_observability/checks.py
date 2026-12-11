"""Gap checks: what *should* exist on every RDS instance vs. what does.

Each check is a pure function of (instances, alarms, config) -> findings.
That is the whole testability story: no AWS calls happen here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Alarm, Finding, Instance, Severity

#: CloudWatch metrics every RDS instance should alarm on. Replica lag is
#: added only for read replicas -- alarming on a metric that never publishes
#: trains on-call to ignore the console, which is worse than no alarm.
BASE_REQUIRED_METRICS: dict[str, str] = {
    "CPUUtilization": "CPU saturation",
    "FreeableMemory": "freeable memory exhaustion",
    "FreeStorageSpace": "storage exhaustion",
    "DatabaseConnections": "connection exhaustion",
}
REPLICA_REQUIRED_METRICS: dict[str, str] = {
    "ReplicaLag": "read-replica lag",
}

DEFAULT_REQUIRED_TAGS = ("Environment", "Owner", "CostCenter", "Tier")


@dataclass(frozen=True)
class CheckConfig:
    required_tags: tuple[str, ...] = DEFAULT_REQUIRED_TAGS
    min_backup_retention_days: int = 7
    require_multi_az_for_prod: bool = True
    require_deletion_protection_for_prod: bool = True


def required_metrics(instance: Instance) -> dict[str, str]:
    metrics = dict(BASE_REQUIRED_METRICS)
    if instance.is_read_replica:
        metrics.update(REPLICA_REQUIRED_METRICS)
    return metrics


def _severity_for(instance: Instance, prod: Severity, other: Severity) -> Severity:
    return prod if instance.tier == "prod" else other


def check_alarms(
    instances: list[Instance], alarms: list[Alarm]
) -> list[Finding]:
    """Flag instances missing one or more required CloudWatch alarms."""
    covered: dict[str, set[str]] = {}
    for alarm in alarms:
        if alarm.instance_id:
            covered.setdefault(alarm.instance_id, set()).add(alarm.metric_name)

    findings: list[Finding] = []
    for inst in instances:
        have = covered.get(inst.identifier, set())
        for metric, label in required_metrics(inst).items():
            if metric not in have:
                findings.append(
                    Finding(
                        instance_id=inst.identifier,
                        category="alarms",
                        severity=_severity_for(inst, Severity.HIGH, Severity.MEDIUM),
                        message=f"no CloudWatch alarm for {metric} ({label})",
                        remediation=(
                            "Apply the Terraform module in terraform/ with this "
                            "instance in var.instances, or create the alarm and "
                            "route it to the fleet SNS topic."
                        ),
                    )
                )
    return findings


def check_tags(
    instances: list[Instance], config: CheckConfig
) -> list[Finding]:
    findings: list[Finding] = []
    for inst in instances:
        missing = [t for t in config.required_tags if not inst.tags.get(t)]
        if missing:
            findings.append(
                Finding(
                    instance_id=inst.identifier,
                    category="tags",
                    severity=Severity.MEDIUM,
                    message=f"missing required tag(s): {', '.join(missing)}",
                    remediation=(
                        "Tag the instance. Owner/CostCenter drive routing and "
                        "chargeback; Tier drives the SLA in the routing config. "
                        "Untagged instances default to prod-tier paging."
                    ),
                )
            )
    return findings


def check_backup_and_resilience(
    instances: list[Instance], config: CheckConfig
) -> list[Finding]:
    findings: list[Finding] = []
    for inst in instances:
        if inst.backup_retention_days <= 0:
            findings.append(
                Finding(
                    inst.identifier,
                    "backup",
                    _severity_for(inst, Severity.CRITICAL, Severity.HIGH),
                    "automated backups disabled (retention = 0 days)",
                    "Set BackupRetentionPeriod to at least "
                    f"{config.min_backup_retention_days} days and verify a "
                    "restore, not just a snapshot.",
                )
            )
        elif inst.backup_retention_days < config.min_backup_retention_days:
            findings.append(
                Finding(
                    inst.identifier,
                    "backup",
                    _severity_for(inst, Severity.HIGH, Severity.MEDIUM),
                    f"backup retention {inst.backup_retention_days}d is below "
                    f"the {config.min_backup_retention_days}d floor",
                    "Raise BackupRetentionPeriod; retention shorter than the "
                    "time it takes to notice silent corruption is decoration.",
                )
            )
        if not inst.preferred_backup_window:
            findings.append(
                Finding(
                    inst.identifier,
                    "backup",
                    Severity.LOW,
                    "no preferred backup window set",
                    "Pin the backup window outside peak load so snapshot I/O "
                    "does not compete with the workload it protects.",
                )
            )
        if (
            config.require_multi_az_for_prod
            and inst.tier == "prod"
            and not inst.multi_az
            and not inst.is_read_replica
        ):
            findings.append(
                Finding(
                    inst.identifier,
                    "resilience",
                    Severity.HIGH,
                    "prod instance is single-AZ",
                    "Enable Multi-AZ, or document the accepted RTO and the "
                    "restore runbook that backs it.",
                )
            )
        if (
            config.require_deletion_protection_for_prod
            and inst.tier == "prod"
            and not inst.deletion_protection
        ):
            findings.append(
                Finding(
                    inst.identifier,
                    "resilience",
                    Severity.MEDIUM,
                    "deletion protection is off on a prod instance",
                    "Enable DeletionProtection; it costs nothing and has "
                    "saved more databases than any alarm I have written.",
                )
            )
        if not inst.storage_encrypted:
            findings.append(
                Finding(
                    inst.identifier,
                    "security",
                    _severity_for(inst, Severity.HIGH, Severity.MEDIUM),
                    "storage is not encrypted at rest",
                    "Snapshot, copy with KMS encryption, restore, and cut "
                    "over -- RDS cannot encrypt an existing instance in place.",
                )
            )
    return findings


def run_checks(
    instances: list[Instance],
    alarms: list[Alarm],
    config: CheckConfig | None = None,
) -> list[Finding]:
    """Run every check and return findings, worst first."""
    cfg = config or CheckConfig()
    findings = (
        check_alarms(instances, alarms)
        + check_tags(instances, cfg)
        + check_backup_and_resilience(instances, cfg)
    )
    return sorted(
        findings,
        key=lambda f: (-f.severity.rank, f.instance_id, f.category, f.message),
    )


def summarise(instances: list[Instance], findings: list[Finding]) -> dict:
    by_severity = {s.value: 0 for s in Severity}
    for f in findings:
        by_severity[f.severity.value] += 1
    flagged = {f.instance_id for f in findings}
    return {
        "instances": len(instances),
        "instances_with_findings": len(flagged),
        "instances_clean": len(instances) - len(flagged),
        "findings": len(findings),
        "by_severity": by_severity,
        "by_tier": {
            tier: sum(1 for i in instances if i.tier == tier)
            for tier in ("prod", "staging", "dev")
        },
    }
