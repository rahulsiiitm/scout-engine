# V4 operations

## Local setup

Use Python 3.12 and create a project-local environment with `py -3.12 -m venv .venv`, then install the project and test dependencies with `.venv\Scripts\python -m pip install -e ".[dev]"`. Add `.[browser]` and `python -m playwright install chromium` to run browser fixtures; add `.[gmail]` only when configuring inbox sync. On Windows the `tzdata` runtime dependency supplies IANA time zones to `zoneinfo`. Set `APPLICANT_DATA_DIR` to a private directory outside this checkout. Generate a Fernet key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; store it in an OS secret manager and provide it as `SCOUT_APPLICANT_ENCRYPTION_KEY`. Never put the real key in `.env`, shell history, or source control. `.env.example` contains empty placeholders only.

Run `scout-applicant doctor` before `ingest`. Doctor validates the canonical V3 source; a nonzero result is a fail-closed gate. Use `queue`, `plan`, `status`, and `report` to inspect the private applicant ledger. The scheduler uses `config/applicant_schedule.yaml` (07:37 discovery reference, 30-minute delay, 20:00 report in Asia/Kolkata); its worker currently performs V3 ingestion and report generation only.

## Docker Compose

Copy `.env.example` to `.env` in a private deployment checkout and provide the encryption key through the host's protected secret mechanism. `docker compose config` validates configuration; `docker compose build` builds the image and `docker compose up -d` starts it. These runtime steps have not been validated or executed for this project. The compose file exposes no ports, mounts V3 data and config read-only, uses a persistent `/private` volume, sets CPU/memory limits, and runs as a non-root user. Do not deploy until the host is selected and the image has been reviewed and tested.

The deployment configs default to `DRY_RUN`; the worker does not have an application submission loop. No scheduler or host will bypass V3's discovery workflow.

## Gmail

Inbox sync is optional. Configure a Google OAuth desktop client file in the private data directory and complete user consent for the requested `gmail.readonly` and `gmail.compose` scopes. The client stores its token encrypted with the profile key, queries the configured application label, and stores only message/thread IDs, sender domain, classification, and a redacted snippet. There is no send method. For scheduled sync, set `gmail_sync_enabled: true` in `config/applicant_schedule.yaml`; the 19:30 IST slot uses an existing encrypted token and never opens interactive OAuth. Missing credentials are recorded as an exception and the worker continues. OAuth setup and live sync remain unverified.

## Backup and recovery

Create an encrypted database backup with `scout-applicant backup --destination <private-path>/applicant-YYYY-MM-DD.enc`. The backup uses the same Fernet key as the profile; store the archive and key separately from the host and test restore periodically. Restore only to a new/empty private destination: `scout-applicant restore --archive <archive> --destination <private-path>/restored.sqlite3`. Restore decrypts to a temporary file, checks SQLite integrity, then atomically installs it. Wrong-key and round-trip behavior are covered by tests. Do not overwrite a live database; stop the worker, preserve the current database, restore to a separate path, inspect it, then switch paths deliberately.

After a crash, startup recovery changes `SUBMITTING` records to `PENDING_VERIFICATION`; it never retries the submission. Reconcile confirmation only from L1 on-page evidence or a matched L2 acknowledgment. Review `scout-applicant exceptions` and `report` for assisted handoffs and uncertainty. `pause` writes the private pause flag; `SCOUT_APPLICANT_KILL_SWITCH` is an independent emergency stop.

## Logging and privacy

Store reports, profile, database, browser evidence, Gmail token and backup archives only under the private data directory. Do not enable screenshots on candidate pages unless their storage and redaction are reviewed. Install the pre-commit hook with `pre-commit install`; `.pre-commit-config.yaml` invokes `scripts/precommit_scan.py` against staged files to reject likely credentials, PII and private data files. The scan is defense in depth, not a substitute for review.

## Controlled live-validation procedure (not authorized or currently enabled)

Live validation remains disabled. Before a separate change can enable it:

1. Re-review current candidate-facing terms for each exact ATS/employer host; keep unresolved hosts blocked. Do not automate LinkedIn, CAPTCHA, MFA, login/access controls, or any prohibited workflow.
2. Add an exact host and role to the user's authorization allowlist only after the user sets the site policy and explicitly authorizes live runs. Use an expiry no longer than the 14-day default and a daily cap no higher than 10.
3. Finish private profile onboarding, mark each fact verified, validate the canonical resume, and ensure every answer is AUTO or explicitly approved. Human-only answers stop the application.
4. First exercise the local Greenhouse, Lever and Ashby fixtures and all crash/duplicate/ambiguous-outcome tests. Review an application plan and backup restore before any live attempt.
5. For any authorized test, use `--live` and the required interactive typed confirmation. Observe the form and confirmation; click alone is not success. Keep the application `PENDING_VERIFICATION` without L1/L2 evidence. Stop immediately on CAPTCHA, login, unexpected form, policy change, or uncertain result.
6. Verify the private ledger, evidence and daily report; confirm no private record entered Git or logs. Disable authorization and rotate the authorization file after the controlled window.

This procedure is documentation only. It does not enable a live worker, approve any platform, authorize an application, or deploy the service.
