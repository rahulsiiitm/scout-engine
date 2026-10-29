import json
from datetime import datetime, timezone

from scout_engine.applications.doctor import inspect_v3_ledger


def _record(verified="2026-10-29T00:00:00Z", status="open"):
    return {"id": "greenhouse:1", "company": "Example", "title": "SDE", "kind": "full_time",
            "source": "greenhouse", "canonical_url": "https://example.com/jobs/1",
            "last_verified_utc": verified, "source_status": status}


def test_doctor_accepts_fresh_confirmed_open_v3_record(tmp_path):
    path = tmp_path / "opportunities.json"
    path.write_text(json.dumps({"version": 3, "opportunities": [_record()]}), encoding="utf-8")
    report = inspect_v3_ledger(path, max_age_hours=48, now=datetime(2026, 10, 29, 1, tzinfo=timezone.utc))
    assert report["ok"] is True
    assert report["eligible"] == 1


def test_doctor_rejects_stale_unknown_and_malformed_records(tmp_path):
    path = tmp_path / "opportunities.json"
    path.write_text(json.dumps({"version": 2, "opportunities": [_record("2026-10-27T00:00:00Z", "unknown"), {}]}), encoding="utf-8")
    report = inspect_v3_ledger(path, max_age_hours=24, now=datetime(2026, 10, 29, 1, tzinfo=timezone.utc))
    codes = {issue["code"] for issue in report["issues"]}
    assert report["ok"] is False
    assert {"unsupported_schema_version", "stale_last_verified", "not_confirmed_open", "missing_id"} <= codes


def test_doctor_reports_unreadable_ledger(tmp_path):
    report = inspect_v3_ledger(tmp_path / "missing.json")
    assert report["ok"] is False
    assert report["issues"][0]["code"] == "ledger_unreadable"

