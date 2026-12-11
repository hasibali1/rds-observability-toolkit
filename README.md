# RDS Observability Toolkit

**Alarms, gap detection, and SLA-tiered alert routing for a fleet of Amazon RDS instances — Terraform to provision, Python to verify.**

I have spent 20+ years running database platforms — SQL Server, AWS RDS, and Postgres — including a 350+ instance hybrid estate, observability for 100+ RDS instances, EC2→RDS and Oracle/Postgres→RDS Postgres migrations via AWS DMS, and platform work that delivered ~$1.2M in annualized savings. The pattern I keep re-learning, in every estate, is this: **the databases that page you at 3 a.m. are rarely the ones you were watching. They are the ones nobody alarmed, nobody tagged, and nobody owned.**

This toolkit is the small, boring system I build to close that gap. It has two halves that check each other:

1. **Terraform** (`terraform/`) — provisions per-instance CloudWatch alarms, an SNS topic, and a fleet dashboard from a single list of instances.
2. **Python CLI** (`src/rds_observability/`) — inventories a live account, reports which instances lack alarms, tags, or sane backup config, and emits an SLA-tiered alert-routing config as JSON.

Terraform is the *intent*. The CLI is the *audit*. When they disagree, you have found drift — which is the entire point.

> Clean-room note: this is a from-scratch implementation of patterns I use professionally. It contains no employer code, configuration, account identifiers, or data. Every instance name in the examples and demo is fictional.

---

## The problem

RDS makes it easy to create a database and surprisingly easy to forget one. In a fleet of any size, four failure modes recur:

| Failure mode | What it looks like at 3 a.m. |
|---|---|
| **No alarms** | Storage fills, writes stop, and the first "alert" is a customer ticket. |
| **No owner / no tier** | An alarm fires into a channel nobody watches, or a dev box pages like prod. |
| **Backups in name only** | Retention is 1 day; the corruption is noticed on day 3. |
| **No response contract** | Everyone sees the page; nobody knows if they own it or how fast to move. |

Provisioning alarms by hand does not scale past a handful of instances, and provisioning them once does not survive contact with a year of console clicks, migrations, and new services. You need both a generator and a verifier.

## Architecture

```mermaid
flowchart LR
    subgraph Intent["Intent (Terraform)"]
        TFVARS["example.tfvars<br/>fleet list + thresholds"] --> TF["terraform/ module"]
        TF --> ALARMS["CloudWatch alarms<br/>per instance x metric"]
        TF --> SNS["SNS topic<br/>rds-alerts"]
        TF --> DASH["CloudWatch dashboard<br/>fleet overview"]
        ALARMS -->|ALARM + OK| SNS
    end

    subgraph Audit["Audit (Python CLI)"]
        CLI["rds-observability CLI"] --> INV["inventory.py<br/>boto3: RDS + CloudWatch"]
        INV --> CHECKS["checks.py<br/>alarms / tags / backup / resilience"]
        CHECKS --> REPORT["Report<br/>text or JSON, CI exit code"]
        CHECKS --> ROUTING["routing.py<br/>SLA-tiered routing JSON"]
    end

    RDS[("RDS fleet<br/>Postgres / SQL Server / MySQL")] --> INV
    ALARMS -.->|coverage checked against| CHECKS
    SNS --> PAGER["Pager / chat / ticket<br/>(your integration)"]
    ROUTING --> PAGER
```

The CLI is deliberately **read-only**. A reporting tool that can also mutate production needs a much harder conversation with security and change management; a read-only auditor gets run everywhere, including the accounts nobody wants to touch. Remediation stays in Terraform, where it is reviewed, planned, and state-managed.

### What gets alarmed

Every instance gets four alarms; read replicas get a fifth:

| Metric | Default threshold | Severity | Why |
|---|---|---|---|
| `CPUUtilization` | > 85% for 2×5 min | high | Sustained saturation; check top SQL before scaling. |
| `FreeableMemory` | < 512 MiB | high | Memory pressure precedes swapping/OOM behaviour. |
| `FreeStorageSpace` | < 10 GiB | critical | A full volume stops writes. This one pages. |
| `DatabaseConnections` | > 500 | high | Usually a leak or missing pooling, not real demand. |
| `ReplicaLag` *(replicas only)* | > 300 s | high | Stale reads are silent data-quality incidents. |

### What the CLI checks

- **Alarm coverage** — the same metric set Terraform provisions, verified against live CloudWatch. Composite alarms do not count as coverage; a composite wrapping missing children pages nobody.
- **Required tags** — `Environment`, `Owner`, `CostCenter`, `Tier` by default. Tags are not bureaucracy; they are the routing table and the chargeback ledger.
- **Backup config** — retention floor (default 7 days), backups disabled, missing backup window.
- **Resilience/security basics** — single-AZ prod primaries, deletion protection off, unencrypted storage.

### SLA-tiered routing

An alarm without a response contract is noise with a timestamp. The routing config maps **instance tier × severity** to an explicit contract:

| Tier | Critical | High | Medium | Low |
|---|---|---|---|---|
| **prod** | page primary, ack 5 min, escalate 15 min | page primary, ack 15 min | urgent ticket, ack 4 h | normal ticket |
| **staging** | urgent ticket, ack 1 h | urgent ticket, ack 4 h | normal ticket | digest |
| **dev** | normal ticket, ack 8 h | normal ticket | digest | digest |

Untagged instances default to **prod**. That is intentional: in every fleet I have inherited, the untagged instance was not unimportant — it was unowned. Fail towards paging, then fix the tag.

## Design decisions and trade-offs

**1. Generator + auditor, not just one.** Terraform alone drifts (console edits, instances created outside the module). An auditor alone produces reports nobody acts on. Together they form a loop: the CLI's findings are exactly the diff Terraform needs to close, and `--fail-on high` turns the audit into a CI gate so new instances cannot land unobserved.

**2. `for_each` over a fleet list, not copy-pasted alarm blocks.** Adding an instance is a one-line tfvars change; the alarm set is derived, so it cannot silently diverge from the inventory. The cost is a less obvious `main.tf` (a flattened spec list) — I accept that; the alternative is 400 lines of near-identical resources that nobody reviews.

**3. Replica-lag alarms only on replicas.** Alarming on a metric an instance never publishes creates permanently-insufficient-data alarms, and on-call learns to ignore the console. Alarm hygiene is a feature.

**4. `treat_missing_data = "notBreaching"`.** A stopped dev instance should not page anyone. The trade-off — a dead metric pipeline also will not page — is covered by the CLI audit, which flags instances whose alarms do not exist at all. Each layer covers the other's blind spot.

**5. Notify on OK as well as ALARM.** Recovery notifications let responders stand down. Without them, war rooms stay open for incidents that ended twenty minutes ago.

**6. Absolute byte thresholds, tunable per module instance.** CloudWatch RDS memory/storage metrics are absolute, and fleets mix instance classes. Rather than pretend one threshold fits all, thresholds are a typed variable with sane defaults, and the documented pattern for heterogeneous fleets is one module instance per tier. Percentage-based storage alarming needs metric math or a Lambda; that is listed under scale, below.

**7. boto3 is imported lazily; checks are pure functions.** `--help`, `--demo`, and the whole test suite run with zero AWS setup and no boto3 installed. The fastest way to evaluate a tool is to run it; the fastest way to kill adoption is a credential error on first contact. It also means the check logic is unit-tested with plain dataclasses and `unittest.mock` fakes shaped like boto3 responses — no moto, no network, no flakiness.

**8. Routing config is deterministic JSON.** Sorted keys, no timestamps. Regenerating it in CI produces a reviewable diff, not churn. Policy lives in `routing.py` under code review, not in a wiki page.

**9. Severity is assigned at detection time, tier at inventory time.** The same missing alarm is `high` on prod and `medium` on dev. Responders should never have to do that arithmetic during an incident.

## How to run

### CLI — demo mode (no AWS account needed)

Requires Python 3.10+. Nothing to install for the demo:

```bash
git clone <your-fork-url> rds-observability-toolkit
cd rds-observability-toolkit

PYTHONPATH=src python3 -m rds_observability --demo
PYTHONPATH=src python3 -m rds_observability --demo --format json
PYTHONPATH=src python3 -m rds_observability --demo --output-routing routing.json
```

The demo fleet is fictional but shaped like fleets I have actually inherited: one well-run prod primary, a replica missing its lag alarm, a legacy SQL Server instance nobody tagged with 1-day backups, and a dev box with backups off and unencrypted storage. Expect a report led by the critical/high findings, worst first, each with a concrete fix.

### CLI — live mode

```bash
pip install -r requirements.txt        # boto3, live mode only
# or: pip install .                    # installs the rds-observability entry point

rds-observability --region us-east-1
rds-observability --region us-east-1 --profile prod-readonly --format json
rds-observability --region us-east-1 --output-routing routing.json \
    --sns-topic-arn arn:aws:sns:us-east-1:<account-id>:rds-alerts

# CI gate: exit code 2 if anything high-or-worse is unobserved
rds-observability --region us-east-1 --fail-on high
```

Useful flags: `--min-backup-retention DAYS`, `--required-tags A,B,C`, `--help` for the full list. Credentials come from the standard AWS chain; a read-only role (`AmazonRDSReadOnlyAccess` + CloudWatch `DescribeAlarms`) is sufficient — by design.

### Terraform

```bash
cd terraform
cp example.tfvars terraform.tfvars   # edit: your instances, thresholds, tags
terraform init
terraform plan
terraform apply
```

Or consume it as a module from your own root (see `terraform/examples/main.tf`):

```hcl
module "rds_observability" {
  source = "./terraform"
  region = "us-east-1"

  instances = [
    { identifier = "prod-orders-pg-01",         engine = "postgres", tier = "prod" },
    { identifier = "prod-orders-pg-01-replica", engine = "postgres", tier = "prod", is_replica = true },
  ]

  thresholds = { replica_lag_seconds = 120 }  # override only what you disagree with
}
```

Then subscribe your pager/chat integration to the `sns_topic_arn` output, and run the CLI against the account to confirm coverage is clean.

### Tests

Standard library only — no pytest, no moto, no network:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The suite covers the check logic (including replica-only lag alarms and tier-dependent severity), the inventory layer against mocked boto3 paginators, the routing policy, and the CLI end-to-end in demo mode (text, JSON, routing file, CI exit code).

## Project layout

```
rds-observability-toolkit/
├── README.md
├── LICENSE                     # MIT
├── pyproject.toml              # packaging + rds-observability entry point
├── requirements.txt            # boto3 (live mode only)
├── src/rds_observability/
│   ├── cli.py                  # argparse CLI: --demo / --region / --fail-on ...
│   ├── inventory.py            # boto3 inventory (lazy import, injectable clients)
│   ├── checks.py               # pure gap checks: alarms/tags/backup/resilience
│   ├── routing.py              # tier x severity -> SLA response contract
│   ├── demo_data.py            # synthetic fleet for --demo
│   └── models.py               # dataclasses shared by live and demo modes
├── tests/                      # unittest + unittest.mock, offline
└── terraform/
    ├── main.tf                 # alarms (for_each), SNS topic, dashboard
    ├── variables.tf            # fleet list + typed thresholds with defaults
    ├── outputs.tf              # topic ARN, alarm ARNs/names, dashboard
    ├── versions.tf
    ├── example.tfvars          # fictional example fleet
    └── examples/main.tf        # consuming the module from a root module
```

## What I'd do at scale

This toolkit is intentionally the *floor*, not the ceiling. Running observability for 100+ RDS instances across a 350+ instance hybrid estate taught me where the floor ends:

- **Multi-account, multi-region fan-out.** One audit run per account is fine at five accounts and a toil farm at fifty. At scale: AWS Organizations + a scheduled Lambda/ECS task assuming a read-only role per account, findings centralised into one table, and the routing config generated per account from a single policy. Terraform moves to a per-account workspace or Terragrunt-style composition with the fleet list generated from the inventory API rather than hand-maintained tfvars — hand-maintained lists are where drift is born.
- **Percentage- and rate-based alarms.** Absolute free-storage thresholds misfire across instance sizes. The grown-up version uses CloudWatch metric math (free ÷ allocated) and, more importantly, *time-to-full* forecasting: "storage exhausts in 6 days at current growth" is an actionable ticket; "below 10 GiB" at 3 a.m. is a page you could have prevented. Same for connections as a percentage of `max_connections`, which varies by engine and class.
- **Anomaly detection where thresholds lie.** CPU and connection baselines differ by workload and by hour. CloudWatch anomaly-detection bands (or a seasonal model) cut false pages on batch-heavy systems — but only after the static floor exists. Anomaly detection on an unalarmed fleet is decoration.
- **Performance Insights + log-based signals.** The five metrics here catch resource exhaustion. The next tier is wait-event alarming (lock waits, IO latency), slow-query/error log metric filters, and `pg_stat_statements` / Query Store regression detection after migrations — the DMS cutover is exactly when query plans change under you.
- **AI-assisted DBOps triage.** I have built AI-assisted DBOps agents that take an alarm, pull Performance Insights top SQL, recent parameter-group and deployment changes, and draft a first-response summary before a human opens the console. The routing config in this repo is the contract such an agent needs: severity and tier decide whether the agent pages, tickets, or just annotates. The guardrail I insist on: the agent *recommends*, a human *approves* anything that mutates production. Autonomy is earned per-action, not granted per-agent.
- **SLOs and error budgets for the data tier.** Ack SLAs are a start. The mature version tracks availability/latency SLOs per tier, burns error budget on missed backup-restore drills (an untested backup is a hypothesis), and reports observability coverage itself as a KPI: "% of prod instances fully alarmed" belongs on the same dashboard as uptime.
- **Cost as an observability signal.** In a fleet this size, idle instances, oversized classes, and snapshot sprawl are six-figure line items — part of how I got to ~$1.2M in annualized savings was treating cost anomalies with the same alarm discipline as availability. The inventory pass here is the natural place to add idle/oversized detection.

## About the author

**Hasib Ahmed** — Senior Cloud Database Architect, 20+ years across SQL Server, AWS RDS, and Postgres; EC2→RDS and Oracle/Postgres→RDS Postgres migrations via AWS DMS; platform leadership for large hybrid database estates. Currently focused on Tech Lead / Manager / Director roles in database and data-platform engineering.

## License

MIT — see [LICENSE](LICENSE).
