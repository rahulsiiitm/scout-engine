from __future__ import annotations

import json
import hashlib
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .authorization import AuthorizationPermit, authorize_submission
from .repository import ApplicantRepository
from .state import ApplicationState


@dataclass(frozen=True)
class ConfirmationEvidence:
    before_url: str
    after_url: str
    visible_text: str = ""
    matched_acknowledgement_email: bool = False
    acknowledgement_message_id: str | None = None


def confirmation_level(observation: ConfirmationEvidence) -> str | None:
    text = " ".join(observation.visible_text.lower().split())
    confirmation_text = any(phrase in text for phrase in (
        "application received", "thank you for applying", "application submitted", "successfully applied",
    ))
    if confirmation_text and observation.after_url != observation.before_url:
        return "L1"
    if observation.matched_acknowledgement_email:
        return "L2"
    return None


def _safe_url(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


@contextmanager
def _lease_heartbeat(repo: ApplicantRepository, job_id: int, owner: str):
    stop = threading.Event()
    lost = threading.Event()

    def beat():
        while not stop.wait(30):
            if not repo.heartbeat_lease(job_id, owner, ttl_seconds=120):
                lost.set()
                return

    thread = threading.Thread(target=beat, name="applicant-lease-heartbeat", daemon=True)
    thread.start()
    try:
        yield lost
    finally:
        stop.set()
        thread.join(timeout=1)


def submit_once(repo: ApplicantRepository, opportunity_id: str, *, action: Callable[[], None],
                observe: Callable[[], ConfirmationEvidence], authorization: AuthorizationPermit) -> dict:
    """Execute exactly one previously authorized action; ambiguous results are never retried."""
    row = repo.conn.execute("SELECT id FROM jobs WHERE opportunity_id=?", (opportunity_id,)).fetchone()
    if not row or row["id"] != authorization.job_id:
        raise PermissionError("authorization permit does not match this opportunity")
    lease_owner = f"attempt:{uuid4()}"
    if not repo.acquire_lease(authorization.job_id, lease_owner):
        raise RuntimeError("job is already leased by another worker")
    attempt_id = repo.begin_attempt(opportunity_id)
    try:
        with _lease_heartbeat(repo, authorization.job_id, lease_owner) as lease_lost:
            action()
            observation = observe()
            if lease_lost.is_set():
                raise RuntimeError("job lease lost during submission attempt")
            level = confirmation_level(observation)
    except Exception as exc:
        raw_job = repo.conn.execute("SELECT v3_json FROM jobs WHERE id=?", (authorization.job_id,)).fetchone()
        source = json.loads(raw_job["v3_json"]).get("source", "unknown")
        repo.record_adapter_result(source, unexpected_failure=True)
        repo.finish_attempt(attempt_id, ApplicationState.PENDING_VERIFICATION,
                            detail={"reason": "action_or_observation_interrupted", "error_type": type(exc).__name__})
        repo.release_lease(authorization.job_id, lease_owner)
        return {"attempt_id": attempt_id, "state": "PENDING_VERIFICATION", "confirmation_level": None}
    if level:
        source_row = repo.conn.execute("SELECT v3_json FROM jobs WHERE id=?", (authorization.job_id,)).fetchone()
        source = json.loads(source_row["v3_json"]).get("source", "unknown")
        repo.record_adapter_result(source, unexpected_failure=False)
        repo.finish_attempt(attempt_id, ApplicationState.CONFIRMED, confirmation_level=level,
                            detail={"confirmation_level": level})
        if level == "L1":
            digest = hashlib.sha256(" ".join(observation.visible_text.split()).encode()).hexdigest()
            proof = f"{_safe_url(observation.before_url)} -> {_safe_url(observation.after_url)}; text_sha256={digest}"
        else:
            proof = observation.acknowledgement_message_id or "matched_acknowledgement_email"
        repo.add_evidence(attempt_id, level, proof)
        repo.release_lease(authorization.job_id, lease_owner)
        return {"attempt_id": attempt_id, "state": "CONFIRMED", "confirmation_level": level}
    repo.finish_attempt(attempt_id, ApplicationState.PENDING_VERIFICATION,
                        detail={"reason": "no_confirmation_observed"})
    source_row = repo.conn.execute("SELECT v3_json FROM jobs WHERE id=?", (authorization.job_id,)).fetchone()
    source = json.loads(source_row["v3_json"]).get("source", "unknown")
    repo.record_adapter_result(source, unexpected_failure=True)
    repo.release_lease(authorization.job_id, lease_owner)
    return {"attempt_id": attempt_id, "state": "PENDING_VERIFICATION", "confirmation_level": None}


def prepare_authorized_submission(repo: ApplicantRepository, job_id: int, **guardrails) -> dict:
    """Authorization gate kept separate from the one-shot executor for auditable call sites."""
    return authorize_submission(repo, job_id, **guardrails)


def authorized_submit(repo: ApplicantRepository, opportunity_id: str, *, action: Callable[[], None],
                      observe: Callable[[], ConfirmationEvidence], auth_path=None, site_policy_path="config/site_policy.yaml",
                      config_path="config/applicant.yaml", typed_confirmation: str | None,
                      interactive: bool, form_validated: bool, answer_classes: tuple[str, ...], live_flag: bool):
    job = repo.conn.execute("SELECT id FROM jobs WHERE opportunity_id=?", (opportunity_id,)).fetchone()
    if not job:
        raise KeyError(opportunity_id)
    permit = authorize_submission(repo, job["id"], auth_path=auth_path, site_policy_path=site_policy_path,
                                  config_path=config_path, live_flag=live_flag,
                                  typed_confirmation=typed_confirmation, interactive=interactive,
                                  form_validated=form_validated, answer_classes=answer_classes)
    return submit_once(repo, opportunity_id, action=action, observe=observe, authorization=permit)
