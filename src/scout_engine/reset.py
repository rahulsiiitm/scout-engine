"""Turn a fork or copy into an empty instance without the previous owner's jobs and history."""
from __future__ import annotations

from pathlib import Path

_DELETE = ("data/archive/*.jsonl", "data/recovery-*.json", "data/crawl-cache.json", "data/scan-stats.json",
           "data/source-stats.json", "data/source-health.json", "data/preferences.json", "daily/*.md", "weekly/*.md",
           "jobs/*.md")
_EMPTY = {
    "data/opportunities.json": '{\n  "version": 3,\n  "opportunities": []\n}\n',
    "data/suppressions.jsonl": "",
    "run-log.md": "# Scout Run Log\n\n| Timestamp (IST) | Source | Result |\n| --- | --- | --- |\n",
    "jobs/README.md": "# Jobs and internships\n\nThe first scan fills this page.\n",
}


def reset_instance(root: str | Path = ".") -> int:
    base = Path(root)
    if not (base / "config" / "sources.yaml").exists():
        raise SystemExit("run this from the repository folder")
    changed = 0
    for pattern in _DELETE:
        for path in base.glob(pattern):
            path.unlink()
            changed += 1
    for name, content in _EMPTY.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        changed += 1
    return changed
