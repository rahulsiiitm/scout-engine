from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REQUIRED_FIELDS = ("id", "company", "title", "kind", "source", "canonical_url")
OPEN_STATUS = "open"


def inspect_v3_ledger(path: str | Path = "data/opportunities.json", *, max_age_hours: float | None = None,
                      now: datetime | None = None) -> dict[str, Any]:
    """Return a machine-readable safety report; never modifies the V3 ledger."""
    source = Path(path)
    age_limit = max_age_hours if max_age_hours is not None else float(os.getenv("SCOUT_APPLICANT_MAX_AGE_HOURS", "48"))
    if age_limit < 0:
        raise ValueError("max_age_hours must be non-negative")
    issues: list[dict[str, Any]] = []
    report: dict[str, Any] = {"ok": False, "path": str(source), "schema_version": None,
                              "records": 0, "eligible": 0, "issues": issues}
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report["issues"].append({"code": "ledger_unreadable", "detail": str(exc)})
        return report
    version = raw.get("version") if isinstance(raw, dict) else None
    report["schema_version"] = version
    if version != 3:
        report["issues"].append({"code": "unsupported_schema_version", "detail": f"expected 3, found {version!r}"})
    items = raw.get("opportunities") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        report["issues"].append({"code": "invalid_opportunities", "detail": "opportunities must be an array"})
        return report
    report["records"] = len(items)
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            report["issues"].append({"code": "invalid_record", "index": index, "detail": "record must be an object"})
            continue
        identifier = item.get("id", f"index:{index}")
        errors: list[str] = []
        for field in REQUIRED_FIELDS:
            if not isinstance(item.get(field), str) or not item[field].strip():
                errors.append(f"missing_{field}")
        if item.get("source_status") != OPEN_STATUS:
            errors.append("not_confirmed_open")
        verified = item.get("last_verified_utc")
        verified_at: datetime | None = None
        if not isinstance(verified, str) or not verified:
            errors.append("missing_last_verified")
        else:
            try:
                verified_at = datetime.fromisoformat(verified.replace("Z", "+00:00"))
                if verified_at.tzinfo is None:
                    verified_at = verified_at.replace(tzinfo=timezone.utc)
                if (instant - verified_at).total_seconds() > age_limit * 3600:
                    errors.append("stale_last_verified")
                if (verified_at - instant).total_seconds() > 300:
                    errors.append("future_last_verified")
            except ValueError:
                errors.append("invalid_last_verified")
        if errors:
            for code in errors:
                report["issues"].append({"code": code, "opportunity_id": identifier})
        else:
            report["eligible"] += 1
    grouped: dict[str, dict[str, Any]] = {}
    for issue in issues:
        group = grouped.setdefault(issue["code"], {"code": issue["code"], "count": 0, "examples": []})
        group["count"] += 1
        if "opportunity_id" in issue and len(group["examples"]) < 5:
            group["examples"].append(issue["opportunity_id"])
        if "detail" in issue:
            group["detail"] = issue["detail"]
    report["issues"] = sorted(grouped.values(), key=lambda group: group["code"])
    report["ok"] = not issues
    report["max_age_hours"] = age_limit
    return report

