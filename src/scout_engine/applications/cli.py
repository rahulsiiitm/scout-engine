from __future__ import annotations

import argparse
import json

from .doctor import inspect_v3_ledger


def main() -> int:
    parser = argparse.ArgumentParser(prog="scout-applicant")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="validate V3 ledger freshness and open status")
    doctor.add_argument("--path", default="data/opportunities.json")
    doctor.add_argument("--max-age-hours", type=float, default=None)
    args = parser.parse_args()
    report = inspect_v3_ledger(args.path, max_age_hours=args.max_age_hours)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
