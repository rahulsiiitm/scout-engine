# Contributing to Scout Engine

Thanks for helping. Small, focused pull requests are the easiest to review.

## Ways to help
- Add a company job board
- Fix a wrong tag (level, visa, language, region)
- Improve an adapter or add support for another job system
- Improve the documentation

For a larger change, open an issue first so we can agree on the approach.

## Set up
```bash
git clone https://github.com/YOUR-NAME/scout-engine.git
cd scout-engine
python -m pip install -e ".[dev]"
pytest
```
Python 3.11 or newer.

## Add a company
Most contributions are one entry in `config/boards.yaml`. Find which system the company's careers page uses, check that
the public link lists jobs, then add the identifier under that section.

| Section | Public link to check | Field |
| --- | --- | --- |
| `greenhouse` | `https://boards-api.greenhouse.io/v1/boards/NAME/jobs` | `board` |
| `lever` | `https://api.lever.co/v0/postings/NAME?mode=json` (add `region: eu` for `api.eu.lever.co`) | `site` |
| `ashby` | `https://api.ashbyhq.com/posting-api/job-board/NAME` | `board` |
| `smartrecruiters` | `https://api.smartrecruiters.com/v1/companies/NAME/postings` | `identifier` |
| `personio` | `https://NAME.jobs.personio.de/xml` | `account` |
| `workable` | `https://www.workable.com/api/accounts/NAME` | `subdomain` |

```yaml
ashby:
  - company: "Example Robotics"
    board: example-robotics
```

Check that the board really belongs to that company: short names are often taken by someone else.

## Fix a tag
Tags live in `src/scout_engine/europe.py`. Add the posting text that was misread as a test case in
`tests/test_europe_table.py`, watch it fail, then fix the pattern. Quote only the sentence you need.

## Pull requests
1. Branch from `main`.
2. Make one change per pull request, with a test for any change in behaviour.
3. Run `pytest`.
4. Describe what changed and how you checked it.

The automated tests also run a live scan, so they take a few minutes.

## Rules
- **Never edit `data/`, `jobs/`, `daily/`, `weekly/` or `run-log.md`.** The scan bot writes them, and pull requests from
  forks that change them fail automatically.
- **Do not open pull requests that "resolve" a job posting.** Jobs are not tasks.
- No personal details, keys or tokens.
- Only public pages and APIs. No logins, CAPTCHA bypassing or ignoring `robots.txt`.
- No features that submit applications or send messages without the user's approval.
- You may use AI tools, but read, understand and test everything you submit. Unreviewed generated output will be closed.

## Licence
By contributing you agree that your work is released under the [MIT licence](LICENSE).
