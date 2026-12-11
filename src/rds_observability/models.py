"""Small, dependency-free data model shared by live and demo modes.

The inventory layer normalises boto3 responses (and the synthetic demo
fixture) into these dataclasses, so every check downstream is pure Python
and unit-testable without AWS credentials or even boto3 installed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def rank(self) -> int:
        return {"critical": 4, "high": 3, "medium": 2, "low": 1}[self.value]


@dataclass(frozen=True)
class Instance:
    identifier: str
    engine: str
    engine_version: str = ""
    instance_class: str = ""
    status: str = "available"
    multi_az: bool = False
    storage_encrypted: bool = True
    deletion_protection: bool = False
    backup_retention_days: int = 0
    preferred_backup_window: str = ""
    allocated_storage_gb: int = 0
    is_read_replica: bool = False
    source_instance: str = ""
    arn: str = ""
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def tier(self) -> str:
        """Business tier from tags; unknown instances are treated as prod.

        Defaulting an untagged instance to the *strictest* tier is deliberate:
        in a real fleet the untagged box is usually the one nobody owns and
        everybody depends on. Fail towards paging, then fix the tag.
        """
        raw = (self.tags.get("Tier") or self.tags.get("tier") or "").strip().lower()
        if raw in {"prod", "production", "critical", "tier-1", "tier1"}:
            return "prod"
        if raw in {"staging", "stage", "qa", "test", "tier-2", "tier2"}:
            return "staging"
        if raw in {"dev", "development", "sandbox", "tier-3", "tier3"}:
            return "dev"
        return "prod"


@dataclass(frozen=True)
class Alarm:
    name: str
    metric_name: str
    instance_id: str
    state: str = "OK"


@dataclass(frozen=True)
class Finding:
    instance_id: str
    category: str  # alarms | tags | backup | resilience | security
    severity: Severity
    message: str
    remediation: str

    def to_dict(self) -> dict[str, str]:
        return {
            "instance": self.instance_id,
            "category": self.category,
            "severity": self.severity.value,
            "message": self.message,
            "remediation": self.remediation,
        }
