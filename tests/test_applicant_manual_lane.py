import json
from datetime import datetime, timezone

from scout_engine.applications.apply_now import build_digest
from scout_engine.applications.eligibility import evaluate_eligibility
from scout_engine.applications.intake import ingest_v3
from scout_engine.applications.repository import ApplicantRepository

NOW = datetime(2026, 10, 29, 1, tzinfo=timezone.utc)


def _job(**overrides):
    value = {"id": "workday:9", "company": "Acme", "title": "SDE-1", "kind": "full_time", "source": "career_page",
             "canonical_url": "https://acme.wd3.myworkdayjobs.com/jobs/9",
             "application_url": "https://acme.wd3.myworkdayjobs.com/jobs/9/apply",
             "decision": "suppressed", "stage": "discovered",
             "suppression_reason": "full-time compensation is missing or unverified",
             "source_status": "open", "experience_min": 0, "location": "Bangalore, India", "fit_score": 7.5,
             "last_verified_utc": "2026-10-29T00:00:00Z", "compensation": None}
    value.update(overrides)
    return value


def test_auto_lane_rejects_unknown_pay_and_other_hosts():
    result = evaluate_eligibility(_job(), now=NOW)
    assert "v3_not_qualified" in result.reason_codes
    assert "application_host_unrecognized" in result.reason_codes


def test_manual_lane_accepts_unknown_pay_with_flag():
    result = evaluate_eligibility(_job(), now=NOW, lane="manual")
    assert result.accepted and result.flags == ("pay_unknown",)


def test_manual_lane_flags_unverified_pay_and_rejects_low_pay():
    unverified = _job(compensation={"currency": "INR", "min_annual": 1_400_000, "verified": False})
    assert evaluate_eligibility(unverified, now=NOW, lane="manual").flags == ("pay_unverified",)
    low = _job(compensation={"currency": "INR", "min_annual": 800_000, "verified": False})
    assert evaluate_eligibility(low, now=NOW, lane="manual").reason_codes == ("compensation_below_floor",)


def test_manual_lane_keeps_other_suppressions_and_safety_gates():
    for overrides in ({"suppression_reason": "fit score 4.5 below 6.0"}, {"source_status": "closed"},
                      {"experience_min": 5}, {"location": "Sunnyvale"}, {"application_url": "http://acme.test/apply"}):
        assert not evaluate_eligibility(_job(**overrides), now=NOW, lane="manual").accepted, overrides


def _write(path, *jobs):
    path.write_text(json.dumps({"version": 3, "opportunities": list(jobs)}), encoding="utf-8")


def test_intake_queues_manual_lane_and_digest_shows_flag(tmp_path):
    ledger, db = tmp_path / "o.json", tmp_path / "a.sqlite3"
    _write(ledger, _job(last_verified_utc=datetime.now(timezone.utc).isoformat()))
    assert ingest_v3(ledger, db_path=db)["queued"] == 1
    repo = ApplicantRepository(db)
    row = repo.conn.execute("SELECT lane,flags_json FROM jobs").fetchone()
    assert (row["lane"], json.loads(row["flags_json"])) == ("manual", ["pay_unknown"])
    assert build_digest(repo)["items"][0]["flags"] == ["pay_unknown"]
    repo.close()


def test_recheck_requeues_skipped_and_drops_closed(tmp_path):
    ledger, db = tmp_path / "o.json", tmp_path / "a.sqlite3"
    fresh = datetime.now(timezone.utc).isoformat()
    _write(ledger, _job(location="Sunnyvale", last_verified_utc=fresh))
    assert ingest_v3(ledger, db_path=db)["skipped"] == 1
    _write(ledger, _job(last_verified_utc=fresh))
    assert ingest_v3(ledger, db_path=db)["requeued"] == 1
    _write(ledger, _job(source_status="closed", last_verified_utc=fresh))
    assert ingest_v3(ledger, db_path=db)["dropped"] == 1
    repo = ApplicantRepository(db)
    assert repo.conn.execute("SELECT state FROM jobs").fetchone()[0] == "CANCELLED"
    assert repo.conn.execute("SELECT COUNT(*) FROM events WHERE detail_json LIKE '%intake_recheck%'").fetchone()[0] == 2
    repo.close()


def test_recheck_never_touches_in_progress_jobs(tmp_path):
    repo = ApplicantRepository(tmp_path / "a.sqlite3")
    job = _job()
    repo.ingest(job, True, (), 7.0, lane="manual")
    repo.conn.execute("UPDATE jobs SET state='PENDING_VERIFICATION'")
    assert repo.ingest(_job(source_status="closed"), False, ("not_confirmed_open",), 7.0) == "duplicate"
    assert repo.conn.execute("SELECT state FROM jobs").fetchone()[0] == "PENDING_VERIFICATION"
    repo.close()


def test_digest_caps_jobs_per_employer_but_not_urgent(tmp_path):
    from datetime import timedelta
    repo = ApplicantRepository(tmp_path / "a.sqlite3")
    for n in range(4):
        repo.ingest(_job(id=f"x:{n}", canonical_url=f"https://a.test/{n}"), True, (), 9.0 - n)
    repo.ingest(_job(id="x:9", company="Other", canonical_url="https://b.test/9"), True, (), 1.0)
    digest = build_digest(repo)
    assert [i["opportunity_id"] for i in digest["items"]] == ["x:0", "x:1", "x:9"]
    assert digest["pending_total"] == 5
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    repo.ingest(_job(id="x:5", canonical_url="https://a.test/5", deadline_utc=soon), True, (), 0.5)
    assert [i["opportunity_id"] for i in build_digest(repo)["items"]][:1] == ["x:5"]
    assert len([i for i in build_digest(repo)["items"] if i["employer"] == "Acme"]) == 2
    repo.close()


def test_remote_flag_does_not_bypass_location():
    assert "location_out_of_scope" in evaluate_eligibility(_job(remote=True, location="San Francisco"), now=NOW, lane="manual").reason_codes
    assert "location_out_of_scope" in evaluate_eligibility(_job(remote=True, location="US - Remote"), now=NOW, lane="manual").reason_codes
    assert evaluate_eligibility(_job(remote=True, location="India - Remote"), now=NOW, lane="manual").accepted
    assert evaluate_eligibility(_job(remote=True, location="Remote"), now=NOW, lane="manual").accepted


def test_senior_and_non_engineering_titles_rejected():
    for title, code in (("Senior Software Engineer", "title_too_senior"), ("Staff ML Engineer", "title_too_senior"),
                        ("Tech Lead, Infra", "title_too_senior"), ("Account Executive", "title_non_engineering"),
                        ("Business Development Representative", "title_non_engineering")):
        assert code in evaluate_eligibility(_job(title=title), now=NOW, lane="manual").reason_codes, title
    for title in ("Software Engineer", "SDE-1", "Applied AI Engineer", "Research Engineer, Inference"):
        assert evaluate_eligibility(_job(title=title), now=NOW, lane="manual").accepted, title
