# V4 decisions

| Date | Decision | Reason |
|---|---|---|
| 2026-10-29 | Keep `data/opportunities.json` read-only for V4 and reject records unless schema v3, required identifiers/details exist, `source_status` is `open`, and `last_verified_utc` is within the configurable 48-hour default. | V3 remains the discovery authority; current data includes incomplete recovery records, unknown statuses and missing verification timestamps. Failing closed is required for safe ingestion. |
| 2026-10-29 | Keep Phase 0 doctor available both as `scout-applicant doctor` and `scout-engine applicant doctor` during the initial integration. | The existing package is deployed around `scout-engine`; the standalone name is the V4 contract. |
| 2026-10-29 | Use SQLite WAL, private external applicant data and dry-run default; no ATS is auto-allowed. | User-specified safe defaults. |
| 2026-10-29 | Keep Greenhouse, Lever and Ashby blocked in the checked-in site-policy registry. | Official reviewed pages contain automation restrictions or do not establish candidate permission. Local fixtures remain available; no host was marked `auto_allowed`. |
| 2026-10-29 | Use an in-container IST scheduler with 07:37 V3 discovery reference, 30-minute ingest delay, and 20:00 report time; keep deployment config DRY_RUN on a generic small VPS. | Uses requested timing and default low-cost target while avoiding an unapproved host choice or deployment. |
| 2026-10-29 | Add an optional Gmail sync slot at 19:30 IST, disabled by default; scheduled sync must use an existing encrypted token and never initiate interactive OAuth. | Supports the requested daily email tracking without prompting or opening an OAuth browser from a headless worker. |

