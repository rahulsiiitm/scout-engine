# Scout Engine V4 progress

Updated: 2026-10-29

| Phase | Status | Done | In progress | Blockers | Exact next step |
|---|---|---|---|---|---|
| 0 Audit, V3 gate, plan | Complete | Audited required V3 files and workflows; baseline 106 tests passed; implemented read-only doctor; documented V3 schema and reference repo findings. | None | Canonical ledger contains records that doctor rejects, and must be refreshed before safe intake. | Begin Phase 1: SQLite repository, transitions, idempotent intake and pure eligibility. |
| 1 Persistence and intake | Complete | SQLite WAL repository and migrations for required ledger entities; explicit state graph; V3 intake and freshness, ATS host, location, graduation, experience and pay gates; ranked queue; doctor/ingest/queue/plan/status CLI. | None | Windows Application Control blocks launching the generated `scout-applicant.exe`; CLI is callable via the Python entrypoint. | Begin Phase 2: private encrypted profile, verified fields, answer classes, claim checks and resume selection. |
| 2 Profile and answers | Complete | Pydantic profile model, encrypted Fernet storage outside repo, PDF draft extractor, explicit per-field verification prompts, canonical/variant PDF validation, AUTO/APPROVED_TEMPLATE/HUMAN_ONLY routing, structured factual-claim checks. | None | Real profile onboarding remains unrun because the resume and encryption secret are user-held; no profile PII was collected or persisted. | Begin Phase 3: Playwright browser core and Greenhouse fixture in DRY_RUN. |
| 3 Browser and Greenhouse | Complete | Playwright Chromium core, HTTPS/public-host/site-policy navigation gate, deterministic Greenhouse field mapper, resume upload, browser validity check, CAPTCHA/login/unknown-field handoff packet; local fixture only. | None | Production Greenhouse/Lever/Ashby hosts are blocked by site policy; no live form was accessed. | Begin Phase 4: Lever/Ashby field adapters and multi-step fixture forms. |
| 4 Lever and Ashby | Complete | Deterministic Lever/Ashby field adapters and bounded client-side multi-step runner; all adapter paths are DRY_RUN and non-GET/HEAD browser requests are blocked. Three ATS patterns and handoff behavior pass local fixtures. | None | Multi-step forms requiring server POST are intentionally handed off; production ATS hosts remain blocked. | Begin Phase 5: submission records, confirmation levels, authorization, kill switch and reconciliation. |
| 5 Submission and authorization | Not started | — | — | Live submission requires future explicit authorization; keep dry-run only. | — |
| 6 Gmail | Not started | — | — | OAuth secrets and Gmail consent are intentionally not available. | — |
| 7 Reports and deployment | Not started | — | — | Deployment host is ASK; files can be authored with generic VPS defaults, deployment is prohibited. | — |
| 8 Security and release docs | Not started | — | — | — | — |

## Phase 0 baseline

- Repository: `rahulsiiitm/scout-engine`, branch `feature/scout-v4-autonomous-applicant`.
- Baseline command: `python -m pytest -q` — **106 passed** (one upstream AnyIO/pytest deprecation warning).
- V3 schema: top-level `version: 3`, `opportunities` array, optional recovery migration marker. Each opportunity serializes the `Opportunity` contract: stable `id`, employer/title/type/source and URLs; role/location/skills/experience/graduation; dates and compensation; open/closure evidence; provenance/scores; decision and lifecycle `stage`; metadata.
- Stable IDs are source-qualified IDs such as `greenhouse:<provider-id>`; canonical URLs are separately retained. V3 dedupe is source ID/canonical URL first, then fuzzy company/title matching (configured threshold 0.86).
- Lifecycle transitions are defined in `models.py`: discovered → qualified → reviewing/applied or terminal; applied → OA/interview/offer or terminal; OA → interview/offer or terminal; interview → offer or terminal; offer → offer_accepted or terminal. Terminal stages cannot transition onward.
- V3 fit is 0–10: technical overlap 0–4, required-skill evidence 0–2, seniority 0–2, logistics 0–1, target direction 0–1. Fit is separate from confidence and priority. Normal floor 6, high fit 8+, urgent-deadline floor 4.
- Current ledger has 2,006 records: 1,448 `open`, 487 `closed`, 47 `unknown`, 24 `possibly_closed`; 25 have missing required identity/detail values, and 47 lack `last_verified_utc`. In a local run the doctor found 1,323 individually eligible records and reports issues on other records; the overall health exit remains nonzero until every ledger record passes. The doctor is read-only. No V3 repair was justified by the passing suite.
- Phase 1 added a separate SQLite database with WAL mode and migrations. Intake is idempotent, writes only V3-qualified, fresh/open jobs meeting the configured default gates, and persists machine-readable rejection codes. State transition and duplicate requisition constraints are covered by fixture tests.
- Phase 1 verification: `python -m pytest -q` — **115 passed**; Typer command help was exercised with the Python entrypoint. No submission or external employer page was accessed.
- Phase 2 verification: `python -m pytest -q` — **122 passed**; encryption round-trip and wrong-key rejection, unverified-field blocking, sensitive-question routing, demographic decline-option behavior, template exact matching, and claim checks are covered. Profile and answer CLI help was exercised. No real PDF was onboarded.
- Phase 3 verification: `python -m pytest -q` — **129 passed**, including seven Chromium integration tests over local fixtures for field filling, resume upload, required-field validation, handoff, CAPTCHA interruption, URL/host/IP checks, and site-policy enforcement. No employer site was visited.
- Phase 4 verification: `python -m pytest -q` — **132 passed**, including Lever and Ashby fixtures and a two-step client-side form. Adapter calls remain DRY_RUN and there is no final-submit action. Server-POST multi-step workflows are handed off because non-GET/HEAD requests are blocked.

