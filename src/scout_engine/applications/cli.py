from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path

import typer
import yaml

from .doctor import inspect_v3_ledger
from .intake import ingest_v3
from .repository import ApplicantRepository
from .answers import check_claims, resolve_answer
from .profile import ApprovedTemplate, EncryptedProfileStore, extract_resume_draft, verify_fact, _fernet
from .reconcile import export_confirmed
from .gmail_sync import create_gmail_client, sync_messages
from .reporting import write_daily_report
from .apply_now import mark as mark_job, parse_until, write_digest
from .backup import backup_database, restore_database
from .health import inspect_health
from .scheduler import run_worker

app = typer.Typer(no_args_is_help=True, help="Scout Engine V4 application workflow")
profile_app = typer.Typer(no_args_is_help=True)
answer_app = typer.Typer(no_args_is_help=True)
app.add_typer(profile_app, name="profile")
app.add_typer(answer_app, name="answer")


def _db():
    return Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant")) / "applicant.sqlite3"


@app.command()
def doctor(path: Path = typer.Option(Path("data/opportunities.json")), max_age_hours: float | None = typer.Option(None, min=0)):
    """Validate the V3 source schema, required fields, freshness and open state."""
    report = inspect_v3_ledger(path, max_age_hours=max_age_hours)
    typer.echo(json.dumps(report, sort_keys=True))
    if not report["ok"]:
        raise typer.Exit(1)


@app.command()
def ingest(path: Path = typer.Option(Path("data/opportunities.json")), max_age_hours: float = typer.Option(48, min=0)):
    """Idempotently ingest only V3 opportunities that pass application gates."""
    typer.echo(json.dumps(ingest_v3(path, max_age_hours=max_age_hours), sort_keys=True))


@app.command()
def queue():
    """List dry-run application queue items in score order."""
    repo = ApplicantRepository(_db())
    typer.echo(json.dumps(repo.list_jobs(("QUEUED",)), sort_keys=True))
    repo.close()


@app.command()
def plan():
    """Show the currently queued plan; this command never submits."""
    queue()


@app.command()
def status():
    """Summarize applicant ledger state counts."""
    repo = ApplicantRepository(_db())
    counts = {}
    for item in repo.list_jobs():
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    typer.echo(json.dumps({"states": counts}, sort_keys=True))
    repo.close()


@app.command()
def exceptions():
    """List unresolved applicant exceptions without exposing full message bodies."""
    repo = ApplicantRepository(_db())
    rows = [dict(row) for row in repo.conn.execute(
        "SELECT id,job_id,code,detail,created_at FROM exceptions WHERE resolved=0 ORDER BY created_at DESC")]
    typer.echo(json.dumps({"count": len(rows), "exceptions": rows}, sort_keys=True))
    repo.close()


@app.command()
def health():
    """Check applicant database health and recovery state."""
    repo = ApplicantRepository(_db())
    result = inspect_health(repo)
    typer.echo(json.dumps(result, sort_keys=True))
    repo.close()
    if not result["ok"]:
        raise typer.Exit(1)


@app.command()
def report():
    """Write today's private Markdown and JSON report from ledger records."""
    repo = ApplicantRepository(_db())
    try:
        typer.echo(json.dumps(write_daily_report(repo), sort_keys=True))
    finally:
        repo.close()


@app.command("apply-now")
def apply_now(limit: int = typer.Option(10, min=1)):
    """Write and print today's ranked list of jobs still waiting for you to apply."""
    repo = ApplicantRepository(_db())
    try:
        result = write_digest(repo, limit=limit)
        typer.echo(Path(result["markdown_path"]).read_text(encoding="utf-8"))
        typer.echo(json.dumps(result, sort_keys=True))
    finally:
        repo.close()


@app.command()
def mark(opportunity_id: str, action: str = typer.Argument(..., help="applied, skipped or snoozed"),
         until: str | None = typer.Option(None, help="Snooze until YYYY-MM-DD or e.g. 3d"),
         note: str = typer.Option("")):
    """Record that you applied to, skipped or snoozed a job so reminders stop."""
    repo = ApplicantRepository(_db())
    try:
        result = mark_job(repo, opportunity_id, action, until=parse_until(until) if until else None, note=note)
    except (KeyError, ValueError) as exc:
        typer.echo(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        raise typer.Exit(2) from exc
    finally:
        repo.close()
    typer.echo(json.dumps({"ok": True} | result, sort_keys=True))


@app.command()
def backup(destination: Path = typer.Option(..., "--destination")):
    """Create an encrypted SQLite backup using the configured profile key."""
    path = backup_database(_db(), destination)
    typer.echo(json.dumps({"encrypted_backup": str(path)}, sort_keys=True))


@app.command()
def restore(archive: Path = typer.Option(...), destination: Path = typer.Option(...)):
    """Restore and integrity-check an encrypted SQLite backup."""
    path = restore_database(archive, destination)
    typer.echo(json.dumps({"restored_database": str(path)}, sort_keys=True))


@app.command()
def worker(ledger: Path = typer.Option(Path("data/opportunities.json")),
           schedule: Path = typer.Option(Path("config/applicant_schedule.yaml")),
           poll_seconds: int = typer.Option(30, min=1)):
    """Run restart-safe local schedule; does not submit applications."""
    stop = False
    def request_stop(signum, frame):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    run_worker(_db(), ledger, schedule, poll_seconds=poll_seconds, stop_requested=lambda: stop)


@app.command()
def run(dry_run: bool = typer.Option(False, "--dry-run"), live: bool = typer.Option(False, "--live")):
    """Prepare the queue in dry-run mode; live submission stays behind authorization gates."""
    if dry_run == live:
        typer.echo(json.dumps({"ok": False, "error": "choose exactly one of --dry-run or --live"}))
        raise typer.Exit(2)
    if dry_run:
        queue()
        return
    if not sys.stdin.isatty():
        typer.echo(json.dumps({"ok": False, "error": "live mode requires an interactive terminal"}))
        raise typer.Exit(2)
    typer.echo(json.dumps({"ok": False, "error": "live worker is not enabled; no job can be submitted"}))
    raise typer.Exit(2)


@app.command()
def pause():
    """Pause application processing immediately."""
    target = Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
    target.mkdir(parents=True, exist_ok=True)
    (target / "PAUSED").write_text("paused\n", encoding="utf-8")
    typer.echo(json.dumps({"paused": True}))


@app.command()
def resume():
    """Clear the application pause file (kill switch remains independent)."""
    target = Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
    (target / "PAUSED").unlink(missing_ok=True)
    typer.echo(json.dumps({"paused": False}))


@app.command()
def reconcile(output: Path | None = typer.Option(None, "--output")):
    """Export minimal L1/L2-confirmed records for an independent V3 merge."""
    repo = ApplicantRepository(_db())
    typer.echo(json.dumps(export_confirmed(repo, output), sort_keys=True))
    repo.close()


@app.command("inbox-sync")
def inbox_sync():
    """Read application-labeled Gmail metadata/snippets; never send mail."""
    repo = ApplicantRepository(_db())
    try:
        client = create_gmail_client()
        config = yaml.safe_load(Path("config/gmail.yaml").read_text(encoding="utf-8"))
        messages = client.fetch(config["search_query"], int(config.get("max_results_per_sync", 100)))
        typer.echo(json.dumps(sync_messages(repo, messages), sort_keys=True))
    except RuntimeError as exc:
        typer.echo(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        raise typer.Exit(2) from exc
    finally:
        repo.close()


@profile_app.command("init")
def profile_init(resume: Path = typer.Option(..., exists=True, readable=True, dir_okay=False)):
    """Extract draft profile facts and require explicit per-field verification."""
    _fernet()  # Fail before prompting for private values when encryption is not configured.
    draft = extract_resume_draft(resume)
    for field in ("name", "email", "phone", "degree", "school", "graduation_year", "github", "linkedin", "portfolio"):
        fact = draft.facts.get(field)
        value = typer.prompt(f"{field} (draft; verify or correct)", default=fact.value if fact else "", show_default=False)
        if value and typer.confirm(f"Mark {field} as verified?", default=False):
            verify_fact(draft, field, value)
    EncryptedProfileStore().save(draft)
    typer.echo(json.dumps({"saved": True, "verified_fields": sorted(k for k, v in draft.facts.items() if v.verified),
                           "resume_sha256": draft.resume_sha256}, sort_keys=True))


@answer_app.command("approve")
def approve_answer(question: str = typer.Option(...), answer: str = typer.Option(...)):
    """Save a reusable answer only after interactive approval."""
    if not typer.confirm("Approve this exact answer template for reuse?", default=False):
        raise typer.Exit(1)
    store = EncryptedProfileStore()
    profile = store.load()
    profile.answer_templates.append(ApprovedTemplate(question=question, answer=answer))
    store.save(profile)
    typer.echo(json.dumps({"approved": True}))


@answer_app.command("resolve")
def resolve(question: str = typer.Option(...), option: list[str] | None = typer.Option(None)):
    """Resolve a question from verified facts/templates or route it to HUMAN_ONLY."""
    answer = resolve_answer(question, EncryptedProfileStore().load(), option)
    typer.echo(json.dumps(answer.__dict__, sort_keys=True))


@answer_app.command("check-claims")
def claim_check(payload: Path = typer.Option(..., exists=True, readable=True, dir_okay=False)):
    """Validate structured factual claims against verified profile fact IDs."""
    claims = json.loads(payload.read_text(encoding="utf-8"))
    valid, errors = check_claims(claims, EncryptedProfileStore().load())
    typer.echo(json.dumps({"valid": valid, "errors": errors}, sort_keys=True))
    if not valid:
        raise typer.Exit(1)


def main():
    app()


if __name__ == "__main__":
    main()
