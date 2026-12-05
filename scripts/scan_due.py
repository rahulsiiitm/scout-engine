"""Decide whether a workflow run should scan. Standard library only: it runs before anything is installed.

The workflow has several timed starts a day because GitHub's timer can be hours late or skip a run.
The first timed run of an Indian calendar day scans; later ones stop. Runs started by hand always scan.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
STATS = "data/scan-stats.json"


def scan_due(event: str, stats_path: str | Path = STATS, now: datetime | None = None) -> tuple[bool, str]:
    if event != "schedule":
        return True, "started by hand"
    try:
        stamp = json.loads(Path(stats_path).read_text(encoding="utf-8"))["generated_at"]
        last = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError):
        # Unknown history must never silence the scan.
        return True, "no readable record of an earlier scan"
    today = (now or datetime.now(timezone.utc)).astimezone(IST).date()
    local = last.astimezone(IST)
    if local.date() >= today:
        return False, f"already scanned today at {local:%H:%M} IST"
    return True, f"last scan was {local:%Y-%m-%d %H:%M} IST"


def main() -> None:
    due, reason = scan_due(os.getenv("GITHUB_EVENT_NAME", ""))
    print(f"scan due: {due} ({reason})")
    output = os.getenv("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"due={'true' if due else 'false'}\n")


if __name__ == "__main__":
    main()
