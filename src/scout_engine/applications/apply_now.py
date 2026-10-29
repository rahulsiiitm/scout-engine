"""Daily apply-now digest: ranked jobs the user still has to apply to, with reminders until marked."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .repository import ApplicantRepository
from .state import ApplicationState, validate_transition

IST = ZoneInfo("Asia/Kolkata")
ACTIONS = {"applied": "manual_applied", "skipped": "manual_skipped", "snoozed": "manual_snoozed"}
OPEN_STATES = ("QUEUED", "READY", "BLOCKED", "FAILED")
URGENT_DAYS = 3
PER_EMPLOYER = 2


def mark(repo: ApplicantRepository, opportunity_id: str, action: str, *, until: datetime | None = None,
         note: str = "") -> dict:
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {sorted(ACTIONS)}")
    if action == "snoozed" and until is None:
        raise ValueError("snoozed requires an until date")
    row = repo.conn.execute("SELECT id,state FROM jobs WHERE opportunity_id=?", (opportunity_id,)).fetchone()
    if not row:
        raise KeyError(opportunity_id)
    now = datetime.now(timezone.utc).isoformat()
    detail = json.dumps({"until": until.astimezone(timezone.utc).isoformat() if until else None, "note": note}, sort_keys=True)
    with repo.conn:
        repo.conn.execute("INSERT INTO outcomes(job_id,outcome,occurred_at,detail) VALUES(?,?,?,?)",
                          (row["id"], ACTIONS[action], now, detail))
    if action == "skipped":
        try:
            validate_transition(row["state"], ApplicationState.CANCELLED)
        except ValueError:
            pass
        else:
            repo.transition(opportunity_id, ApplicationState.CANCELLED, {"reason": "user_skipped", "note": note})
    return {"opportunity_id": opportunity_id, "action": action, "until": until.isoformat() if until else None}


def build_digest(repo: ApplicantRepository, *, now: datetime | None = None, limit: int = 10,
                 per_employer: int = PER_EMPLOYER) -> dict:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    marks = ",".join("?" for _ in OPEN_STATES)
    rows = repo.conn.execute(f"""SELECT j.*, (SELECT MIN(created_at) FROM events e WHERE e.job_id=j.id) AS queued_at
        FROM jobs j WHERE j.state IN ({marks})
        AND NOT EXISTS (SELECT 1 FROM outcomes o WHERE o.job_id=j.id AND o.outcome IN ('manual_applied','manual_skipped'))
        AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.job_id=j.id AND a.state='CONFIRMED')""", OPEN_STATES).fetchall()
    items, expired, snoozed = [], 0, 0
    for row in rows:
        snooze = repo.conn.execute("""SELECT detail FROM outcomes WHERE job_id=? AND outcome='manual_snoozed'
            ORDER BY occurred_at DESC LIMIT 1""", (row["id"],)).fetchone()
        if snooze and (until := json.loads(snooze["detail"]).get("until")) and _parse(until) > now:
            snoozed += 1
            continue
        job = json.loads(row["v3_json"])
        deadline = _parse(job.get("deadline_utc"))
        if deadline and deadline < now:
            expired += 1
            continue
        days_left = (deadline - now).days if deadline else None
        queued_at = _parse(row["queued_at"])
        items.append({
            "opportunity_id": row["opportunity_id"], "employer": row["employer"], "title": row["title"],
            "application_url": row["application_url"], "state": row["state"], "queue_score": row["queue_score"],
            "deadline_utc": deadline.isoformat() if deadline else None, "days_left": days_left,
            "urgent": days_left is not None and days_left <= URGENT_DAYS,
            "days_waiting": (now - queued_at).days if queued_at else 0,
            "fit_score": job.get("fit_score") or job.get("fit"), "kind": job.get("kind"),
            "conversion_signal": job.get("conversion_signal") or job.get("conversion"),
            "lane": row["lane"], "flags": json.loads(row["flags_json"]),
        })
    items.sort(key=lambda item: (not item["urgent"], item["days_left"] if item["urgent"] else 0, -item["queue_score"]))
    shown, per_company = [], {}
    for item in items:
        key = item["employer"].casefold()
        if item["urgent"] or per_company.get(key, 0) < per_employer:  # urgent jobs are never hidden by the cap
            per_company[key] = per_company.get(key, 0) + 1
            shown.append(item)
    local = now.astimezone(IST)
    return {"date": local.date().isoformat(), "timezone": "Asia/Kolkata", "generated_at": local.isoformat(),
            "pending_total": len(items), "urgent_total": sum(item["urgent"] for item in items),
            "expired_unapplied": expired, "snoozed": snoozed, "items": shown[:limit]}


def render_markdown(digest: dict) -> str:
    lines = [f"# Apply now - {digest['date']}", "",
             f"{digest['pending_total']} jobs waiting for you ({digest['urgent_total']} closing within {URGENT_DAYS} days). "
             f"Showing top {len(digest['items'])}.", ""]
    if not digest["items"]:
        lines.append("Nothing waiting.")
    for number, item in enumerate(digest["items"], 1):
        flag = "[URGENT] " if item["urgent"] else ""
        deadline = f"closes in {item['days_left']}d" if item["days_left"] is not None else "no deadline listed"
        extras = [deadline, f"waiting {item['days_waiting']}d"]
        extras += [flag.replace("_", " ") for flag in item["flags"]]
        if item["fit_score"] is not None:
            extras.append(f"fit {item['fit_score']}")
        if item["conversion_signal"] not in (None, "unknown"):
            extras.append(f"conversion: {item['conversion_signal']}")
        lines.extend([f"{number}. {flag}**{item['employer']} - {item['title']}**", f"   - {' | '.join(extras)}",
                      f"   - Apply: {item['application_url']}", f"   - Done? `scout-applicant mark {item['opportunity_id']} applied`", ""])
    if digest["expired_unapplied"]:
        lines.append(f"_{digest['expired_unapplied']} job(s) passed their deadline without being marked._")
    if digest["snoozed"]:
        lines.append(f"_{digest['snoozed']} job(s) snoozed._")
    return "\n".join(lines) + "\n"


def write_digest(repo: ApplicantRepository, directory: str | Path | None = None, *, now: datetime | None = None,
                 limit: int = 10) -> dict:
    digest = build_digest(repo, now=now, limit=limit)
    target = Path(directory or os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant")) / "reports"
    target.mkdir(parents=True, exist_ok=True)
    base = target / f"apply-now-{digest['date']}"
    json_path, md_path = base.with_suffix(".json"), base.with_suffix(".md")
    json_path.write_text(json.dumps(digest, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(digest), encoding="utf-8")
    for path in (json_path, md_path):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return {"json_path": str(json_path), "markdown_path": str(md_path), "pending_total": digest["pending_total"],
            "urgent_total": digest["urgent_total"]}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_until(value: str) -> datetime:
    """Accept YYYY-MM-DD (IST midnight) or a day count like '3d'."""
    if value.endswith("d") and value[:-1].isdigit():
        return datetime.now(timezone.utc) + timedelta(days=int(value[:-1]))
    return datetime.combine(datetime.strptime(value, "%Y-%m-%d").date(), datetime.min.time(), IST)
