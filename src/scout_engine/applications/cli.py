from __future__ import annotations

import json
import os
from pathlib import Path

import typer

from .doctor import inspect_v3_ledger
from .intake import ingest_v3
from .repository import ApplicantRepository

app = typer.Typer(no_args_is_help=True, help="Scout Engine V4 application workflow")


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


def main():
    app()


if __name__ == "__main__":
    main()
