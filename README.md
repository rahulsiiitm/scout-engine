<p align="center">
  <img src="assets/a_wide_cinematic_digital_banner_header_scene_with.png" alt="Scout Engine banner" width="100%" />
</p>

# Scout Engine 🛰️

**A free, self-updating table of AI, software and robotics jobs and internships.**

Every day GitHub Actions reads public company job boards, drops roles that do not fit, and writes the results back to
your repository. No server, and your computer can be off.

**[See the jobs](jobs/README.md)** · [New today](jobs/new.md)

## What you get
- Pages for the EU, New York, Singapore, Sydney and nearby places
- Tags for visa sponsorship, required language, level and pay, read automatically from each posting. Check them before applying.
- A new-jobs page covering the last 36 hours
- About 150 company job boards, plus a career-page crawler that obeys `robots.txt`

## Run your own copy
1. **Fork** this repository.
2. **Start empty.** Clone your fork, then:
   ```bash
   python -m pip install -e .
   scout-engine reset --yes
   git commit -am "start a fresh copy"
   git push
   ```
3. **Add your profile.** Copy `config/profile.yaml`, fill it in, and save the whole text as a repository secret named
   `SCOUT_PROFILE` (Settings → Secrets and variables → Actions). For local runs, save it as
   `config/profile.local.yaml` instead.
4. **Turn on Actions** in your fork's Actions tab, enable `scout-daily`, and press **Run workflow** once.
5. Replace the name in `.github/CODEOWNERS` with yours.

The scan then runs once a day. GitHub's timer can be hours late, so the workflow has four chances (05:17, 07:37, 10:47 and 14:17 India time); the first to start scans and the rest stop early. No exact time is guaranteed. Runs you start by hand always scan.

## Settings

| File | What you change there |
| --- | --- |
| `config/profile.yaml` (or your private copy) | Graduation year, skills, pay floor |
| `config/sources.yaml` → `output.regions` | Which region pages are built |
| `config/boards.yaml` | Companies to read |
| `config/companies.yaml` | Career pages to crawl |
| `.github/workflows/scout-daily.yml` | When it runs |

## Privacy
A public repository shows your job lists and any application states you record. Keep your profile in the secret or the
local file. Matching evidence is not saved unless you set `output.store_evidence: true`.

## Applying
Scout finds and lists jobs; it does not apply. [Applying with Instinct](docs/INSTINCT.md) describes handing the new-jobs
page to your own assistant with your approval. That hand-off is untested.

## When something breaks
A red run in the Actions tab means the scan failed, or a source that used to work has stopped. The run log says which.
If a bad change corrupts `data/opportunities.json`, restore the last good version with Git.

## How it works
```text
read boards → normalise → filter → remove duplicates → tag → save → build tables
```
Details: [Architecture](docs/ARCHITECTURE.md), [Source intelligence](docs/SOURCE_INTELLIGENCE.md),
[Scoring](SCORING.md). To help, read [Contributing](CONTRIBUTING.md).

## Licence
[MIT](LICENSE). Created by Rahul Sharma.
