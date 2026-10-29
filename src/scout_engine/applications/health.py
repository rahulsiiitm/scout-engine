from __future__ import annotations

import os

from .repository import ApplicantRepository


def inspect_health(repo: ApplicantRepository) -> dict:
    integrity = repo.conn.execute("PRAGMA integrity_check").fetchone()[0]
    paused = repo.path.parent.joinpath("PAUSED").exists() or bool(os.getenv("SCOUT_APPLICANT_KILL_SWITCH"))
    inflight = repo.conn.execute("SELECT COUNT(*) FROM jobs WHERE state='SUBMITTING'").fetchone()[0]
    return {"ok": integrity == "ok", "database_integrity": integrity, "paused": paused,
            "inflight_requiring_recovery": inflight}
