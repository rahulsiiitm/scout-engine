from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .intake import ingest_v3
from .gmail_sync import create_gmail_client, sync_messages
from .reporting import write_daily_report
from .apply_now import write_digest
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
    digest_time = schedule.get("apply_now_time")
    if digest_time:
        digest_due = datetime.strptime(digest_time, "%H:%M").time()
        if local.time() >= max(digest_due, start) and f"apply_now:{day}" not in done:
            tasks.append("apply_now")
    gmail_time = schedule.get("gmail_sync_time")
    if schedule.get("gmail_sync_enabled", False) and gmail_time:
        gmail_due = datetime.strptime(gmail_time, "%H:%M").time()
        if local.time() >= gmail_due and f"gmail_sync:{day}" not in done:
            tasks.append("gmail_sync")
    if local.time() >= report and f"report:{day}" not in done:
        tasks.append("report")
    return tasks


def _log(task: str, status: str, **fields) -> None:
    print(json.dumps({"timestamp": datetime.now(IST).isoformat(), "task": task, "status": status, **fields},
                     sort_keys=True), file=sys.stdout, flush=True)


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
                    result = ingest_v3(ledger, db_path=database)
                    _log(task, "completed", counts=result)
                elif task == "apply_now":
                    result = write_digest(repo, limit=int(config.get("apply_now_limit", 10)))
                    _log(task, "completed", pending=result["pending_total"], urgent=result["urgent_total"])
                elif task == "report":
                    result = write_daily_report(repo)
                    _log(task, "completed", confirmed=result["confirmed"])
                else:
                    gmail_config_path = Path(config.get("gmail_config", "config/gmail.yaml"))
                    try:
                        gmail_config = yaml.safe_load(gmail_config_path.read_text(encoding="utf-8"))
                        client = create_gmail_client(allow_interactive=False)
                        messages = client.fetch(gmail_config["search_query"], int(gmail_config.get("max_results_per_sync", 100)))
                        result = sync_messages(repo, messages, config_path=gmail_config_path)
                    except Exception as exc:
                        result = {"error_type": type(exc).__name__}
                        repo.add_exception(None, "gmail_sync_unavailable", json.dumps(result, sort_keys=True))
                        _log(task, "blocked", error_type=type(exc).__name__)
                    else:
                        _log(task, "completed", counts=result)
                done.add(f"{task}:{datetime.now(IST).date().isoformat()}")
                temporary = marker.with_suffix(".tmp")
                temporary.write_text(json.dumps(sorted(done)), encoding="utf-8")
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
                os.replace(temporary, marker)
            time.sleep(poll_seconds)
    finally:
        repo.close()
