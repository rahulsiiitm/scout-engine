from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field

from .eligibility import evaluate_eligibility
from .repository import ApplicantRepository


class StandingAuthorization(BaseModel):
    enabled: bool = False
    allowed_hosts: set[str] = Field(default_factory=set)
    allowed_roles: set[str] = Field(default_factory=set)
    daily_cap: int = Field(default=10, ge=1)
    issued_at: datetime
    expires_at: datetime


class AuthorizationDenied(RuntimeError):
    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__(", ".join(reasons))


@dataclass(frozen=True)
class AuthorizationPermit:
    job_id: int
    host: str
    confirmation: str
    cap: int


def authorization_path() -> Path:
    return Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant")) / "authorization.json"


def authorize_submission(repo: ApplicantRepository, job_id: int, *, auth_path: str | Path | None = None,
                         site_policy_path: str | Path = "config/site_policy.yaml", config_path: str | Path = "config/applicant.yaml",
                         live_flag: bool, typed_confirmation: str | None, interactive: bool,
                         form_validated: bool = False, answer_classes: tuple[str, ...] = (),
                         now: datetime | None = None) -> AuthorizationPermit:
    reasons: list[str] = []
    path = Path(auth_path or authorization_path())
    if not path.is_file():
        raise AuthorizationDenied(["authorization_file_missing"])
    try:
        auth = StandingAuthorization.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise AuthorizationDenied(["authorization_file_invalid"]) from exc
    if not live_flag:
        reasons.append("live_flag_required")
    if not interactive or not sys.stdin.isatty():
        reasons.append("interactive_confirmation_required")
    if not auth.enabled:
        reasons.append("authorization_disabled")
    current = now or datetime.now(timezone.utc)
    if auth.expires_at.tzinfo is None:
        auth.expires_at = auth.expires_at.replace(tzinfo=timezone.utc)
    if auth.expires_at <= current:
        reasons.append("authorization_expired")
    if auth.issued_at.tzinfo is None:
        auth.issued_at = auth.issued_at.replace(tzinfo=timezone.utc)
    max_days = int(defaults_value(config_path, "authorization_default_days", 14))
    if auth.expires_at > auth.issued_at + timedelta(days=max_days):
        reasons.append("authorization_expiry_exceeds_renewal_window")
    job = repo.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise AuthorizationDenied(["job_not_found"])
    if job["state"] != "READY":
        reasons.append("job_not_ready")
    raw_job = json.loads(job["v3_json"])
    eligibility = evaluate_eligibility(raw_job, now=current)
    if not eligibility.accepted:
        reasons.append("job_no_longer_eligible:" + ",".join(eligibility.reason_codes))
    if not form_validated:
        reasons.append("form_not_validated")
    if any(answer_class not in {"AUTO", "APPROVED_TEMPLATE"} for answer_class in answer_classes):
        reasons.append("unresolved_or_unapproved_answer")
    url = str(job["application_url"] or job["canonical_url"])
    host = (urlparse(url).hostname or "").lower()
    if not any(host == item or host.endswith("." + item) for item in auth.allowed_hosts):
        reasons.append("host_not_authorized")
    if job["title"].casefold() not in {r.casefold() for r in auth.allowed_roles}:
        reasons.append("role_not_authorized")
    policy = yaml.safe_load(Path(site_policy_path).read_text(encoding="utf-8")) if Path(site_policy_path).is_file() else {}
    host_policies = policy.get("hosts") or {}
    site = next((value for domain, value in host_policies.items() if host == domain or host.endswith("." + domain)), None)
    if not site or site.get("status") != "auto_allowed":
        reasons.append("site_not_auto_allowed")
    company_cap = int(defaults_value(config_path, "max_active_per_company", 1))
    if repo.active_company_jobs(job["employer_key"], exclude_job_id=job_id) >= company_cap:
        reasons.append("company_application_limit_reached")
    if os.getenv("SCOUT_APPLICANT_KILL_SWITCH", "").strip().lower() in {"1", "true", "yes", "on"}:
        reasons.append("kill_switch_enabled")
    private_dir = Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
    if (private_dir / "KILL_SWITCH").exists():
        reasons.append("kill_switch_enabled")
    if (private_dir / "PAUSED").exists():
        reasons.append("applications_paused")
    defaults = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) if Path(config_path).is_file() else {}
    defaults = defaults or {}
    daily_cap = min(auth.daily_cap, int(defaults.get("max_live_submissions_per_day", 10)))
    day_start = current.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    if auth.daily_cap > int(defaults.get("max_live_submissions_per_day", 10)):
        reasons.append("authorization_daily_cap_exceeds_configured_cap")
    if repo.daily_attempt_count(since=day_start) >= daily_cap:
        reasons.append("daily_submission_cap_reached")
    minute_start = (current - timedelta(minutes=1)).astimezone(timezone.utc).isoformat()
    per_host = int(defaults.get("per_host_per_minute", 2))
    per_ats = int(defaults.get("per_ats_per_minute", 2))
    source = str(json.loads(job["v3_json"]).get("source") or "")
    if source and repo.adapter_is_paused(source):
        reasons.append("adapter_circuit_breaker_open")
    if repo.rate_count(since=minute_start, host=host) >= per_host:
        reasons.append("host_rate_limit_reached")
    if source and repo.rate_count(since=minute_start, source=source) >= per_ats:
        reasons.append("ats_rate_limit_reached")
    confirmation = f"SUBMIT ONCE: {job['employer']} / {job['title']}"
    if typed_confirmation != confirmation:
        reasons.append("typed_confirmation_mismatch")
    if reasons:
        raise AuthorizationDenied(reasons)
    return AuthorizationPermit(job_id=job_id, host=host, confirmation=confirmation, cap=daily_cap)


def defaults_value(config_path: str | Path, key: str, default):
    path = Path(config_path)
    if not path.is_file():
        return default
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get(key, default)

