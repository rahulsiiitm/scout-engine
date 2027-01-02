# Scout Engine V4 implementation plan

## Integration boundaries

- V3 remains the sole discovery, quality-gate and canonical opportunity system. V4 reads `data/opportunities.json`; it never writes that file.
- V4 application state belongs under `src/scout_engine/applications/` and a private `APPLICANT_DATA_DIR` (default outside the repository). Export only the minimal reconciliation ledger for V3 to merge independently.
- V4 intake requires current V3 schema v3, complete required fields, verified-open status and a fresh `last_verified_utc`. Doctor currently finds no usable record because the checked-in ledger is not freshly verified.
- SQLite WAL is the initial repository implementation; the repository boundary must keep the state machine independent from SQLite. Browser work uses Playwright Chromium; supported adapters are Greenhouse, Lever and Ashby in that order.
- Default run mode is DRY_RUN. Unknown hosts are blocked. No host is set to `auto_allowed`; platform terms review and user authorization remain prerequisites.
- Gmail is an optional Google API integration with only `gmail.readonly` and `gmail.compose` scopes; it fetches metadata and snippets, never full message bodies, and has no send method.
- Private candidate data, evidence, screenshots, OAuth credentials and application history must never enter the public repository. Logs and evidence must be redacted.

## V3 contract

`data/opportunities.json` is a version-3 object with an `opportunities` array. Opportunities use stable source-qualified IDs, canonical and optional application URLs, employer/title/type, eligibility and compensation evidence, source status, `last_verified_utc`, fit/confidence/priority, provenance, decision and lifecycle stage. V3 stage transitions and scoring are recorded in `V4_PROGRESS.md`. V3 scoring is unchanged. The V4 doctor is read-only and rejects incomplete, stale or not-confirmed-open records.

## Reference repository review (read-only checkouts under `/tmp/reference/`)

| Repository | Snapshot commit | License | Network / telemetry | CAPTCHA and confirmation | Patterns to adopt / avoid |
|---|---|---|---|---|---|
| [vaibhavarora14/job-application-agent](https://github.com/vaibhavarora14/job-application-agent) | `2dc951212d05a1fe90226faaed20ba5c3119f54c` | MIT | README documents optional analytics/community sharing, public source registry/dashboard and private cloud state; installation/runtime makes outbound calls to its service endpoints. Candidate data sharing is configurable, so it is not a zero-telemetry precedent. | Pauses for CAPTCHA, SSO/MFA and legal/sensitive questions. Distinguishes filled from submitted; records visible confirmation only. README says all sends require review approval. | Adopt one verified resume, duplicate checks, private local ledger, leases and confirmation-only records. Avoid optional telemetry/community sharing and external cloud state for this personal system. |
| [Pickle-Pixel/ApplyPilot](https://github.com/Pickle-Pixel/ApplyPilot) | `4a8d521f67f5139811c0a910ef37410f8e6d836a` | AGPL-3.0 | Outbound calls include configured LLM APIs, job sources and optional CAPTCHA-solving service. | Code advertises CAPTCHA solving through CapSolver; manual fallback exists. This conflicts with V4's hard no-bypass policy. | Do not adopt CAPTCHA solving or unattended broad scraping/submission. Code is not copied or linked. |
| [ibarrajo/ApplyPilot](https://github.com/ibarrajo/ApplyPilot) | `e77ec117fa5a9fdbbb1879ace8c780a2ca6378e5` | AGPL-3.0 | Adds Gmail OAuth/API, multiple LLM providers, job sources and CAPTCHA-solving service; each sends data to external providers. | Adds human handoff for login/CAPTCHA/unusual forms and Gmail tracking; CAPTCHA solver support remains present. | Adopt exception/handoff packets, ATS session persistence concepts, Q&A knowledge base and email correlation concepts. Never adopt solver, code or license linkage. |

The first URL resolves to a repository whose README identifies itself as “JobAppAgent: open-source AI job application agent”; no substitute repository was used. These observations are based on the checked-out snapshots above and README/code search, not a full audit of every dependency or runtime call.

## Risks and controls

- **Stale/invalid V3 data:** doctor fails closed; ingestion additionally validates every record.
- **Duplicate or ambiguous submissions:** database uniqueness, leases, immutable attempts, state writes before/after external actions, and no ambiguous retry.
- **False claims:** only verified facts and approved templates; generated factual claims must map to profile fact IDs. HUMAN_ONLY fields always stop for review.
- **Prompt injection:** job content is untrusted data; answer generation gets no tools and schema-constrained output; deterministic mappers run first.
- **Site policy and legal constraints:** unknown blocked, terms review documented, no automatic allowlist changes, no CAPTCHA/MFA/login/access-control bypass, no unauthorized LinkedIn automation.
- **Secrets and PII:** external encrypted private directory; scan logs, screenshots and repository; least-privilege Gmail read + draft scopes; no auto-send.
- **Operational drift:** SQLite backups, leases, bounded retry only for safe work, crash recovery to pending verification.
- **External integrations:** Gmail OAuth, LLM use, Docker hosting and live submission stay disabled until configured and/or explicitly authorized.

## Decisions

Defaults are captured in `V4_DECISIONS.md`. No production workflow schedule changes are planned. Docker/deployment files will be authored but no deployment will be made.

