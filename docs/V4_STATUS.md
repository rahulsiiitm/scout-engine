# Scout Engine V4 status

Updated 2026-10-29. Verification was local and fixture-based. No real employer was contacted, no email was sent, and no deployment occurred.

## Capability status

| Feature | Status | Evidence / limitation |
|---|---|---|
| V3 ledger doctor and ingestion | Implemented and tested | `tests/test_applicant_doctor.py`, intake tests; V3 suite passes. Checked-in data doctor fails globally because records are stale/incomplete/closed; intake is fail-closed. |
| SQLite WAL schema, migrations, state machine, queue, dedup and leases | Implemented and tested | `tests/test_applicant_phase1.py`, `tests/test_applicant_submission.py`; duplicate posting and worker race checks. |
| Profile encryption, fact verification, answer classes and claim checks | Implemented and tested | `tests/test_applicant_profile.py`, `tests/test_applicant_injection.py`; no real profile/resume was onboarded. |
| Greenhouse, Lever and Ashby deterministic form preparation | Implemented and tested | `tests/test_applicant_browser.py` local Chromium fixtures; form submission is not in adapters. Production hosts remain blocked. |
| Site policy, HTTPS/public-IP and assisted handoff | Implemented and tested | `tests/test_applicant_browser.py`; platform-specific permissions remain unresolved and no host is `auto_allowed`. |
| Submission ledger, confirmation levels, authorization primitives, recovery and V3 export | Implemented and tested | `tests/test_applicant_submission.py`, reconciliation tests; only a localhost fixture submission was exercised. |
| Production live submission CLI/worker | Stub / disabled | `run --live` always returns “live worker is not enabled”; no live integration was verified. |
| Gmail metadata sync, classification and correlation | Implemented and tested | `tests/test_applicant_gmail.py`; Google OAuth setup/client credentials/consent absent, so live sync is untested. No auto-send method. |
| Daily report, IST scheduler, health and encrypted backup/restore | Implemented and tested | `tests/test_applicant_ops.py`; `docker compose config` passes. Docker image build/runtime and restart behavior in a container are untested. |
| Scheduled Gmail sync | Implemented and tested; disabled by default | `tests/test_applicant_ops.py` verifies schedule order, no interactive OAuth, structured blocker and continued worker behavior. Requires user OAuth setup and explicit config enablement; live Gmail remains unverified. |
| Apply-now digest and manual marks | Implemented and tested | `tests/test_applicant_apply_now.py`; `scout-applicant apply-now` ranks un-applied queue jobs (deadline ≤3 days first, then score), excludes expired/skipped/applied/snoozed; `scout-applicant mark <id> applied|skipped|snoozed` stops reminders; scheduled daily at `apply_now_time` (08:30 IST). Smoke run on the checked-in ledger queued 0 jobs because intake gates rejected all 2,006 (mostly unverified pay, location, experience). |
| Manual-apply lane and intake re-check | Implemented and tested | `tests/test_applicant_manual_lane.py`; jobs failing auto gates are re-evaluated in a `manual` lane (any HTTPS host, unknown/unverified pay allowed and flagged, stated pay <=10 LPA rejected, V3 suppression accepted only when its reason is compensation). Both lanes now reject senior/non-engineering titles and treat `remote` as in-scope only for allowed or worldwide locations (previously any remote-flagged role bypassed location). Intake re-checks known jobs: SKIPPED->QUEUED (`requeued`), QUEUED->CANCELLED (`dropped`); in-progress jobs untouched. Submission authorization still re-evaluates the strict auto lane. On the 2026-10-29 ledger this yields 1 job (0 within 48h freshness): the binding constraint is upstream discovery coverage of India new-grad roles, not intake. |
| Assessment deadline extraction | Partial | Reports show an ISO deadline only when present in a matched message snippet; other date formats remain unknown. |
| LLM narrative answer and cover-letter provider | Not started | No provider interface or generation call has been implemented; deterministic facts/templates only. |
| Security pre-commit secret/PII scan | Implemented and tested | `scripts/precommit_scan.py`, `.pre-commit-config.yaml`; direct scan passed on staged Phase 8 files. Install locally with `pre-commit install`. Generic email/phone scanning skips fixture/test paths; secret patterns scan all staged text. |
| Docker/cloud deployment | Implemented and untested | Docker/Compose and local/VPS config authored, no host selected and no deployment made. |
| Windows isolated Python environment | Implemented and tested | `tzdata` supplies IANA zones; D: `.venv` installs base + dev extras and CLI. Its suite passes 145 tests with two browser tests skipped because the optional Playwright package is not installed there. Full 158-test suite passed with Playwright available in the host environment. |

## Platform matrix

| Platform / surface | Status | Reason |
|---|---|---|
| Greenhouse employer forms | Restricted | Adapter works only on local fixture. Reviewed agreement scope does not establish permission for employer-hosted forms; policy stays blocked. |
| Lever employer forms | Restricted | Adapter works only on local fixture. Candidate automation permission is unresolved; policy stays blocked. |
| Ashby employer forms | Restricted | Adapter works only on local fixture. Reviewed customer terms do not establish candidate permission; policy stays blocked. |
| Other recognized ATS/employer forms | Unsupported | Unknown hosts and fields are blocked or handed off. |
| LinkedIn | Unsupported | No automation implemented; unauthorized browser automation is prohibited by project policy. |
| Gmail | Experimental | Read-only metadata/snippet client and local correlation tests exist; OAuth consent and live API behavior unverified. |
| Local ATS fixtures | Supported | Greenhouse, Lever, Ashby patterns pass local Playwright tests; POST allowed only to loopback fixtures. |

## Limitations and blockers

- The current canonical V3 ledger contains many stale, closed, unknown-status or incomplete records; `doctor` is nonzero and only individually eligible rows can enter the queue.
- Platform terms do not support setting any ATS host to `auto_allowed`; only the user can change host policy after review.
- Profile encryption key, resume, Google OAuth client/consent and authorization file are user-held and were not supplied. No candidate PII was ingested.
- Live submissions are unavailable through the CLI even if a future authorization file is created. Explicit user authorization and a separate implementation/review are required before any live submission can occur.
- Browser fixtures cover common field mapping and a client-side multi-step case, not every ATS customization. Server-POST multi-step flows are handed off.
- Gmail correlation is conservative and snippet-based; ambiguous matches become exceptions. Assessment deadline parsing currently recognizes ISO `YYYY-MM-DD` only.
- Scheduler can run optional Gmail sync after an existing encrypted OAuth token is configured and explicitly enabled; it does not process or submit applications. Restart recovery changes inflight submissions to pending verification.
- SQLite is the only implemented backend. Docker configuration passes validation, but container build/runtime, host backup operations and deployment are unverified.
- No LLM narrative generation, recruiter email sending, interview scheduling, paid service integration, or live outcome has been implemented.

## Verification

- Phase 0 baseline: 106 passed.
- Current full suite: 159 tests passed, including V3 and browser fixtures, with host Playwright installed. The isolated D: `.venv` passes 146 tests and skips two Playwright cases because package-host downloads of the large optional browser wheel timed out. See `V4_PROGRESS.md` for details.
- `docker compose config` validates the Compose document; this is not an image build or a deployment test.
