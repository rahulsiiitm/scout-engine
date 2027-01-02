from datetime import datetime, timezone

from scout_engine.applications.gmail_sync import GmailMessage, sync_messages
from scout_engine.applications.repository import ApplicantRepository
from scout_engine.applications.state import ApplicationState
from scout_engine.email_signals import SignalKind, classify_email


def _make_job(repo, suffix="123"):
    item = {"id": f"greenhouse:{suffix}", "company": "Example Inc", "title": "Backend Engineer SDE-1",
            "kind": "full_time", "source": "greenhouse", "canonical_url": f"https://boards.greenhouse.io/example/jobs/{suffix}",
            "application_url": f"https://boards.greenhouse.io/example/jobs/{suffix}", "decision": "surfaced",
            "stage": "qualified", "source_status": "open", "graduation_years": [2027], "experience_min": 0,
            "location": "Bangalore, India", "fit_score": 8.5, "last_verified_utc": datetime.now(timezone.utc).isoformat(),
            "compensation": {"currency": "INR", "min_annual": 1500000, "verified": True}}
    repo.ingest(item, True, (), 8.5)
    repo.transition(item["id"], ApplicationState.FILLING)
    repo.transition(item["id"], ApplicationState.READY)
    repo.begin_attempt(item["id"])
    repo.recover_inflight()
    return item


def _message(message_id="msg-1", subject="Application received: Backend Engineer SDE-1 at Example Inc",
             sender="no-reply@boards.greenhouse.io", snippet="Thank you for applying. Contact me candidate@example.com at +1 212 555 0101.",
             labels=()):
    return GmailMessage(message_id, "thread-1", sender, subject, snippet, datetime.now(timezone.utc), tuple(labels))


def test_email_classifier_covers_requested_categories():
    cases = {
        "Application received": SignalKind.APPLICATION_CONFIRMATION,
        "Undelivered mail": SignalKind.DELIVERY_FAILURE,
        "Online assessment": SignalKind.ASSESSMENT,
        "Interview invitation": SignalKind.INTERVIEW,
        "Following up on your application": SignalKind.RECRUITER_FOLLOW_UP,
        "We will not be moving forward": SignalKind.REJECTION,
        "Pleased to offer": SignalKind.OFFER,
    }
    for text, expected in cases.items():
        assert classify_email(text, "") == expected


def test_known_ats_ack_confirms_pending_attempt_l2_and_redacts_snippet(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    item = _make_job(repo)
    message = _message()
    counts = sync_messages(repo, [message])
    assert counts["confirmed_l2"] == 1
    job = repo.list_jobs()[0]
    assert job["state"] == "CONFIRMED"
    attempt = repo.conn.execute("SELECT confirmation_level FROM attempts").fetchone()
    assert attempt["confirmation_level"] == "L2"
    stored = repo.conn.execute("SELECT message_id,thread_id,sender_domain,classification,snippet FROM messages").fetchone()
    assert stored["message_id"] == message.message_id
    assert stored["thread_id"] == message.thread_id
    assert stored["sender_domain"] == "boards.greenhouse.io"
    assert "candidate@example.com" not in stored["snippet"]
    assert "[email]" in stored["snippet"] and "[phone]" in stored["snippet"]
    repo.close()


def test_same_message_is_idempotent(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    _make_job(repo)
    message = _message()
    first = sync_messages(repo, [message])
    second = sync_messages(repo, [message])
    assert first["stored"] == 1
    assert second["duplicates"] == 1
    assert repo.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
    repo.close()


def test_ambiguous_match_is_exception_with_candidates_never_guessed(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    _make_job(repo, "123")
    _make_job(repo, "456")
    counts = sync_messages(repo, [_message()])
    assert counts["ambiguous"] == 1
    assert counts["confirmed_l2"] == 0
    exception = repo.conn.execute("SELECT code,detail FROM exceptions").fetchone()
    assert exception["code"] == "email_match_ambiguous"
    assert "greenhouse:123" in exception["detail"] and "greenhouse:456" in exception["detail"]
    assert all(job["state"] == "PENDING_VERIFICATION" for job in repo.list_jobs())
    repo.close()


def test_unrelated_sender_is_ignored_without_storing_body_or_snippet(tmp_path):
    repo = ApplicantRepository(tmp_path / "state.sqlite3")
    _make_job(repo)
    message = _message(sender="newsletter@unrelated.example", labels=())
    counts = sync_messages(repo, [message])
    assert counts["ignored"] == 1
    assert repo.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    repo.close()
