# Contributing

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

## Change the code
```bash
python -m pip install -e ".[dev]"
pytest
```
Add a test with any change to filtering or tagging.

## Rules
- One change per pull request.
- Never edit `data/`, `jobs/`, `daily/`, `weekly/` or `run-log.md`; the scan bot writes them.
- Do not open pull requests that "resolve" a job posting. Jobs are not tasks.
- Only public pages and APIs. No logins, CAPTCHA bypassing or ignoring `robots.txt`.
