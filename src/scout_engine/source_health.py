"""Notice job sources that used to work and have stopped."""
from __future__ import annotations

import json
from pathlib import Path

HEALTH_PATH = "data/source-health.json"
MEANINGFUL_COUNT = 5
BAD_RUNS_BEFORE_ALERT = 2
MASS_FAILURE_SHARE = 0.25


def update_health(previous: dict, results: dict[str, int | None]) -> dict:
    """Fold one scan into the health record. A result is the number of postings, or None for an error.

    A source is broken after two bad runs in a row, if it once returned a meaningful number of postings.
    It is reported in `alerts` only on the run where it crosses that line, so a dead board fails one run,
    not every run. Sources that have never worked are not alerted.
    """
    known = dict(previous.get("sources") or {})
    sources: dict[str, dict] = {}
    alerts: list[str] = []
    broken: list[str] = []
    for key, count in sorted(results.items()):
        state = dict(known.get(key) or {"last_good_count": 0, "bad_runs": 0})
        was_meaningful = state["last_good_count"] >= MEANINGFUL_COUNT
        if count is None or (count == 0 and was_meaningful):
            state["bad_runs"] += 1
        else:
            state["bad_runs"] = 0
            if count > 0:
                state["last_good_count"] = count
        if was_meaningful and state["bad_runs"] >= BAD_RUNS_BEFORE_ALERT:
            broken.append(key)
            if state["bad_runs"] == BAD_RUNS_BEFORE_ALERT:
                alerts.append(f"{key} returned {state['last_good_count']} postings before and nothing "
                              f"for {BAD_RUNS_BEFORE_ALERT} runs")
        sources[key] = state
    failed = sum(1 for count in results.values() if count is None)
    if results and failed / len(results) > MASS_FAILURE_SHARE:
        alerts.append(f"{failed} of {len(results)} sources failed in this run")
    if results and not any(results.values()):
        alerts.append("no source returned any posting in this run")
    return {"version": 1, "sources": sources, "broken": broken, "alerts": alerts}


def load_health(path: str | Path = HEALTH_PATH) -> dict:
    target = Path(path)
    if not target.exists():
        return {"version": 1, "sources": {}, "broken": [], "alerts": []}
    return json.loads(target.read_text(encoding="utf-8"))


def record_health(results: dict[str, int | None], path: str | Path = HEALTH_PATH) -> dict:
    health = update_health(load_health(path), results)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(health, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return health
