import pytest
import json
from datetime import datetime, timezone

from scout_engine.applications.eligibility import evaluate_eligibility
from scout_engine.applications.intake import ingest_v3
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.state import ApplicationState, validate_transition
from datetime import datetime, timezone


def _job(**overrides):
    value = {"id": "greenhouse:123", "company": "Example Inc", "title": "SDE-1", "kind": "full_time",
             "source": "greenhouse", "canonical_url": "https://boards.greenhouse.io/example/jobs/123",
             "application_url": "https://boards.greenhouse.io/example/jobs/123", "decision": "surfaced",
             "stage": "qualified", "source_status": "open", "graduation_years": [2027],
             "experience_min": 0, "location": "Bangalore, India", "fit_score": 8.5,
             "last_verified_utc": "2026-10-29T00:00:00Z",
             "compensation": {"currency": "INR", "min_annual": 1500000, "verified": True}}
    value.update(overrides)
    return value


def test_state_transition_table_rejects_unsafe_transition():
    validate_transition(ApplicationState.QUEUED, ApplicationState.FILLING)
    with pytest.raises(ValueError, match="invalid application transition"):
        validate_transition(ApplicationState.QUEUED, ApplicationState.CONFIRMED)


def test_eligibility_is_ordered_and_explains_rejection():
    result = evaluate_eligibility(_job(source_status="unknown", experience_min=5,
                                       application_url="https://evil.example/app",
                                       last_verified_utc="2026-10-27T00:00:00Z"),
                                  max_age_hours=24, now=datetime(2026, 10, 29, 1, tzinfo=timezone.utc))
    assert result.accepted is False
    assert result.reason_codes == ("not_confirmed_open", "verification_stale", "application_host_unrecognized", "experience_exceeds_new_grad_limit")


def test_eligibility_preserves_strict_v3_pay_floor():
    job = _job(compensation={"currency": "INR", "min_annual": 1_000_000, "verified": True})
    now = datetime(2026, 10, 29, 1, tzinfo=timezone.utc)
    assert evaluate_eligibility(job, now=now).reason_codes == ("full_time_compensation_not_verified_above_floor",)


def test_repository_is_idempotent_and_dedupes_same_requisition_different_url(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    first = _job()
    assert repo.ingest(first, True, (), 8.5) == "queued"
    assert repo.ingest(first, True, (), 8.5) == "duplicate"
    second = _job(canonical_url="https://jobs.greenhouse.io/example/123", application_url="https://jobs.greenhouse.io/example/123")
    assert repo.ingest(second, True, (), 8.5) == "duplicate"
    assert len(repo.list_jobs()) == 1
    repo.close()


def test_repository_transition_writes_event_and_state(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    item = _job()
    repo.ingest(item, True, (), 8.5)
    repo.transition(item["id"], ApplicationState.FILLING)
    row = repo.list_jobs()[0]
    assert row["state"] == "FILLING"
    assert repo.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
    repo.close()


def test_v3_ingest_is_idempotent_and_writes_only_private_ledger(tmp_path):
    source = tmp_path / "opportunities.json"
    data = _job(last_verified_utc=datetime.now(timezone.utc).isoformat())
    source.write_text(json.dumps({"version": 3, "opportunities": [data]}), encoding="utf-8")
    db = tmp_path / "private" / "applicant.sqlite3"
    assert ingest_v3(source, db_path=db) == {"queued": 1, "skipped": 0, "duplicate": 0, "invalid": 0, "requeued": 0, "dropped": 0}
    assert ingest_v3(source, db_path=db) == {"queued": 0, "skipped": 0, "duplicate": 1, "invalid": 0, "requeued": 0, "dropped": 0}
    assert db.exists()

