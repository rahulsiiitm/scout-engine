from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse


@dataclass(frozen=True)
class EligibilityResult:
    accepted: bool
    reason_codes: tuple[str, ...]
    score: float = 0.0


def evaluate_eligibility(job: dict, *, graduation_year: int = 2027,
                         locations: tuple[str, ...] = ("India", "Bangalore", "Hyderabad", "Remote"),
                         max_age_hours: float = 48, now=None) -> EligibilityResult:
    """Ordered, side-effect-free application gate; does not replace V3 scoring."""
    reasons: list[str] = []
    if job.get("decision") != "surfaced" or job.get("stage") not in {"qualified", "reviewing"}:
        reasons.append("v3_not_qualified")
    if job.get("source_status") != "open":
        reasons.append("not_confirmed_open")
    verified_value = job.get("last_verified_utc")
    if not verified_value:
        reasons.append("verification_missing")
    else:
        try:
            verified_at = datetime.fromisoformat(str(verified_value).replace("Z", "+00:00"))
            if verified_at.tzinfo is None:
                verified_at = verified_at.replace(tzinfo=timezone.utc)
            instant = now or datetime.now(timezone.utc)
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            age = (instant - verified_at).total_seconds()
            if age > max_age_hours * 3600:
                reasons.append("verification_stale")
            elif age < -300:
                reasons.append("verification_future")
        except ValueError:
            reasons.append("verification_invalid")
    if not job.get("company") or not job.get("title") or not job.get("canonical_url"):
        reasons.append("required_job_fields_missing")
    url = str(job.get("application_url") or job.get("canonical_url") or "")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        reasons.append("application_url_invalid")
    elif not any(host == suffix or host.endswith("." + suffix) for suffix in ("greenhouse.io", "lever.co", "ashbyhq.com")):
        reasons.append("application_host_unrecognized")
    if job.get("kind") not in {"full_time", "internship"}:
        reasons.append("employment_type_unsupported")
    years = job.get("graduation_years") or []
    if years and graduation_year not in years:
        reasons.append("graduation_year_mismatch")
    exp = job.get("experience_min")
    if exp is not None and exp > 2:
        reasons.append("experience_exceeds_new_grad_limit")
    location = str(job.get("location") or "").lower()
    if not job.get("remote") and location and not any(x.lower() in location for x in locations):
        reasons.append("location_out_of_scope")
    if job.get("kind") == "full_time":
        comp = job.get("compensation") or {}
        min_lpa = comp.get("converted_min_annual_inr")
        if min_lpa is not None:
            min_lpa = float(min_lpa) / 100_000
        elif comp.get("currency", "").upper() == "INR" and comp.get("min_annual") is not None:
            min_lpa = float(comp["min_annual"]) * (12 if comp.get("period") == "month" else 1) / 100_000
        else:
            min_lpa = None
        if not comp.get("verified") or min_lpa is None or min_lpa <= 10:
            reasons.append("full_time_compensation_not_verified_above_floor")
    deadline = job.get("deadline_utc")
    if deadline:
        try:
            expiry = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            current = now or datetime.now(timezone.utc)
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry < current:
                reasons.append("posting_expired")
        except ValueError:
            reasons.append("deadline_invalid")
    return EligibilityResult(not reasons, tuple(reasons), float(job.get("fit_score") or 0.0))

