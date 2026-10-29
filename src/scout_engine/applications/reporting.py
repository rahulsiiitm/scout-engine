from __future__ import annotations

import json
import os
import re
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .repository import ApplicantRepository


def build_daily_report(repo: ApplicantRepository, *, now: datetime | None = None) -> dict:
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Asia/Kolkata"))
    start_utc = datetime.combine(local.date(), time.min, ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc).isoformat()
    discovered = repo.conn.execute("SELECT COUNT(*) FROM events WHERE from_state IS NULL AND created_at>=?", (start_utc,)).fetchone()[0]
    qualified = repo.conn.execute("SELECT COUNT(DISTINCT job_id) FROM events WHERE to_state='QUEUED' AND created_at>=?", (start_utc,)).fetchone()[0]
    prepared = repo.conn.execute("SELECT COUNT(DISTINCT job_id) FROM events WHERE to_state='READY' AND created_at>=?", (start_utc,)).fetchone()[0]
    attempted = repo.conn.execute("SELECT COUNT(*) FROM attempts WHERE created_at>=?", (start_utc,)).fetchone()[0]
    confirmed = repo.conn.execute("SELECT COUNT(*) FROM attempts WHERE state='CONFIRMED' AND completed_at>=?", (start_utc,)).fetchone()[0]
    unresolved_exceptions = repo.conn.execute("SELECT COUNT(*) FROM exceptions WHERE resolved=0").fetchone()[0]
    pending = repo.conn.execute("SELECT COUNT(*) FROM jobs WHERE state='PENDING_VERIFICATION'").fetchone()[0]
    blocked = repo.conn.execute("SELECT COUNT(*) FROM jobs WHERE state='BLOCKED'").fetchone()[0]
    failed_uncertain = repo.conn.execute("SELECT COUNT(*) FROM attempts WHERE state IN ('FAILED','PENDING_VERIFICATION') AND COALESCE(completed_at,created_at)>=?", (start_utc,)).fetchone()[0]
    responses = repo.conn.execute("SELECT COUNT(*) FROM messages WHERE classification IN ('assessment','interview','recruiter_follow_up','rejection','offer') AND created_at>=?", (start_utc,)).fetchone()[0]
    assessments = repo.conn.execute("SELECT COUNT(DISTINCT m.id) FROM messages m WHERE m.classification='assessment' AND m.job_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM outcomes o WHERE o.job_id=m.job_id AND o.outcome='assessment_complete')").fetchone()[0]
    assessment_rows = repo.conn.execute("""SELECT j.employer,j.title,m.snippet,m.created_at FROM messages m
        JOIN jobs j ON j.id=m.job_id WHERE m.classification='assessment'
        AND NOT EXISTS (SELECT 1 FROM outcomes o WHERE o.job_id=m.job_id AND o.outcome='assessment_complete')
        ORDER BY m.created_at DESC""").fetchall()
    exceptions = repo.conn.execute("""SELECT e.code,e.detail,e.created_at,j.employer,j.title FROM exceptions e
        LEFT JOIN jobs j ON j.id=e.job_id WHERE e.resolved=0 ORDER BY e.created_at DESC""").fetchall()
    interviews = repo.conn.execute("SELECT COUNT(*) FROM messages WHERE classification='interview' AND created_at>=?", (start_utc,)).fetchone()[0]
    offers = repo.conn.execute("SELECT COUNT(*) FROM messages WHERE classification='offer' AND created_at>=?", (start_utc,)).fetchone()[0]
    rejections = repo.conn.execute("SELECT COUNT(*) FROM messages WHERE classification='rejection' AND created_at>=?", (start_utc,)).fetchone()[0]
    confirmed_apps = repo.conn.execute("""SELECT j.employer,j.title,j.application_url,a.completed_at,a.confirmation_level
        FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE a.state='CONFIRMED' AND a.completed_at>=? ORDER BY a.completed_at""", (start_utc,)).fetchall()
    state_counts = {}
    for row in repo.conn.execute("SELECT state,COUNT(*) AS count FROM jobs GROUP BY state"):
        state_counts[row["state"]] = row["count"]
    return {
        "date": local.date().isoformat(), "timezone": "Asia/Kolkata", "generated_at": local.isoformat(),
        "discovered": discovered, "qualified": qualified, "prepared": prepared, "attempted": attempted,
        "confirmed": confirmed, "needs_attention": {"exceptions": unresolved_exceptions, "pending_verification": pending, "blocked": blocked},
        "failed_or_uncertain": failed_uncertain, "recruiter_responses": responses,
        "pending_assessments": assessments, "interview_invitations": interviews,
        "pending_assessment_items": [dict(row) | {"deadline": (re.search(r"\b20\d{2}-\d{2}-\d{2}\b", row["snippet"]).group(0)
                                                               if re.search(r"\b20\d{2}-\d{2}-\d{2}\b", row["snippet"]) else None)}
                                      for row in assessment_rows],
        "assisted_packets": [dict(row) for row in exceptions],
        "conversion_metrics": {"attempted": attempted, "confirmed": confirmed, "interview_invitations": interviews,
                               "offers": offers, "rejections": rejections},
        "confirmed_applications": [dict(row) for row in confirmed_apps], "current_state_counts": state_counts,
    }


def render_markdown(report: dict) -> str:
    lines = [f"# Scout applicant daily report — {report['date']} ({report['timezone']})", "",
             "## Funnel today", "", f"- Discovered: {report['discovered']}", f"- Qualified: {report['qualified']}",
             f"- Prepared: {report['prepared']}", f"- Attempted: {report['attempted']}", f"- Confirmed: {report['confirmed']}",
             "", "## Needs attention", "", f"- Exceptions: {report['needs_attention']['exceptions']}",
             f"- Pending verification: {report['needs_attention']['pending_verification']}",
             f"- Blocked: {report['needs_attention']['blocked']}", f"- Failed or uncertain today: {report['failed_or_uncertain']}",
             "", "## Assisted packets", ""]
    if report["assisted_packets"]:
        for packet in report["assisted_packets"]:
            role = f" — {packet['title']}" if packet.get("title") else ""
            lines.append(f"- {packet.get('code')} {packet.get('employer') or ''}{role}: {packet.get('detail')}")
    else:
        lines.append("- None")
    lines.extend(["", "## Pending assessments", ""])
    if report["pending_assessment_items"]:
        for item in report["pending_assessment_items"]:
            lines.append(f"- {item['employer']} — {item['title']} | deadline: {item['deadline'] or 'not found in message'} | received: {item['created_at']}")
    else:
        lines.append("- None")
    lines.extend([
             "", "## Recruiter activity", "", f"- Responses: {report['recruiter_responses']}",
             f"- Pending assessments: {report['pending_assessments']}",
             f"- Interview invitations: {report['interview_invitations']}", "", "## Confirmed applications", ""])
    if report["confirmed_applications"]:
        for item in report["confirmed_applications"]:
            lines.append(f"- {item['employer']} — {item['title']} | {item['completed_at']} | {item['confirmation_level']} | {item['application_url']}")
    else:
        lines.append("- None")
    lines.extend(["", "## Conversion metrics", "", f"- Attempted: {report['conversion_metrics']['attempted']}",
                  f"- Confirmed: {report['conversion_metrics']['confirmed']}",
                  f"- Interviews: {report['conversion_metrics']['interview_invitations']}",
                  f"- Offers: {report['conversion_metrics']['offers']}",
                  f"- Rejections: {report['conversion_metrics']['rejections']}", ""])
    return "\n".join(lines)


def write_daily_report(repo: ApplicantRepository, directory: str | Path | None = None, *, now: datetime | None = None) -> dict:
    report = build_daily_report(repo, now=now)
    target = Path(directory or os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant")) / "reports"
    target.mkdir(parents=True, exist_ok=True)
    base = target / report["date"]
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    for path in (json_path, md_path):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return {"json_path": str(json_path), "markdown_path": str(md_path), "confirmed": report["confirmed"]}
