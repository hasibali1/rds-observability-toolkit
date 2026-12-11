import unittest

from rds_observability.checks import (
    CheckConfig,
    check_alarms,
    required_metrics,
    run_checks,
    summarise,
)
from rds_observability.demo_data import demo_fleet
from rds_observability.models import Alarm, Instance, Severity

FULL_TAGS = {
    "Environment": "prod",
    "Owner": "platform-db",
    "CostCenter": "cc-100",
    "Tier": "prod",
}


def healthy(**overrides) -> Instance:
    base = dict(
        identifier="prod-a-pg-01",
        engine="postgres",
        multi_az=True,
        storage_encrypted=True,
        deletion_protection=True,
        backup_retention_days=14,
        preferred_backup_window="06:00-06:30",
        tags=dict(FULL_TAGS),
    )
    base.update(overrides)
    return Instance(**base)


def alarms_for(inst: Instance, skip: set[str] | None = None) -> list[Alarm]:
    return [
        Alarm(name=f"a-{m}", metric_name=m, instance_id=inst.identifier)
        for m in required_metrics(inst)
        if m not in (skip or set())
    ]


class TestAlarmChecks(unittest.TestCase):
    def test_healthy_instance_has_no_findings(self):
        inst = healthy()
        self.assertEqual(run_checks([inst], alarms_for(inst)), [])

    def test_missing_alarm_is_high_on_prod_medium_on_dev(self):
        prod = healthy()
        dev = healthy(
            identifier="dev-a-pg-01",
            tags={**FULL_TAGS, "Tier": "dev", "Environment": "dev"},
        )
        findings = check_alarms(
            [prod, dev],
            alarms_for(prod, skip={"CPUUtilization"})
            + alarms_for(dev, skip={"CPUUtilization"}),
        )
        by_id = {f.instance_id: f.severity for f in findings}
        self.assertEqual(by_id["prod-a-pg-01"], Severity.HIGH)
        self.assertEqual(by_id["dev-a-pg-01"], Severity.MEDIUM)

    def test_replica_lag_required_only_for_replicas(self):
        primary = healthy()
        replica = healthy(identifier="prod-a-pg-01-replica", is_read_replica=True)
        self.assertNotIn("ReplicaLag", required_metrics(primary))
        self.assertIn("ReplicaLag", required_metrics(replica))
        findings = check_alarms([replica], alarms_for(replica, skip={"ReplicaLag"}))
        self.assertEqual(len(findings), 1)
        self.assertIn("ReplicaLag", findings[0].message)

    def test_alarm_for_other_instance_does_not_count(self):
        inst = healthy()
        other = healthy(identifier="prod-b-pg-01")
        findings = check_alarms([inst], alarms_for(other))
        self.assertEqual(len(findings), len(required_metrics(inst)))


class TestTagAndBackupChecks(unittest.TestCase):
    def test_untagged_instance_defaults_to_prod_tier(self):
        inst = healthy(tags={})
        self.assertEqual(inst.tier, "prod")
        categories = {f.category for f in run_checks([inst], alarms_for(inst))}
        self.assertIn("tags", categories)

    def test_backups_disabled_is_critical_on_prod(self):
        inst = healthy(backup_retention_days=0)
        findings = run_checks([inst], alarms_for(inst))
        self.assertTrue(
            any(
                f.category == "backup" and f.severity is Severity.CRITICAL
                for f in findings
            )
        )

    def test_short_retention_respects_configured_floor(self):
        inst = healthy(backup_retention_days=3)
        strict = run_checks([inst], alarms_for(inst), CheckConfig(min_backup_retention_days=7))
        lenient = run_checks([inst], alarms_for(inst), CheckConfig(min_backup_retention_days=3))
        self.assertTrue(any("below" in f.message for f in strict))
        self.assertFalse(any("below" in f.message for f in lenient))

    def test_single_az_prod_flagged_but_replica_exempt(self):
        primary = healthy(multi_az=False)
        replica = healthy(
            identifier="prod-a-pg-01-replica", multi_az=False, is_read_replica=True
        )
        findings = run_checks(
            [primary, replica], alarms_for(primary) + alarms_for(replica)
        )
        single_az = [f for f in findings if "single-AZ" in f.message]
        self.assertEqual([f.instance_id for f in single_az], ["prod-a-pg-01"])

    def test_unencrypted_storage_flagged(self):
        inst = healthy(storage_encrypted=False)
        findings = run_checks([inst], alarms_for(inst))
        self.assertTrue(any(f.category == "security" for f in findings))

    def test_findings_sorted_worst_first(self):
        instances, alarms = demo_fleet()
        findings = run_checks(instances, alarms)
        ranks = [f.severity.rank for f in findings]
        self.assertEqual(ranks, sorted(ranks, reverse=True))


class TestDemoFleet(unittest.TestCase):
    def test_demo_fleet_shape_and_summary(self):
        instances, alarms = demo_fleet()
        findings = run_checks(instances, alarms)
        summary = summarise(instances, findings)
        self.assertEqual(summary["instances"], 5)
        self.assertEqual(summary["instances_clean"], 1)  # prod-orders-pg-01
        self.assertEqual(summary["by_tier"], {"prod": 3, "staging": 1, "dev": 1})
        # The replica's only gap is its missing ReplicaLag alarm.
        replica = [f for f in findings if f.instance_id.endswith("-replica")]
        self.assertEqual(len(replica), 1)
        self.assertIn("ReplicaLag", replica[0].message)


if __name__ == "__main__":
    unittest.main()
