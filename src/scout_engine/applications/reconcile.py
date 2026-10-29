from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .repository import ApplicantRepository


def export_confirmed(repo: ApplicantRepository, path: str | Path | None = None) -> dict:
    provided = Path(path) if path is not None else None
    target = provided if provided and provided.suffix.lower() == ".json" else (
        (provided or Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))) / "applications-reconciliation.json"
    )
    prior = {}
    if target.is_file():
        prior = {item["opportunity_id"]: item for item in json.loads(target.read_text(encoding="utf-8")).get("applications", [])}
    rows = repo.conn.execute("""SELECT j.opportunity_id,a.state,a.confirmation_level,a.completed_at FROM attempts a
        JOIN jobs j ON j.id=a.job_id WHERE a.state='CONFIRMED' AND a.confirmation_level IN ('L1','L2')""").fetchall()
    for row in rows:
        prior[row["opportunity_id"]] = {"opportunity_id": row["opportunity_id"], "status": "applied",
                                         "timestamp": row["completed_at"], "confirmation_level": row["confirmation_level"]}
    payload = {"version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
               "applications": [prior[key] for key in sorted(prior)]}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return {"path": str(target), "confirmed": len(payload["applications"])}
