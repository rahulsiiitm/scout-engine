from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from scout_engine.applications.apply_now import build_digest, mark, render_markdown, write_digest
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.scheduler import due_tasks

NOW = datetime(2026, 10, 29, 3, tzinfo=timezone.utc)


def _job(n, *, deadline=None, fit=7):
    return {"id": f"greenhouse:{n}", "company": f"Co{n}", "title": f"SWE {n}", "canonical_url": f"https://x.test/{n}",
            "application_url": f"https://x.test/{n}/apply", "deadline_utc": deadline, "fit_score": fit,
            "conversion_signal": "unknown", "kind": "new_grad"}


@pytest.fixture
def repo(tmp_path):
    repo = ApplicantRepository(tmp_path / "app.sqlite3")
    yield repo
    repo.close()


def test_urgent_deadlines_rank_first_then_score(repo):
    repo.ingest(_job(1), True, (), 9.0)
    repo.ingest(_job(2, deadline=(NOW + timedelta(days=2)).isoformat()), True, (), 5.0)
    repo.ingest(_job(3, deadline=(NOW + timedelta(days=20)).isoformat()), True, (), 7.0)
    digest = build_digest(repo, now=NOW)
    assert [i["opportunity_id"] for i in digest["items"]] == ["greenhouse:2", "greenhouse:1", "greenhouse:3"]
    assert digest["urgent_total"] == 1 and digest["items"][0]["days_left"] == 2


def test_expired_skipped_and_rejected_jobs_are_excluded(repo):
    repo.ingest(_job(1, deadline=(NOW - timedelta(days=1)).isoformat()), True, (), 9.0)
    repo.ingest(_job(2), False, ("ineligible",), 9.0)
    repo.ingest(_job(3), True, (), 5.0)
    digest = build_digest(repo, now=NOW)
    assert [i["opportunity_id"] for i in digest["items"]] == ["greenhouse:3"]
    assert digest["expired_unapplied"] == 1


def test_mark_applied_and_skipped_stop_reminders(repo):
    repo.ingest(_job(1), True, (), 9.0)
    repo.ingest(_job(2), True, (), 8.0)
    mark(repo, "greenhouse:1", "applied")
    mark(repo, "greenhouse:2", "skipped", note="not interested")
    assert build_digest(repo, now=NOW)["items"] == []
    assert repo.conn.execute("SELECT state FROM jobs WHERE opportunity_id='greenhouse:2'").fetchone()[0] == "CANCELLED"
    assert repo.conn.execute("SELECT state FROM jobs WHERE opportunity_id='greenhouse:1'").fetchone()[0] == "QUEUED"


def test_snooze_hides_until_date(repo):
    repo.ingest(_job(1), True, (), 9.0)
    mark(repo, "greenhouse:1", "snoozed", until=datetime.now(timezone.utc) + timedelta(days=2))
    assert build_digest(repo)["snoozed"] == 1
    assert build_digest(repo, now=datetime.now(timezone.utc) + timedelta(days=3))["pending_total"] == 1


def test_mark_rejects_unknown_job_and_action(repo):
    repo.ingest(_job(1), True, (), 9.0)
    with pytest.raises(KeyError):
        mark(repo, "greenhouse:404", "applied")
    with pytest.raises(ValueError):
        mark(repo, "greenhouse:1", "maybe")
    with pytest.raises(ValueError):
        mark(repo, "greenhouse:1", "snoozed")


def test_limit_markdown_and_files(repo, tmp_path):
    for n in range(5):
        repo.ingest(_job(n), True, (), float(n))
    result = write_digest(repo, tmp_path, now=NOW, limit=2)
    text = (tmp_path / "reports" / "apply-now-2026-10-29.md").read_text(encoding="utf-8")
    assert result["pending_total"] == 5
    assert "Co4 — SWE 4" in text and "Co0" not in text
    assert "scout-applicant mark greenhouse:4 applied" in text
    assert "Nothing waiting" in render_markdown(build_digest(ApplicantRepository(tmp_path / "empty.sqlite3")))


def test_schedule_runs_apply_now_after_ingest_once():
    schedule = {"v3_discovery_time": "07:37", "application_delay_minutes": 30, "report_time": "20:00",
                "apply_now_time": "08:30"}
    ist = ZoneInfo("Asia/Kolkata")
    assert due_tasks(datetime(2026, 10, 29, 8, 10, tzinfo=ist), schedule, set()) == ["ingest"]
    assert due_tasks(datetime(2026, 10, 29, 8, 30, tzinfo=ist), schedule, set()) == ["ingest", "apply_now"]
    assert due_tasks(datetime(2026, 10, 29, 9, tzinfo=ist), schedule, {"ingest:2026-10-29", "apply_now:2026-10-29"}) == []
