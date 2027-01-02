from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_labels, load_profile, load_yaml
from .github_sync import GitHubClient
from .learning import learn_preferences
from .reports import write_weekly
from .reset import reset_instance
from .runner import push_github_issue_labels, reconcile_github_stage_labels, scan_structured_sources
from .source_health import load_health
from .source_stats import calculate_source_stats
from .state import SIZE_WARNING_BYTES, OpportunityStore
from .table import write_pages
from .applications.doctor import inspect_v3_ledger


def cmd_validate(_: argparse.Namespace) -> int:
    items = OpportunityStore().load()
    ids = [x.id for x in items]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate canonical opportunity IDs found")
    for item in items:
        if item.stage.value == "applied" and item.decision.value == "suppressed":
            raise SystemExit(f"{item.id}: applied opportunity cannot be suppressed")
    print(f"validated {len(items)} canonical opportunities")
    return 0


def cmd_applicant_doctor(args: argparse.Namespace) -> int:
    report = inspect_v3_ledger(args.path, max_age_hours=args.max_age_hours)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


def cmd_weekly(_: argparse.Namespace) -> int:
    path = write_weekly(OpportunityStore().load())
    print(path)
    return 0


def cmd_table(_: argparse.Namespace) -> int:
    profile = load_profile()
    source_cfg = load_yaml("config/sources.yaml")
    year = profile.get("candidate", {}).get("graduation_year")
    pages = write_pages(
        OpportunityStore().load(),
        graduation_year=int(year) if year is not None else None,
        has_publications=bool(profile.get("constraints", {}).get("research_publications", False)),
        regions=source_cfg.get("output", {}).get("regions"),
        hide_unseen_after_days=int(source_cfg.get("maintenance", {}).get("hide_unseen_after_days", 14)),
    )
    print(f"wrote {len(pages)} pages under jobs/")
    return 0


def cmd_health(_: argparse.Namespace) -> int:
    health = load_health()
    ledger = Path("data/opportunities.json")
    if ledger.exists() and ledger.stat().st_size > SIZE_WARNING_BYTES:
        print(f"::warning::{ledger} is {ledger.stat().st_size / 1e6:.0f} MB; GitHub rejects files over 100 MB")
    for key in health.get("broken", []):
        print(f"broken source: {key}")
    silent = sorted(key for key, state in health.get("sources", {}).items() if not state.get("last_good_count"))
    if silent:
        print(f"never returned a posting: {', '.join(silent)}")
    for alert in health.get("alerts", []):
        print(f"::error::{alert}")
    print(f"{len(health.get('alerts', []))} new alerts, {len(health.get('broken', []))} broken sources")
    return 1 if health.get("alerts") else 0


def cmd_reset(args: argparse.Namespace) -> int:
    if not args.yes:
        print("This deletes all collected jobs, application states and reports in this copy. Re-run with --yes.")
        return 2
    print(f"removed or emptied {reset_instance()} files; this copy now starts fresh")
    return 0


def cmd_stats(_: argparse.Namespace) -> int:
    stats = [s.to_dict() for s in calculate_source_stats(OpportunityStore().load())]
    path = Path("data/source-stats.json")
    path.write_text(json.dumps({"version": 1, "sources": stats}, indent=2) + "\n", encoding="utf-8")
    print(path)
    return 0


def cmd_learn(_: argparse.Namespace) -> int:
    weights = learn_preferences(OpportunityStore().load())
    path = Path("data/preferences.json")
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "note": "Bounded ranking nudges only; never bypass hard gates or alter fit score.",
                "role_weights": weights.role_weights,
                "source_weights": weights.source_weights,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(path)
    return 0


def cmd_labels(_: argparse.Namespace) -> int:
    GitHubClient.from_env().ensure_labels(load_labels())
    print("labels synchronized")
    return 0


def cmd_push_stages(_: argparse.Namespace) -> int:
    changed = push_github_issue_labels()
    print(f"synchronized labels on {changed} tracked issues")
    return 0


def cmd_scan(_: argparse.Namespace) -> int:
    result = scan_structured_sources(sync_github=True)
    print(json.dumps(result, sort_keys=True))
    return 0


def cmd_reconcile(_: argparse.Namespace) -> int:
    changed = reconcile_github_stage_labels()
    print(f"reconciled {changed} lifecycle updates")
    return 0


def cmd_daily(_: argparse.Namespace) -> int:
    cmd_validate(argparse.Namespace())
    cmd_reconcile(argparse.Namespace())
    cmd_scan(argparse.Namespace())
    cmd_push_stages(argparse.Namespace())
    cmd_table(argparse.Namespace())
    cmd_stats(argparse.Namespace())
    cmd_learn(argparse.Namespace())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout-engine")
    sub = parser.add_subparsers(dest="command", required=True)
    applicant = sub.add_parser("applicant", help="V4 application subsystem checks")
    applicant_sub = applicant.add_subparsers(dest="applicant_command", required=True)
    doctor = applicant_sub.add_parser("doctor", help="validate V3 ledger freshness and open status")
    doctor.add_argument("--path", default="data/opportunities.json")
    doctor.add_argument("--max-age-hours", type=float, default=None)
    doctor.set_defaults(handler=cmd_applicant_doctor)
    commands = {
        "validate": cmd_validate,
        "weekly": cmd_weekly,
        "table": cmd_table,
        "health": cmd_health,
        "stats": cmd_stats,
        "learn": cmd_learn,
        "labels": cmd_labels,
        "push-stages": cmd_push_stages,
        "scan": cmd_scan,
        "reconcile": cmd_reconcile,
        "daily": cmd_daily,
    }
    for name, handler in commands.items():
        sub.add_parser(name).set_defaults(handler=handler)
    reset = sub.add_parser("reset", help="start a new copy with no jobs or history")
    reset.add_argument("--yes", action="store_true")
    reset.set_defaults(handler=cmd_reset)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
