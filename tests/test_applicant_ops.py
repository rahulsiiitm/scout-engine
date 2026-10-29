from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from cryptography.fernet import Fernet
from scout_engine.applications.backup import backup_database, restore_database
from scout_engine.applications.reporting import build_daily_report, render_markdown
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.scheduler import due_tasks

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
