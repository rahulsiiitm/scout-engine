from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from cryptography.fernet import Fernet
from scout_engine.applications.backup import backup_database, restore_database
from scout_engine.applications.reporting import build_daily_report, render_markdown
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.scheduler import due_tasks
from scout_engine.applications import scheduler

def test_report_counts_match_database(tmp_path):
    repo = ApplicantRepository(tmp_path / "app.sqlite3")
    report = build_daily_report(repo, now=datetime(2026, 10, 29, 15, tzinfo=ZoneInfo("Asia/Kolkata")))
    counts = {r["state"]: r["count"] for r in repo.conn.execute("SELECT state,COUNT(*) count FROM jobs GROUP BY state")}
    assert report["discovered"] == report["attempted"] == report["confirmed"] == 0
    assert report["current_state_counts"] == counts
    assert "## Assisted packets" in render_markdown(report)
    repo.close()

def test_schedule_applies_ist_delay_and_once_per_task():
    schedule = {"v3_discovery_time": "07:37", "application_delay_minutes": 30, "report_time": "20:00"}
    before = datetime(2026, 10, 29, 8, 6, tzinfo=ZoneInfo("Asia/Kolkata"))
    after = datetime(2026, 10, 29, 8, 7, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert due_tasks(before, schedule, set()) == []
    assert due_tasks(after, schedule, set()) == ["ingest"]
    assert due_tasks(after, schedule, {"ingest:2026-10-29"}) == []
    assert due_tasks(datetime(2026, 10, 29, 20, 0, tzinfo=ZoneInfo("Asia/Kolkata")), schedule, {"ingest:2026-10-29"}) == ["report"]
    with_gmail = schedule | {"gmail_sync_enabled": True, "gmail_sync_time": "19:30"}
    at_report = datetime(2026, 10, 29, 20, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert due_tasks(at_report, with_gmail, {"ingest:2026-10-29"}) == ["gmail_sync", "report"]
    assert due_tasks(at_report, with_gmail, {"ingest:2026-10-29", "gmail_sync:2026-10-29"}) == ["report"]

def test_worker_persists_run_markers_across_restarts(tmp_path, monkeypatch):
    monkeypatch.setenv("APPLICANT_DATA_DIR", str(tmp_path / "private"))
    monkeypatch.setattr(scheduler.time, "sleep", lambda _: None)
    ledger = tmp_path / "opportunities.json"
    ledger.write_text('{"version":3,"opportunities":[]}', encoding="utf-8")
    schedule = tmp_path / "schedule.yaml"
    schedule.write_text("version: 1\ntimezone: Asia/Kolkata\nv3_discovery_time: '00:00'\napplication_delay_minutes: 0\nreport_time: '00:00'\n", encoding="utf-8")
    db = tmp_path / "private" / "app.sqlite3"
    for _ in range(2):
        checks = {"count": 0}
        def stop():
            checks["count"] += 1
            return checks["count"] > 1
        scheduler.run_worker(db, ledger, schedule, poll_seconds=1, stop_requested=stop)
    markers = (tmp_path / "private" / "scheduler-runs.json").read_text(encoding="utf-8")
    assert '"ingest:' in markers and '"report:' in markers

def test_worker_gmail_sync_never_starts_interactive_oauth(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APPLICANT_DATA_DIR", str(tmp_path / "private"))
    monkeypatch.setattr(scheduler.time, "sleep", lambda _: None)
    def no_interactive_auth(*, allow_interactive):
        assert allow_interactive is False
        raise RuntimeError("token required")
    monkeypatch.setattr(scheduler, "create_gmail_client", no_interactive_auth)
    ledger = tmp_path / "opportunities.json"
    ledger.write_text('{"version":3,"opportunities":[]}', encoding="utf-8")
    gmail_config = tmp_path / "gmail.yaml"
    gmail_config.write_text("search_query: label:ScoutApplications\nmax_results_per_sync: 25\n", encoding="utf-8")
    schedule = tmp_path / "schedule.yaml"
    schedule.write_text(f"version: 1\ntimezone: Asia/Kolkata\nv3_discovery_time: '23:59'\napplication_delay_minutes: 0\nreport_time: '23:59'\ngmail_sync_enabled: true\ngmail_sync_time: '00:00'\ngmail_config: '{gmail_config.as_posix()}'\n", encoding="utf-8")
    checks = {"count": 0}
    def stop():
        checks["count"] += 1
        return checks["count"] > 1
    scheduler.run_worker(tmp_path / "private" / "app.sqlite3", ledger, schedule, poll_seconds=1, stop_requested=stop)
    assert '"task": "gmail_sync"' in capsys.readouterr().out
    repo = ApplicantRepository(tmp_path / "private" / "app.sqlite3")
    row = repo.conn.execute("SELECT code,detail FROM exceptions").fetchone()
    assert row["code"] == "gmail_sync_unavailable"
    assert "RuntimeError" in row["detail"]
    repo.close()

def test_encrypted_backup_restore_and_wrong_key(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_APPLICANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    source = tmp_path / "source.sqlite3"
    repo = ApplicantRepository(source)
    repo.conn.execute("INSERT INTO exceptions(job_id,code,detail,created_at) VALUES(NULL,'sample','private','2026-10-29')")
    repo.conn.commit()
    archive = backup_database(source, tmp_path / "backup.enc")
    assert b"private" not in archive.read_bytes()
    restored = restore_database(archive, tmp_path / "restored.sqlite3")
    check = ApplicantRepository(restored)
    assert check.conn.execute("SELECT detail FROM exceptions").fetchone()[0] == "private"
    assert check.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    check.close()
    monkeypatch.setenv("SCOUT_APPLICANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(ValueError, match="decryption failed"):
        restore_database(archive, tmp_path / "bad.sqlite3")
    repo.close()
