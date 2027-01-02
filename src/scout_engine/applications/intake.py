from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .eligibility import evaluate_eligibility
from .repository import ApplicantRepository


def ingest_v3(path: str | Path = "data/opportunities.json", *, db_path: str | Path | None = None,
              max_age_hours: float = 48) -> dict[str, int]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 3 or not isinstance(raw.get("opportunities"), list):
        raise ValueError("V3 ledger must be schema version 3 with an opportunities array")
    root = Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
    repo = ApplicantRepository(db_path or root / "applicant.sqlite3")
    counts = {"queued": 0, "skipped": 0, "duplicate": 0, "invalid": 0, "requeued": 0, "dropped": 0}
    now = datetime.now(timezone.utc)
    for item in raw["opportunities"]:
        result, lane = evaluate_eligibility(item, max_age_hours=max_age_hours, now=now), "auto"
        if not result.accepted:
            result, lane = evaluate_eligibility(item, max_age_hours=max_age_hours, now=now, lane="manual"), "manual"
        outcome = repo.ingest(item, result.accepted, result.reason_codes, queue_score(item, result.score, now),
                              lane=lane, flags=result.flags)
        counts[outcome] += 1
    repo.close()
    return counts


def queue_score(job: dict, fit: float, now: datetime) -> float:
    """Stable weighted ordering; never changes the V3 eligibility or fit score."""
    compensation = job.get("compensation") or {}
    annual_inr = compensation.get("converted_min_annual_inr")
    if annual_inr is None and compensation.get("currency", "").upper() == "INR":
        annual_inr = float(compensation.get("min_annual") or 0) * (12 if compensation.get("period") == "month" else 1)
    lpa = float(annual_inr or 0) / 100_000
    comp_tier = 2.0 if lpa >= 15 else (1.0 if lpa > 10 else 0.0)
    deadline_bonus = 0.0
    deadline = job.get("deadline_utc")
    if deadline:
        try:
            from datetime import timedelta
            due = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            days = (due - now).total_seconds() / 86400
            deadline_bonus = 1.0 if 0 <= days <= 7 else (0.5 if 7 < days <= 14 else 0.0)
        except ValueError:
            pass
    host = (urlparse(str(job.get("application_url") or job.get("canonical_url") or "")).hostname or "").lower()
    adapter = 1.0 if "greenhouse" in host else (0.9 if "lever" in host else 0.85)
    location = str(job.get("location") or "").lower()
    location_tier = 1.0 if "bangalore" in location or "bengaluru" in location else (0.9 if "hyderabad" in location else 0.8)
    return round(0.60 * fit + 0.15 * comp_tier + 0.10 * deadline_bonus + 0.10 * adapter + 0.05 * location_tier, 4)

