import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scout_engine.applications.authorization import AuthorizationDenied, AuthorizationPermit, authorize_submission
from scout_engine.applications.reconcile import export_confirmed
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.state import ApplicationState
from scout_engine.applications.submission import ConfirmationEvidence, confirmation_level, submit_once
from scout_engine.applications.browser import open_form
from scout_engine.state import OpportunityStore


def _job():
    return {"id": "greenhouse:123", "company": "Example Inc", "title": "SDE-1", "kind": "full_time",
            "source": "greenhouse", "canonical_url": "https://boards.greenhouse.io/example/jobs/123",
            "application_url": "https://boards.greenhouse.io/example/jobs/123", "decision": "surfaced",
            "stage": "qualified", "source_status": "open", "graduation_years": [2027],
            "experience_min": 0, "location": "Bangalore, India", "fit_score": 8.5,
            "last_verified_utc": datetime.now(timezone.utc).isoformat(),
            "compensation": {"currency": "INR", "min_annual": 1500000, "verified": True}}


def _ready_repo(path):
    repo = ApplicantRepository(path)
    item = _job()
    repo.ingest(item, True, (), 8.5)
    repo.transition(item["id"], ApplicationState.FILLING)
    repo.transition(item["id"], ApplicationState.READY)
    job_id = repo.conn.execute("SELECT id FROM jobs").fetchone()[0]
    return repo, item, job_id


def test_confirmation_requires_l1_text_and_url_change_or_matched_email():
    assert confirmation_level(ConfirmationEvidence("/apply", "/done", "Application received")) == "L1"
    assert confirmation_level(ConfirmationEvidence("/apply", "/apply", "Application received")) is None
    assert confirmation_level(ConfirmationEvidence("/apply", "/apply", matched_acknowledgement_email=True)) == "L2"
    assert confirmation_level(ConfirmationEvidence("/apply", "/apply", "Thank you for applying")) is None


def test_successful_fixture_action_is_recorded_only_with_confirmation(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    calls = []
    permit = AuthorizationPermit(job_id, "boards.greenhouse.io", "SUBMIT ONCE", 10)
    result = submit_once(repo, item["id"], authorization=permit, action=lambda: calls.append("one"),
                         observe=lambda: ConfirmationEvidence("/apply", "/thanks", "Application received"))
    assert calls == ["one"]
    assert result["state"] == "CONFIRMED"
    assert result["confirmation_level"] == "L1"
    assert repo.list_jobs()[0]["state"] == "CONFIRMED"
    assert repo.conn.execute("SELECT confirmation_level FROM attempts").fetchone()[0] == "L1"
    repo.close()


def test_ambiguous_outcome_is_pending_and_never_retried(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    calls = []
    permit = AuthorizationPermit(job_id, "boards.greenhouse.io", "SUBMIT ONCE", 10)
    result = submit_once(repo, item["id"], authorization=permit, action=lambda: calls.append("one"),
                         observe=lambda: ConfirmationEvidence("/apply", "/apply", ""))
    assert result["state"] == "PENDING_VERIFICATION"
    assert calls == ["one"]
    with pytest.raises(ValueError, match="invalid application transition"):
        repo.begin_attempt(item["id"])
    repo.close()


def test_exception_after_action_is_pending_not_failed_or_retried(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    permit = AuthorizationPermit(job_id, "boards.greenhouse.io", "SUBMIT ONCE", 10)
    def crash_after_possible_click():
        raise RuntimeError("simulated process interruption")
    result = submit_once(repo, item["id"], authorization=permit, action=crash_after_possible_click,
                         observe=lambda: pytest.fail("observation should not run after interruption"))
    assert result["state"] == "PENDING_VERIFICATION"
    assert repo.conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    repo.close()


def test_crash_recovery_moves_submitting_to_pending_verification(tmp_path):
    path = tmp_path / "state.sqlite3"
    repo, item, _ = _ready_repo(path)
    attempt_id = repo.begin_attempt(item["id"])
    repo.close()
    recovered = ApplicantRepository(path)
    assert recovered.recover_inflight() == 1
    assert recovered.recover_inflight() == 0
    assert recovered.list_jobs()[0]["state"] == "PENDING_VERIFICATION"
    attempt = recovered.conn.execute("SELECT state,confirmation_level FROM attempts WHERE attempt_id=?", (attempt_id,)).fetchone()
    assert (attempt["state"], attempt["confirmation_level"]) == ("PENDING_VERIFICATION", None)
    recovered.close()


def test_database_prevents_two_confirmed_attempts_for_one_job(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    first = repo.begin_attempt(item["id"])
    repo.finish_attempt(first, ApplicationState.CONFIRMED, confirmation_level="L2")
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("INSERT INTO attempts(attempt_id,job_id,state,created_at) VALUES('second',?,'CONFIRMED',?)",
                          (job_id, datetime.now(timezone.utc).isoformat()))
    repo.close()


def test_adapter_circuit_breaker_opens_after_three_failures(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    assert repo.record_adapter_result("greenhouse", unexpected_failure=True) is False
    assert repo.record_adapter_result("greenhouse", unexpected_failure=True) is False
    assert repo.record_adapter_result("greenhouse", unexpected_failure=True) is True
    assert repo.adapter_is_paused("greenhouse") is True
    repo.close()


def test_only_one_worker_acquires_a_job_lease(tmp_path):
    path = tmp_path / "state.sqlite3"
    owner, item, job_id = _ready_repo(path)
    owner.close()
    def acquire(name):
        repo = ApplicantRepository(path)
        result = repo.acquire_lease(job_id, name)
        repo.close()
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(acquire, ["worker-a", "worker-b"]))
    assert sorted(results) == [False, True]


def test_worker_lease_heartbeat_extends_and_release_is_owner_scoped(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    assert repo.acquire_lease(job_id, "worker-a", ttl_seconds=1) is True
    assert repo.heartbeat_lease(job_id, "worker-a", ttl_seconds=120) is True
    assert repo.heartbeat_lease(job_id, "worker-b", ttl_seconds=120) is False
    repo.release_lease(job_id, "worker-b")
    assert repo.acquire_lease(job_id, "worker-c") is False
    repo.release_lease(job_id, "worker-a")
    assert repo.acquire_lease(job_id, "worker-c") is True
    repo.close()


def test_authorization_fails_closed_for_blocked_host_and_missing_confirmation(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    auth_path = tmp_path / "authorization.json"
    auth_path.write_text(json.dumps({"enabled": True, "allowed_hosts": ["greenhouse.io"], "allowed_roles": ["SDE-1"],
                                    "daily_cap": 10, "issued_at": datetime.now(timezone.utc).isoformat(),
                                    "expires_at": (datetime.now(timezone.utc)+timedelta(days=14)).isoformat()}), encoding="utf-8")
    with pytest.raises(AuthorizationDenied) as caught:
        authorize_submission(repo, job_id, auth_path=auth_path, site_policy_path="config/site_policy.yaml",
                             live_flag=True, typed_confirmation="wrong", interactive=True, form_validated=True,
                             answer_classes=("AUTO",))
    assert "site_not_auto_allowed" in caught.value.reasons
    assert "typed_confirmation_mismatch" in caught.value.reasons
    assert "interactive_confirmation_required" in caught.value.reasons
    assert "job_not_ready" not in caught.value.reasons
    repo.close()


def test_reconciliation_exports_only_confirmed_minimal_fields(tmp_path):
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    permit = AuthorizationPermit(job_id, "boards.greenhouse.io", "SUBMIT ONCE", 10)
    submit_once(repo, item["id"], authorization=permit, action=lambda: None,
                observe=lambda: ConfirmationEvidence("https://example.com/app?secret-token=abc", "https://example.com/thanks?secret-token=abc", "Application received"))
    result = export_confirmed(repo, tmp_path / "reconcile")
    payload = json.loads((tmp_path / "reconcile" / "applications-reconciliation.json").read_text(encoding="utf-8"))
    assert result["confirmed"] == 1
    assert set(payload["applications"][0]) == {"opportunity_id", "status", "timestamp", "confirmation_level"}
    assert payload["applications"][0]["opportunity_id"] == item["id"]
    evidence = repo.conn.execute("SELECT kind,path FROM evidence").fetchone()
    assert evidence["kind"] == "L1"
    assert "secret-token" not in evidence["path"]
    repo.close()


def test_successful_submission_confirmation_against_local_fixture_only(tmp_path):
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (b"<h1>Application received</h1>" if self.path == "/thanks" else
                    b"<form method='post' action='/submit'><button id='submit'>Submit</button></form>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            received.append(self.path)
            self.send_response(303)
            self.send_header("Location", "/thanks")
            self.end_headers()
        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    repo, item, job_id = _ready_repo(tmp_path / "state.sqlite3")
    url = f"http://127.0.0.1:{server.server_port}/apply"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            open_form(page, url, allowed_hosts=set(), fixture_mode=True)
            permit = AuthorizationPermit(job_id, "127.0.0.1", "fixture-only", 10)
            result = submit_once(repo, item["id"], authorization=permit,
                                 action=lambda: page.locator("#submit").click(),
                                 observe=lambda: ConfirmationEvidence(url, page.url,
                                     page.locator("h1").inner_text() if page.locator("h1").count() else ""))
            assert result["state"] == "CONFIRMED"
            assert result["confirmation_level"] == "L1"
            assert received == ["/submit"]
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)
        repo.close()


def test_v3_merge_is_idempotent_and_requires_l1_or_l2(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    job = {"id": "greenhouse:123", "company": "Example Inc", "title": "SDE-1", "kind": "full_time",
           "source": "greenhouse", "canonical_url": "https://boards.greenhouse.io/example/jobs/123",
           "decision": "surfaced", "stage": "qualified", "metadata": {}}
    (data_dir / "opportunities.json").write_text(json.dumps({"version": 3, "opportunities": [job]}), encoding="utf-8")
    (data_dir / "applications-reconciliation.json").write_text(json.dumps({"version": 1, "applications": [
        {"opportunity_id": "greenhouse:123", "status": "applied", "timestamp": "2026-10-29T00:00:00Z", "confirmation_level": "L1"},
        {"opportunity_id": "other:1", "status": "applied", "timestamp": "2026-10-29T00:00:00Z", "confirmation_level": "L2"},
        {"opportunity_id": "greenhouse:123", "status": "applied", "timestamp": "2026-10-29T00:00:00Z", "confirmation_level": None},
    ]}), encoding="utf-8")
    store = OpportunityStore(data_dir / "opportunities.json")
    first = store.load()[0].to_dict()
    second = store.load()[0].to_dict()
    assert first["stage"] == "applied"
    assert second["stage"] == "applied"
    assert first["metadata"]["application_confirmation_level"] == "L1"
    assert first["metadata"] == second["metadata"]
