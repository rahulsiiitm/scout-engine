from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import urlparse

import yaml

from ..email_signals import SignalKind, classify_email
from .profile import _fernet
from .repository import ApplicantRepository


GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
)


@dataclass(frozen=True)
class GmailMessage:
    message_id: str
    thread_id: str
    sender: str
    subject: str
    snippet: str
    received_at: datetime
    labels: tuple[str, ...] = ()
    application_labeled: bool = False


class GoogleGmailClient:
    """Metadata/snippet-only Gmail reader. It exposes no send or reply method."""

    def __init__(self, service):
        self.service = service

    def fetch(self, query: str, limit: int = 100) -> list[GmailMessage]:
        response = self.service.users().messages().list(userId="me", q=query, maxResults=limit).execute()
        result: list[GmailMessage] = []
        for item in response.get("messages", []):
            message = self.service.users().messages().get(userId="me", id=item["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"]).execute()
            headers = {h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])}
            received_ms = int(message.get("internalDate") or 0)
            result.append(GmailMessage(message_id=message["id"], thread_id=message.get("threadId", ""),
                sender=headers.get("from", ""), subject=headers.get("subject", ""),
                snippet=message.get("snippet", ""), received_at=datetime.fromtimestamp(received_ms / 1000, timezone.utc),
                labels=tuple(message.get("labelIds", [])), application_labeled="label:" in query.lower()))
        return result


def create_gmail_client(client_file: str | Path | None = None, token_file: str | Path | None = None,
                        *, allow_interactive: bool = True):
    """Run the user's OAuth flow and keep the refresh token encrypted outside the repo."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("Gmail support is optional; install Scout Engine with the [gmail] extra") from exc

    private_dir = Path(os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
    source = Path(client_file or os.getenv("GOOGLE_OAUTH_CLIENT_FILE", ""))
    token = Path(token_file or private_dir / "gmail-token.fernet")
    if not source.is_file():
        raise RuntimeError("Google OAuth client file is required via GOOGLE_OAUTH_CLIENT_FILE")
    credentials = None
    if token.is_file():
        try:
            info = json.loads(_fernet().decrypt(token.read_bytes()))
            credentials = Credentials.from_authorized_user_info(info, list(GMAIL_SCOPES))
        except Exception as exc:
            raise RuntimeError("Gmail token could not be decrypted; check the encryption key") from exc
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        else:
            if not allow_interactive:
                raise RuntimeError("No usable encrypted Gmail token; run inbox-sync interactively to authorize first")
            credentials = InstalledAppFlow.from_client_secrets_file(str(source), list(GMAIL_SCOPES)).run_local_server(port=0)
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_bytes(_fernet().encrypt(credentials.to_json().encode("utf-8")))
        try:
            os.chmod(token, 0o600)
        except OSError:
            pass
    return GoogleGmailClient(build("gmail", "v1", credentials=credentials, cache_discovery=False))


def _sender_domain(address: str) -> str:
    email_address = parseaddr(address)[1]
    return email_address.rsplit("@", 1)[-1].lower().rstrip(".") if "@" in email_address else ""


def _redact_snippet(value: str, limit: int = 240) -> str:
    value = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[email]", value, flags=re.I)
    value = re.sub(r"(?<!\w)\+?\d[\d ()-]{8,}\d(?!\w)", "[phone]", value)
    return " ".join(value.split())[:limit]


def _domain_match(sender: str, domain: str) -> bool:
    return bool(domain and (sender == domain or sender.endswith("." + domain)))


def _employer_domains(job: dict, ats_domains: set[str]) -> set[str]:
    result = set()
    explicit = (job.get("metadata") or {}).get("employer_domain")
    if explicit:
        result.add(str(explicit).lower().strip("."))
    for field in ("canonical_url", "application_url"):
        host = (urlparse(str(job.get(field) or "")).hostname or "").lower()
        if host and not any(_domain_match(host, ats) for ats in ats_domains):
            result.add(host)
    return result


def correlate_message(repo: ApplicantRepository, message: GmailMessage, *, ats_domains: set[str], label_name: str,
                      now: datetime | None = None) -> list[dict]:
    sender_domain = _sender_domain(message.sender)
    labeled = message.application_labeled or any(label.casefold() == label_name.casefold() for label in message.labels)
    trusted_domain = any(_domain_match(sender_domain, domain) for domain in ats_domains)
    if not trusted_domain and not labeled:
        return []
    existing_thread = repo.conn.execute("SELECT job_id FROM messages WHERE thread_id=? AND job_id IS NOT NULL LIMIT 1", (message.thread_id,)).fetchone() if message.thread_id else None
    if existing_thread:
        prior_job = repo.conn.execute("SELECT opportunity_id FROM jobs WHERE id=?", (existing_thread["job_id"],)).fetchone()
        if prior_job:
            return [{"job_id": existing_thread["job_id"], "opportunity_id": prior_job["opportunity_id"], "score": 3, "domain_match": True}]
    text = f"{message.subject} {message.snippet}".lower()
    current = now or message.received_at
    rows = repo.conn.execute("""SELECT j.*,a.created_at AS attempted_at,a.state AS attempt_state
        FROM jobs j JOIN attempts a ON a.job_id=j.id
        WHERE a.state IN ('PENDING_VERIFICATION','CONFIRMED') ORDER BY a.created_at DESC""").fetchall()
    candidates = []
    for row in rows:
        job = json.loads(row["v3_json"])
        try:
            attempted = datetime.fromisoformat(row["attempted_at"].replace("Z", "+00:00"))
            if attempted.tzinfo is None:
                attempted = attempted.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        age = current - attempted
        if age < timedelta(0) or age > timedelta(days=365):
            continue
        app_host = (urlparse(str(job.get("application_url") or "")).hostname or "").lower()
        ats_job_match = any(_domain_match(app_host, domain) for domain in ats_domains)
        source = str(job.get("source") or "").lower()
        ats_job_match = ats_job_match or any(source == domain.split(".")[0] or source in domain for domain in ats_domains)
        employer_job_match = any(_domain_match(sender_domain, domain) for domain in _employer_domains(job, ats_domains))
        trusted_job_domain = (trusted_domain and ats_job_match) or employer_job_match
        if not labeled and not trusted_job_domain:
            continue
        title = " ".join(str(row["title"]).lower().split())
        company = " ".join(str(row["employer"]).lower().split())
        role_match = bool(title and title in text)
        company_match = bool(company and company in text)
        candidates.append({"job_id": row["id"], "opportunity_id": row["opportunity_id"],
                           "score": int(role_match) * 2 + int(company_match),
                           "domain_match": bool(trusted_domain or trusted_job_domain)})
    if not candidates:
        return []
    best = max(candidate["score"] for candidate in candidates)
    if best > 0:
        candidates = [candidate for candidate in candidates if candidate["score"] == best]
    return candidates


def sync_messages(repo: ApplicantRepository, messages: list[GmailMessage], *, config_path: str | Path = "config/gmail.yaml",
                  now: datetime | None = None) -> dict[str, int]:
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    ats_domains = {str(domain).lower() for domain in config.get("ats_domains", [])}
    label_name = str(config.get("application_label", "ScoutApplications"))
    max_chars = int(config.get("max_snippet_chars", 240))
    counts = {"stored": 0, "duplicates": 0, "unmatched": 0, "ambiguous": 0, "confirmed_l2": 0, "ignored": 0}
    for message in messages:
        sender_domain = _sender_domain(message.sender)
        labeled = message.application_labeled or any(label.casefold() == label_name.casefold() for label in message.labels)
        if not labeled and not any(_domain_match(sender_domain, domain) for domain in ats_domains):
            counts["ignored"] += 1
            continue
        classification = classify_email(message.subject, message.snippet)
        if classification is None:
            counts["ignored"] += 1
            continue
        candidates = correlate_message(repo, message, ats_domains=ats_domains, label_name=label_name, now=now)
        job_id = candidates[0]["job_id"] if len(candidates) == 1 else None
        stored = repo.save_message(message.message_id, message.thread_id, classification.value, sender_domain,
                                   _redact_snippet(message.snippet, max_chars), job_id)
        if not stored:
            counts["duplicates"] += 1
            continue
        counts["stored"] += 1
        if len(candidates) > 1:
            counts["ambiguous"] += 1
            ids = sorted(candidate["opportunity_id"] for candidate in candidates)
            repo.add_exception(None, "email_match_ambiguous", json.dumps({"message_id": message.message_id, "candidate_opportunity_ids": ids}))
        elif not candidates:
            counts["unmatched"] += 1
        elif classification == SignalKind.APPLICATION_CONFIRMATION:
            if repo.confirm_pending_attempt(job_id, message.message_id):
                counts["confirmed_l2"] += 1
    return counts
