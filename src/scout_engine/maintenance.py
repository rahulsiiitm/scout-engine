"""Keep the data file and logs from growing without limit."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Opportunity, Stage

_ARCHIVABLE_STAGES = {Stage.DISCOVERED, Stage.EXPIRED}
_ARCHIVED_DESCRIPTION = 400


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def split_archivable(opportunities: list[Opportunity], *, older_than_days: int,
                     now: datetime | None = None) -> tuple[list[Opportunity], list[Opportunity]]:
    """Return (keep, archive). Only long-closed postings that nobody acted on are archived.

    Anything with a funnel stage, a GitHub issue or no known last-seen date stays.
    """
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=older_than_days)
    keep: list[Opportunity] = []
    archive: list[Opportunity] = []
    for item in opportunities:
        seen = _parse(item.last_seen_utc)
        old = (item.source_status == "closed" and item.stage in _ARCHIVABLE_STAGES
               and item.issue_number is None and seen is not None and seen < cutoff)
        (archive if old else keep).append(item)
    return keep, archive


def append_to_archive(opportunities: list[Opportunity], directory: str | Path = "data/archive",
                      now: datetime | None = None) -> Path | None:
    """Append archived records, with shortened text, to this month's file."""
    if not opportunities:
        return None
    month = (now or datetime.now(timezone.utc)).strftime("%Y-%m")
    path = Path(directory) / f"{month}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for item in sorted(opportunities, key=lambda x: x.id):
            record = item.to_dict()
            record["description"] = item.description[:_ARCHIVED_DESCRIPTION]
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path


def prune_reports(directory: str | Path, *, keep: int) -> int:
    """Keep only the newest dated reports; older ones remain in Git history."""
    reports = sorted(Path(directory).glob("*.md"))
    old = reports[:-keep] if keep > 0 else []
    for path in old:
        path.unlink()
    return len(old)


def trim_lines(path: str | Path, *, keep: int, header_until: str | None = None) -> int:
    """Keep the newest `keep` entries (after an optional header). Older ones remain in Git history."""
    target = Path(path)
    if not target.exists():
        return 0
    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    start = 0
    if header_until is not None:
        for index, line in enumerate(lines):
            if line.startswith(header_until):
                start = index + 1
                break
        else:
            return 0
    # Entries are counted by their first line, so a multi-line error message is kept or dropped whole.
    starts = [i for i in range(start, len(lines))
              if header_until is None or lines[i].startswith("| ")]
    if len(starts) <= keep:
        return 0
    first = starts[-keep]
    target.write_text("".join(lines[:start] + lines[first:]), encoding="utf-8", newline="\n")
    return len(starts) - keep
