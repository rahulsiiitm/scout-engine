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
"""), (2, """
ALTER TABLE attempts ADD COLUMN confirmation_level TEXT;
ALTER TABLE attempts ADD COLUMN completed_at TEXT;
"""), (3, """
CREATE TABLE adapter_health(source TEXT PRIMARY KEY, consecutive_failures INTEGER NOT NULL DEFAULT 0,
  paused INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
"""), (4, """
ALTER TABLE messages ADD COLUMN job_id INTEGER REFERENCES jobs(id);
"""), (5, """
ALTER TABLE exceptions RENAME TO exceptions_old;
CREATE TABLE exceptions(id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id), code TEXT NOT NULL,
  detail TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
INSERT INTO exceptions(id,job_id,code,detail,resolved,created_at)
  SELECT id,job_id,code,detail,resolved,created_at FROM exceptions_old;
DROP TABLE exceptions_old;
"""), (6, """
ALTER TABLE jobs ADD COLUMN lane TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE jobs ADD COLUMN flags_json TEXT NOT NULL DEFAULT '[]';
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

    def ingest(self, job: dict, accepted: bool, reasons: tuple[str, ...], score: float, *,
               lane: str = "auto", flags: tuple[str, ...] = ()) -> str:
        employer = str(job.get("company") or "").strip()
        req = str(job.get("id") or "").split(":", 1)[-1]
        canonical = str(job.get("canonical_url") or "")
        apply_url = str(job.get("application_url") or canonical)
        state = ApplicationState.QUEUED if accepted else ApplicationState.SKIPPED
        try:
            with self.conn:
                prior = self.conn.execute("SELECT id,opportunity_id,state FROM jobs WHERE employer_key=? AND requisition_id=?", (employer.casefold(), req)).fetchone()
                if prior:
                    if prior["opportunity_id"] != job.get("id"):
                        return "duplicate"
                    return self._recheck(prior, job, accepted, reasons, score, lane, flags, apply_url)
                self.conn.execute("""INSERT INTO jobs(opportunity_id,employer,employer_key,requisition_id,canonical_url,application_url,title,v3_json,state,queue_score,reasons_json,updated_at,lane,flags_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (job.get("id"), employer, employer.casefold(), req, canonical, apply_url, job.get("title") or "", json.dumps(job), state.value, score, json.dumps(reasons), _now(), lane, json.dumps(flags)))
                jid = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                self.conn.execute("INSERT INTO events(job_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?)", (jid, None, state.value, json.dumps({"reasons": reasons, "lane": lane}), _now()))
            return "queued" if accepted else "skipped"
        except sqlite3.IntegrityError:
            return "duplicate"

    def _recheck(self, prior, job: dict, accepted: bool, reasons, score: float, lane: str, flags, apply_url: str) -> str:
        """Refresh a known job from the latest ledger and move it between intake-skipped and queued."""
        old = ApplicationState(prior["state"])
        target, outcome = old, "duplicate"
        if old == ApplicationState.SKIPPED and accepted:
            target, outcome = ApplicationState.QUEUED, "requeued"
        elif old == ApplicationState.QUEUED and not accepted:
            target, outcome = ApplicationState.CANCELLED, "dropped"
        elif old not in {ApplicationState.SKIPPED, ApplicationState.QUEUED}:
            return "duplicate"  # in progress or finished; intake never touches it
        now = _now()
        self.conn.execute("""UPDATE jobs SET v3_json=?,application_url=?,title=?,queue_score=?,reasons_json=?,lane=?,flags_json=?,state=?,updated_at=?
            WHERE id=?""", (json.dumps(job), apply_url, job.get("title") or "", score, json.dumps(reasons), lane, json.dumps(flags), target.value, now, prior["id"]))
        if target != old:
            validate_transition(old, target)
            self.conn.execute("INSERT INTO events(job_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?)",
                              (prior["id"], old.value, target.value, json.dumps({"reason": "intake_recheck", "reasons": reasons, "lane": lane}), now))
        return outcome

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

    def begin_attempt(self, opportunity_id: str) -> str:
        attempt_id = str(uuid4())
        with self.conn:
            row = self.conn.execute("SELECT id,state FROM jobs WHERE opportunity_id=?", (opportunity_id,)).fetchone()
            if not row:
                raise KeyError(opportunity_id)
            old = ApplicationState(row["state"])
            validate_transition(old, ApplicationState.SUBMITTING)
            now = _now()
            self.conn.execute("UPDATE jobs SET state='SUBMITTING',updated_at=? WHERE id=?", (now, row["id"]))
            self.conn.execute("INSERT INTO attempts(attempt_id,job_id,state,created_at) VALUES(?,?,?,?)",
                              (attempt_id, row["id"], "SUBMITTING", now))
            self.conn.execute("INSERT INTO events(job_id,attempt_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?,?)",
                              (row["id"], attempt_id, old.value, "SUBMITTING", "{}", now))
        return attempt_id

    def finish_attempt(self, attempt_id: str, state: ApplicationState, *, confirmation_level: str | None = None,
                       detail: dict | None = None) -> None:
        if state not in {ApplicationState.CONFIRMED, ApplicationState.PENDING_VERIFICATION, ApplicationState.FAILED}:
            raise ValueError("attempt result must be CONFIRMED, PENDING_VERIFICATION, or FAILED")
        if state == ApplicationState.CONFIRMED and confirmation_level not in {"L1", "L2"}:
            raise ValueError("CONFIRMED requires L1 or L2 evidence")
        with self.conn:
            row = self.conn.execute("""SELECT a.job_id,a.state,j.state AS job_state FROM attempts a JOIN jobs j ON j.id=a.job_id
                WHERE a.attempt_id=?""", (attempt_id,)).fetchone()
            if not row or row["state"] != "SUBMITTING" or row["job_state"] != "SUBMITTING":
                raise ValueError("attempt is not in SUBMITTING state")
            validate_transition(ApplicationState(row["job_state"]), state)
            now = _now()
            self.conn.execute("UPDATE attempts SET state=?,confirmation_level=?,completed_at=? WHERE attempt_id=?",
                              (state.value, confirmation_level, now, attempt_id))
            self.conn.execute("UPDATE jobs SET state=?,updated_at=? WHERE id=?", (state.value, now, row["job_id"]))
            self.conn.execute("INSERT INTO events(job_id,attempt_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?,?)",
                              (row["job_id"], attempt_id, "SUBMITTING", state.value, json.dumps(detail or {}), now))

    def recover_inflight(self) -> int:
        with self.conn:
            rows = self.conn.execute("SELECT id,opportunity_id FROM jobs WHERE state='SUBMITTING'").fetchall()
            for row in rows:
                now = _now()
                attempt = self.conn.execute("SELECT attempt_id FROM attempts WHERE job_id=? AND state='SUBMITTING' ORDER BY created_at DESC LIMIT 1", (row["id"],)).fetchone()
                self.conn.execute("UPDATE jobs SET state='PENDING_VERIFICATION',updated_at=? WHERE id=?", (now, row["id"]))
                if attempt:
                    self.conn.execute("UPDATE attempts SET state='PENDING_VERIFICATION',completed_at=? WHERE attempt_id=?", (now, attempt["attempt_id"]))
                self.conn.execute("INSERT INTO events(job_id,attempt_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?,?)",
                                  (row["id"], attempt["attempt_id"] if attempt else None, "SUBMITTING", "PENDING_VERIFICATION", json.dumps({"reason": "crash_recovery"}), now))
        return len(rows)

    def acquire_lease(self, job_id: int, owner: str, *, ttl_seconds: int = 120) -> bool:
        now = datetime.now(timezone.utc)
        expiry = now.timestamp() + ttl_seconds
        expires_at = datetime.fromtimestamp(expiry, timezone.utc).isoformat()
        stamp = now.isoformat()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            current = self.conn.execute("SELECT owner,expires_at FROM leases WHERE job_id=?", (job_id,)).fetchone()
            if current and current["expires_at"] > stamp and current["owner"] != owner:
                self.conn.rollback()
                return False
            self.conn.execute("INSERT INTO leases(job_id,owner,expires_at,heartbeat_at) VALUES(?,?,?,?) "
                              "ON CONFLICT(job_id) DO UPDATE SET owner=excluded.owner,expires_at=excluded.expires_at,heartbeat_at=excluded.heartbeat_at",
                              (job_id, owner, expires_at, stamp))
            self.conn.commit()
            return True
        except Exception:
            self.conn.rollback()
            raise

    def heartbeat_lease(self, job_id: int, owner: str, *, ttl_seconds: int = 120) -> bool:
        now = datetime.now(timezone.utc)
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            changed = connection.execute("UPDATE leases SET expires_at=?,heartbeat_at=? WHERE job_id=? AND owner=?",
                                         (datetime.fromtimestamp(now.timestamp()+ttl_seconds, timezone.utc).isoformat(), now.isoformat(), job_id, owner)).rowcount
            connection.commit()
        finally:
            connection.close()
        return changed == 1

    def release_lease(self, job_id: int, owner: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM leases WHERE job_id=? AND owner=?", (job_id, owner))

    def daily_attempt_count(self, *, since: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM attempts WHERE created_at>=?", (since,)).fetchone()[0]

    def rate_count(self, *, since: str, host: str | None = None, source: str | None = None) -> int:
        query = "SELECT COUNT(*) FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE a.created_at>=?"
        params: list[str] = [since]
        if host:
            query += " AND lower(j.application_url) LIKE ?"
            params.append(f"%://{host}%")
        if source:
            query += " AND json_extract(j.v3_json,'$.source')=?"
            params.append(source)
        return self.conn.execute(query, params).fetchone()[0]

    def active_company_jobs(self, employer_key: str, *, exclude_job_id: int) -> int:
        return self.conn.execute("""SELECT COUNT(*) FROM jobs WHERE employer_key=? AND id<>?
            AND state IN ('QUEUED','FILLING','READY','SUBMITTING','PENDING_VERIFICATION')""",
            (employer_key, exclude_job_id)).fetchone()[0]

    def record_adapter_result(self, source: str, *, unexpected_failure: bool, threshold: int = 3) -> bool:
        with self.conn:
            row = self.conn.execute("SELECT consecutive_failures,paused FROM adapter_health WHERE source=?", (source,)).fetchone()
            failures = (row["consecutive_failures"] if row else 0) + 1 if unexpected_failure else 0
            paused = 1 if failures >= threshold else (row["paused"] if row else 0)
            self.conn.execute("INSERT INTO adapter_health(source,consecutive_failures,paused,updated_at) VALUES(?,?,?,?) "
                              "ON CONFLICT(source) DO UPDATE SET consecutive_failures=excluded.consecutive_failures,paused=excluded.paused,updated_at=excluded.updated_at",
                              (source, failures, paused, _now()))
        return bool(paused)

    def adapter_is_paused(self, source: str) -> bool:
        row = self.conn.execute("SELECT paused FROM adapter_health WHERE source=?", (source,)).fetchone()
        return bool(row and row["paused"])

    def add_evidence(self, attempt_id: str, kind: str, path: str) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO evidence(attempt_id,kind,path,created_at) VALUES(?,?,?,?)",
                              (attempt_id, kind, path, _now()))

    def save_message(self, message_id: str, thread_id: str | None, classification: str,
                     sender_domain: str, snippet: str, job_id: int | None = None) -> bool:
        with self.conn:
            cursor = self.conn.execute("INSERT OR IGNORE INTO messages(message_id,thread_id,classification,sender_domain,snippet,created_at,job_id) VALUES(?,?,?,?,?,?,?)",
                                       (message_id, thread_id, classification, sender_domain, snippet, _now(), job_id))
        return cursor.rowcount == 1

    def confirm_pending_attempt(self, job_id: int, message_id: str) -> bool:
        with self.conn:
            row = self.conn.execute("SELECT attempt_id FROM attempts WHERE job_id=? AND state='PENDING_VERIFICATION' ORDER BY created_at DESC LIMIT 1", (job_id,)).fetchone()
            job = self.conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or not job or job["state"] != "PENDING_VERIFICATION":
                return False
            now = _now()
            self.conn.execute("UPDATE attempts SET state='CONFIRMED',confirmation_level='L2',completed_at=? WHERE attempt_id=?", (now, row["attempt_id"]))
            self.conn.execute("UPDATE jobs SET state='CONFIRMED',updated_at=? WHERE id=?", (now, job_id))
            self.conn.execute("INSERT INTO events(job_id,attempt_id,from_state,to_state,detail_json,created_at) VALUES(?,?,?,?,?,?)",
                              (job_id, row["attempt_id"], "PENDING_VERIFICATION", "CONFIRMED", json.dumps({"confirmation_level": "L2", "message_id": message_id}), now))
            self.conn.execute("INSERT INTO evidence(attempt_id,kind,path,created_at) VALUES(?,?,?,?)", (row["attempt_id"], "L2", message_id, now))
            return True

    def add_exception(self, job_id: int | None, code: str, detail: str) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO exceptions(job_id,code,detail,created_at) VALUES(?,?,?,?)",
                              (job_id, code, detail, _now()))

    def close(self):
        self.conn.close()


def _now():
    return datetime.now(timezone.utc).isoformat()

