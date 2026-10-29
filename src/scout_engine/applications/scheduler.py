from __future__ import annotations

import json
import signal
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .intake import ingest_v3
from .reporting import write_daily_report
from .repository import ApplicantRepository

IST = ZoneInfo("Asia/Kolkata")


def due_tasks(now: datetime, schedule: dict, done: set[str]) -> list[str]:
    local = now.astimezone(IST)
    tasks = []
    discovery = datetime.strptime(schedule["v3_discovery_time"], "%H:%M").time()
    start = (datetime.combine(local.date(), discovery, IST) + timedelta(minutes=int(schedule["application_delay_minutes"]))).time()
    report = datetime.strptime(schedule["report_time"], "%H:%M").time()
    day = local.date().isoformat()
    if local.time() >= start and f"ingest:{day}" not in done:
        tasks.append("ingest")
    if local.time() >= report and f"report:{day}" not in done:
        tasks.append("report")
    return tasks


def run_worker(database: str | Path, ledger: str | Path, schedule_path: str | Path, *, poll_seconds: int = 30,
               stop_requested=lambda: False) -> None:
    config = yaml.safe_load(Path(schedule_path).read_text(encoding="utf-8"))
    data_dir = Path(database).parent
    marker = data_dir / "scheduler-runs.json"
    repo = ApplicantRepository(database)
    repo.recover_inflight()
    try:
        while not stop_requested():
            done = set(json.loads(marker.read_text(encoding="utf-8"))) if marker.exists() else set()
            for task in due_tasks(datetime.now(IST), config, done):
                if task == "ingest":
                    ingest_v3(ledger)
                else:
                    write_daily_report(repo)
                done.add(f"{task}:{datetime.now(IST).date().isoformat()}")
                marker.write_text(json.dumps(sorted(done)), encoding="utf-8")
            time.sleep(poll_seconds)
    finally:
        repo.close()
