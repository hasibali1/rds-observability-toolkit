"""Command-line interface.

    rds-observability --demo
    rds-observability --region us-east-1 --format json
    rds-observability --region us-east-1 --output-routing routing.json \
        --fail-on high          # CI gate: non-zero exit on high+ findings

Read-only by design. This tool reports and generates config; the Terraform
module is what changes infrastructure. Separating "detect" from "remediate"
keeps the blast radius of a reporting tool at zero, which is how you get
permission to run it against production accounts in the first place.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .checks import DEFAULT_REQUIRED_TAGS, CheckConfig, run_checks, summarise
from .models import Severity
from .routing import build_routing_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rds-observability",
        description=(
            "Inventory RDS instances, report missing alarms/tags/backup "
            "config, and emit an SLA-tiered alert-routing config."
        ),
        epilog=(
            "Examples:\n"
            "  rds-observability --demo\n"
            "  rds-observability --region us-east-1 --format json\n"
            "  rds-observability --demo --output-routing routing.json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="run against a synthetic fleet; no AWS account or boto3 needed",
    )
    parser.add_argument("--region", default=None, help="AWS region (live mode)")
    parser.add_argument("--profile", default=None, help="AWS CLI profile (live mode)")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="report format (default: text)",
    )
    parser.add_argument(
        "--output-routing",
        metavar="PATH",
        default=None,
        help="write the SLA-tiered alert-routing config JSON to PATH",
    )
    parser.add_argument(
        "--sns-topic-arn",
        default=None,
        help="SNS topic ARN recorded in the routing config",
    )
    parser.add_argument(
        "--min-backup-retention",
        type=int,
        default=7,
        metavar="DAYS",
        help="minimum acceptable automated-backup retention (default: 7)",
    )
    parser.add_argument(
        "--required-tags",
        default=",".join(DEFAULT_REQUIRED_TAGS),
        metavar="A,B,C",
        help=f"comma-separated required tags (default: {','.join(DEFAULT_REQUIRED_TAGS)})",
    )
    parser.add_argument(
        "--fail-on",
        choices=tuple(s.value for s in Severity),
        default=None,
        help="exit 2 if any finding is at or above this severity (CI gate)",
    )
    return parser


def render_text(instances, findings, summary) -> str:
    lines = [
        "RDS observability report",
        "=" * 72,
        f"Instances: {summary['instances']}  "
        f"clean: {summary['instances_clean']}  "
        f"with findings: {summary['instances_with_findings']}  "
        f"(prod {summary['by_tier']['prod']} / "
        f"staging {summary['by_tier']['staging']} / "
        f"dev {summary['by_tier']['dev']})",
        "Findings by severity: "
        + ", ".join(
            f"{sev}={count}" for sev, count in summary["by_severity"].items()
        ),
        "",
    ]
    if not findings:
        lines.append("No findings. Every instance has its alarms, tags, and backups.")
        return "\n".join(lines)

    # Group by instance, instances ordered by their worst finding (findings
    # arrive worst-first, so first appearance is that order), findings within
    # an instance worst-first.
    grouped: dict[str, list] = {}
    for f in findings:
        grouped.setdefault(f.instance_id, []).append(f)
    by_id = {i.identifier: i for i in instances}
    tier_order = {"prod": 0, "staging": 1, "dev": 2}
    ordered = sorted(
        grouped.items(),
        key=lambda kv: (
            -max(f.severity.rank for f in kv[1]),
            tier_order.get(by_id[kv[0]].tier, 0),
            kv[0],
        ),
    )
    for instance_id, group in ordered:
        inst = by_id[instance_id]
        lines.append(
            f"{instance_id}  [{inst.engine} {inst.engine_version}, tier={inst.tier}]"
        )
        for f in group:
            lines.append(f"  [{f.severity.value.upper():8}] ({f.category}) {f.message}")
            lines.append(f"             fix: {f.remediation}")
        lines.append("")
    return "\n".join(lines).rstrip()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.demo:
        from .demo_data import demo_fleet

        instances, alarms = demo_fleet()
    else:
        from .inventory import fetch_live

        instances, alarms = fetch_live(region=args.region, profile=args.profile)

    config = CheckConfig(
        required_tags=tuple(
            t.strip() for t in args.required_tags.split(",") if t.strip()
        ),
        min_backup_retention_days=args.min_backup_retention,
    )
    findings = run_checks(instances, alarms, config)
    summary = summarise(instances, findings)
    routing = build_routing_config(instances, sns_topic_arn=args.sns_topic_arn)

    if args.output_routing:
        Path(args.output_routing).write_text(
            json.dumps(routing, indent=2) + "\n", encoding="utf-8"
        )
        print(f"routing config written to {args.output_routing}", file=sys.stderr)

    if args.format == "json":
        print(
            json.dumps(
                {
                    "summary": summary,
                    "findings": [f.to_dict() for f in findings],
                    "routing": routing,
                },
                indent=2,
            )
        )
    else:
        print(render_text(instances, findings, summary))

    if args.fail_on:
        threshold = Severity(args.fail_on).rank
        if any(f.severity.rank >= threshold for f in findings):
            return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
