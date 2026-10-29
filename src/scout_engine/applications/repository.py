from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from .state import ApplicationState, validate_transition


MIGRATIONS = [(1, """
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY,
  opportunity_id TEXT NOT NULL UNIQUE,
  employer TEXT NOT NULL,
  employer_key TEXT NOT NULL,
  requisition_id TEXT,
  canonical_url TEXT NOT NULL,
  application_url TEXT NOT NULL,
  title TEXT NOT NULL,
  v3_json TEXT NOT NULL,
  state TEXT NOT NULL,
  queue_score REAL NOT NULL DEFAULT 0,
  reasons_json TEXT NOT NULL DEFAULT '[]',
  updated_at TEXT NOT NULL,
  UNIQUE(employer_key, requisition_id),
  UNIQUE(employer_key, canonical_url)
);
CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), state TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE events (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), attempt_id TEXT, from_state TEXT, to_state TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE evidence (id INTEGER PRIMARY KEY, attempt_id TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE exceptions (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), code TEXT NOT NULL, detail TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE messages (id INTEGER PRIMARY KEY, message_id TEXT NOT NULL UNIQUE, thread_id TEXT, classification TEXT NOT NULL, sender_domain TEXT NOT NULL, snippet TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE outcomes (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), outcome TEXT NOT NULL, occurred_at TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE leases (job_id INTEGER PRIMARY KEY REFERENCES jobs(id), owner TEXT NOT NULL, expires_at TEXT NOT NULL, heartbeat_at TEXT NOT NULL);
CREATE UNIQUE INDEX confirmed_attempt_per_job ON attempts(job_id) WHERE state='CONFIRMED';
""")]


class ApplicantRepository:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    def migrate(self):
        self.conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        applied = {row[0] for row in self.conn.execute("SELECT version FROM schema_migrations")}
        for version, sql in MIGRATIONS:
            if version not in applied:
                with self.conn:
                    self.conn.executescript(sql)
                    self.conn.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, _now()))

    def ingest(self, job: dict, accepted: bool, reasons: tuple[str, ...], score: float) -> str:
        employer = str(job.get("company") or "").strip()
        req = str(job.get("id") or "").split(":", 1)[-1]
        canonical = str(job.get("canonical_url") or "")
        apply_url = str(job.get("application_url") or canonical)
        state = ApplicationState.QUEUED if accepted else ApplicationState.SKIPPED
        try:
            with self.conn:
                prior = self.conn.execute("SELECT opportunity_id FROM jobs WHERE employer_key=? AND requisition_id=?", (employer.casefold(), req)).fetchone()
                if prior:
                    return "duplicate"
                self.conn.execute("""INSERT INTO jobs(opportunity_id,employer,employer_key,requisition_id,canonical_url,application_url,title,v3_json,state,queue_score,reasons_json,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (job.get("id"), employer, employer.casefold(), req, canonical, apply_url, job.get("title") or "", json.dumps(job), state.value, score, json.dumps(reasons), _now()))
                jid = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                self.conn.execute("INSERT INTO events(job_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?)", (jid, None, state.value, json.dumps({"reasons": reasons}), _now()))
            return "queued" if accepted else "skipped"
        except sqlite3.IntegrityError:
            return "duplicate"

    def list_jobs(self, states: tuple[str, ...] | None = None):
        if not states:
            query, params = "SELECT * FROM jobs ORDER BY queue_score DESC, updated_at", ()
        else:
            marks = ",".join("?" for _ in states)
            query, params = f"SELECT * FROM jobs WHERE state IN ({marks}) ORDER BY queue_score DESC, updated_at", states
        return [dict(row) for row in self.conn.execute(query, params)]

    def transition(self, opportunity_id: str, target: ApplicationState, detail: dict | None = None):
        with self.conn:
            row = self.conn.execute("SELECT id,state FROM jobs WHERE opportunity_id=?", (opportunity_id,)).fetchone()
            if not row:
                raise KeyError(opportunity_id)
            old = ApplicationState(row["state"])
            validate_transition(old, target)
            self.conn.execute("UPDATE jobs SET state=?,updated_at=? WHERE id=?", (target.value, _now(), row["id"]))
            self.conn.execute("INSERT INTO events(job_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?)", (row["id"], old.value, target.value, json.dumps(detail or {}), _now()))
            if target == ApplicationState.CONFIRMED:
                self.conn.execute("INSERT INTO attempts VALUES(?,?,?,?)", (str(uuid4()), row["id"], target.value, _now()))

    def close(self):
        self.conn.close()


def _now():
    return datetime.now(timezone.utc).isoformat()

