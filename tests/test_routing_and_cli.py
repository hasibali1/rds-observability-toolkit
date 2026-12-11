import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from rds_observability.cli import main
from rds_observability.demo_data import demo_fleet
from rds_observability.models import Severity
from rds_observability.routing import build_routing_config, route_for


class TestRouting(unittest.TestCase):
    def test_prod_critical_pages_with_five_minute_ack(self):
        route = route_for("prod", Severity.CRITICAL)
        self.assertEqual(route["response_tier"], "page-primary")
        self.assertEqual(route["ack_sla_minutes"], 5)
        self.assertEqual(route["escalate_to"], "page-secondary")

    def test_dev_low_goes_to_digest_not_a_pager(self):
        route = route_for("dev", Severity.LOW)
        self.assertEqual(route["channel"], "digest")
        self.assertIsNone(route["ack_sla_minutes"])

    def test_unknown_tier_fails_towards_prod(self):
        self.assertEqual(
            route_for("mystery", Severity.HIGH), route_for("prod", Severity.HIGH)
        )

    def test_config_is_sorted_and_complete(self):
        instances, _ = demo_fleet()
        config = build_routing_config(instances, sns_topic_arn="arn:example")
        ids = [entry["instance"] for entry in config["instances"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(config["sns_topic_arn"], "arn:example")
        for entry in config["instances"]:
            self.assertEqual(
                set(entry["severities"]),
                {"critical", "high", "medium", "low"},
            )
        # Deterministic: regenerating yields byte-identical JSON (clean diffs).
        again = build_routing_config(instances, sns_topic_arn="arn:example")
        self.assertEqual(json.dumps(config), json.dumps(again))


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_demo_text_report(self):
        code, out, _ = self.run_cli(["--demo"])
        self.assertEqual(code, 0)
        self.assertIn("RDS observability report", out)
        self.assertIn("prod-billing-sqlserver-01", out)
        self.assertIn("ReplicaLag", out)

    def test_demo_json_report(self):
        code, out, _ = self.run_cli(["--demo", "--format", "json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["instances"], 5)
        self.assertTrue(payload["findings"])
        self.assertEqual(len(payload["routing"]["instances"]), 5)

    def test_fail_on_gate_returns_exit_2(self):
        code, _, _ = self.run_cli(["--demo", "--fail-on", "high"])
        self.assertEqual(code, 2)

    def test_output_routing_writes_valid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            code, _, err = self.run_cli(
                ["--demo", "--output-routing", str(path)]
            )
            self.assertEqual(code, 0)
            self.assertIn("routing config written", err)
            config = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(config["version"], 1)
            self.assertEqual(len(config["instances"]), 5)


if __name__ == "__main__":
    unittest.main()
