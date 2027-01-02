<p align="center">
  <img src="assets/a_wide_cinematic_digital_banner_header_scene_with.png" alt="Scout Engine banner" width="100%" />
</p>

<h1 align="center">Scout Engine 🛰️</h1>

<p align="center"><strong>A free, self-updating table of AI, software and robotics jobs and internships.</strong></p>

<p align="center">
  <a href="https://github.com/rahulsiiitm/scout-engine/actions/workflows/tests.yml"><img src="https://github.com/rahulsiiitm/scout-engine/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="https://github.com/rahulsiiitm/scout-engine/actions/workflows/scout-daily.yml"><img src="https://github.com/rahulsiiitm/scout-engine/actions/workflows/scout-daily.yml/badge.svg?branch=main" alt="Daily scan"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-blue" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="MIT licence"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="Pull requests welcome"></a>
</p>

<p align="center">
  <a href="jobs/README.md"><strong>Browse the jobs</strong></a> ·
  <a href="jobs/best.md">Best matches</a> ·
  <a href="jobs/new.md">New today</a> ·
  <a href="#run-your-own-copy">Run your own</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

---

Scout reads public company job boards once a day with GitHub Actions, drops roles that do not fit an early-career
candidate, tags what is left, and commits the result to the repository. There is no server and no database, and your
computer can be off.

## Contents
- [Features](#features)
- [How it works](#how-it-works)
- [Run your own copy](#run-your-own-copy)
- [Configuration](#configuration)
- [Local development](#local-development)
- [Project layout](#project-layout)
- [V4 applicant tool (dry-run)](#v4-applicant-tool-dry-run)
- [Known limits](#known-limits)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

## Features

| | |
| --- | --- |
| **Regions** | EU (including Germany), New York, Singapore, Sydney, plus UK, Switzerland, Norway, the rest of Australia and worldwide remote |
| **Roles** | AI/ML, software and robotics; internships, thesis, working-student, graduate and junior |
| **Tags** | Visa sponsorship, required language, level and pay, read from the posting text |
| **Ranking** | A 0–10 fit score from your profile, and a best-matches page with Germany first |
| **Sources** | About 150 company boards (Greenhouse, Lever, Ashby, SmartRecruiters, Personio, Workable) and a career-page crawler that obeys `robots.txt` |
| **History** | Deduplication, careful closure detection, and archiving of long-closed postings |
| **Safety** | Refuses unsafe data writes, and fails the run when a working source stops |

## How it works

```mermaid
flowchart LR
    A[Company job boards<br/>and career pages] --> B[Normalise<br/>and enrich]
    B --> C[Filter and<br/>deduplicate]
    C --> D[(data/opportunities.json)]
    D --> E[jobs/ tables]
    D --> F[Health checks<br/>and reports]
```

A source that fails is never treated as evidence that its jobs closed. A posting is inferred closed only after two
successful scans without it. A role that no scan has seen for 14 days leaves the tables, but stays open in the data.

## Run your own copy

You need a GitHub account, and Python 3.11 or newer for the one-time reset.

1. **Fork** this repository.
2. **Start empty**, so you do not inherit someone else's job history:
   ```bash
   git clone https://github.com/YOUR-NAME/scout-engine.git
   cd scout-engine
   python -m pip install -e .
   scout-engine reset --yes
   git add -A
   git commit -m "start a fresh copy"
   git push
   ```
3. **Add your profile.** Copy `config/profile.yaml`, fill it in, and save the whole text as a repository secret named
   `SCOUT_PROFILE` (Settings → Secrets and variables → Actions). Do not commit personal details to a public fork.
4. **Enable Actions** in your fork's Actions tab, enable `scout-daily`, and press **Run workflow** once.
5. Put your own GitHub name in `.github/CODEOWNERS`.

Your jobs appear under `jobs/`.

### When the scan runs
GitHub's timer can be hours late or skip a run, so the workflow has four chances a day: **05:17, 07:37, 10:47 and
14:17 India time**. The first one that starts does the scan and the rest stop early. No exact time is guaranteed.
Runs you start by hand always scan.

## Configuration

| File | What you change there |
| --- | --- |
| `config/profile.yaml` or your private copy | Graduation year, skills, pay floor |
| `config/sources.yaml` → `output.regions` | Which region pages are built |
| `config/sources.yaml` → `matching` | Score thresholds, and whether roles with unknown pay are scored |
| `config/sources.yaml` → `maintenance` | When unseen roles leave the tables, archive age and log sizes |
| `config/boards.yaml` | Company job boards to read |
| `config/companies.yaml` | Career pages to crawl |
| `.github/workflows/scout-daily.yml` | When it runs |

The profile is taken from the first of these that exists: the `SCOUT_PROFILE` environment variable,
`config/profile.local.yaml` (ignored by Git), then `config/profile.yaml`.

## Local development

```bash
python -m pip install -e ".[dev]"
pytest
```

Add `".[browser]"` and run `python -m playwright install chromium` to use the browser fallback.

| Command | What it does |
| --- | --- |
| `scout-engine validate` | Checks the data file |
| `scout-engine scan` | Reads all sources and updates the data (uses the network, takes several minutes) |
| `scout-engine table` | Rebuilds the `jobs/` pages from the data |
| `scout-engine health` | Reports sources that stopped working or never returned a posting |
| `scout-engine daily` | The full daily sequence |
| `scout-engine reset --yes` | **Deletes** collected jobs and history in your copy |

`scan` and `daily` change files under `data/` and `jobs/`. Do not include those changes in a pull request.

## Project layout

```text
src/scout_engine/
├── sources/          one adapter per job-board system
├── crawl/            HTTP, robots.txt, sitemaps, JSON-LD, browser fallback
├── discovery/        company registry and job-system detection
├── enrich/           experience, eligibility, pay conversion
├── europe.py         region, role, level, visa and language tags
├── table.py          builds the jobs/ pages
├── policies.py       hard eligibility gates
├── runner.py         the daily scan
├── applications/     V4 applicant tool (dry-run)
├── maintenance.py    archiving and log trimming
└── source_health.py  broken-source detection
config/               profile, boards, companies, settings
data/, jobs/          written by the scan bot
tests/                test suite
```

More detail: [Architecture](docs/ARCHITECTURE.md), [Source intelligence](docs/SOURCE_INTELLIGENCE.md) and
[Scoring](SCORING.md).

## V4 applicant tool (dry-run)
`scout-applicant` reads `data/opportunities.json` and helps prepare and track applications. It does not submit them:
`run --live` always refuses, and its form adapters have only been run on local test pages. Keep its profile, database,
reports and backups in a private `APPLICANT_DATA_DIR` outside this repository. Start with `doctor`, then `ingest`,
`queue` and `report`.

See [V4 operations](docs/V4_OPERATIONS.md), [platform policy](docs/PLATFORM_POLICY.md) and
[V4 status](docs/V4_STATUS.md).

## Known limits
- **Tags can be wrong.** They come from text patterns. Always confirm on the employer's page.
- **"Not stated" is common**, for level, visa and language. It is not a promise either way.
- **Coverage is uneven.** Singapore and Sydney have few sources.
- **Some employers disallow crawling** in `robots.txt`. Scout respects that and records the failure.
- **The data file grows.** Archiving slows it, but a very large source list will need real storage.
- **Scout does not apply to jobs.** The [V4 applicant tool](#v4-applicant-tool-dry-run) only prepares and tracks. [Applying with Instinct](docs/INSTINCT.md) describes handing the list to a
  third-party assistant with your approval. That hand-off is untested.

## Roadmap
Good places to help:
- More company boards, especially in Singapore and Sydney
- Better detection of level, visa and language
- Marking jobs as applied or skipped so they leave the tables
- Fetching sources in parallel
- [Open issues](https://github.com/rahulsiiitm/scout-engine/issues)

## Privacy and responsible use
A public repository shows your job lists and any application states you record. Matching evidence is not saved unless
you set `output.store_evidence: true`. Scout reads only public pages and APIs: it does not log in, bypass CAPTCHAs or
get around access controls. Job postings belong to their publishers, and you are responsible for how you use them and
for following each site's terms.

## Contributing
Contributions are welcome, and adding a company is often a two-line change. Read
[CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). To report a security problem, see
[SECURITY.md](SECURITY.md).

**Job postings are not tasks.** Pull requests that try to "resolve" a job listing will be closed.

## Licence
[MIT](LICENSE). Created by [Rahul Sharma](https://github.com/rahulsiiitm).
