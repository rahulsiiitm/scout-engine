"""Render the jobs table as Markdown pages under jobs/."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .europe import EU, NEARBY, NEW_YORK, SINGAPORE, SYDNEY, Row, classify
from .models import Opportunity

IST = ZoneInfo("Asia/Kolkata")
PAGE_LIMIT = 300
NEW_WITHIN = timedelta(hours=36)
STUDENT_LEVELS = ("Internship", "Working student", "Thesis")
REGIONS = ((EU, "europe", "European Union, including Germany"), (NEW_YORK, "new-york", "New York"),
           (SINGAPORE, "singapore", "Singapore"), (SYDNEY, "sydney", "Sydney"),
           (NEARBY, "nearby", "UK, Switzerland, Norway, rest of Australia and worldwide remote"))
HEADER = ["| Role | Company | City | Type | Area | Visa | Language | Pay | First seen | Apply |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]


def _cell(value: str, limit: int = 90) -> str:
    """Job text is untrusted: keep it on one line and unable to form links, HTML or mentions."""
    text = " ".join(str(value).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    # Markdown characters first: the HTML entities added afterwards contain "#" and must stay unescaped.
    text = re.sub(r"([\\`*_\[\]|~#])", r"\\\1", text.replace("&", "\x00"))
    return text.replace("\x00", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("@", "&#64;")

def _link(url: str) -> str:
    parsed = urlsplit(url or "")
    if parsed.scheme != "https" or not parsed.netloc or re.search(r"\s", url):
        return "-"
    return f"[Apply]({url.replace('(', '%28').replace(')', '%29').replace('|', '%7C').replace('<', '%3C').replace('>', '%3E')})"


def _line(row: Row) -> str:
    item = row.opportunity
    seen = (item.first_seen_utc or "")[:10] or "-"
    return "| " + " | ".join([
        _cell(item.title), _cell(item.company, 40), _cell(row.place, 40), row.level, row.role, row.visa,
        row.language, _cell(row.pay, 40), seen, _link(item.application_url or item.canonical_url),
    ]) + " |"


def _newest_first(rows: list[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: ((r.opportunity.first_seen_utc or "")[:10], r.opportunity.posted_at_utc or "",
                                       r.opportunity.fit_score or 0.0), reverse=True)


def _section(title: str, rows: list[Row]) -> list[str]:
    lines = [f"## {title} ({len(rows)})", ""]
    if not rows:
        return lines + ["Nothing right now.", ""]
    lines += HEADER + [_line(row) for row in _newest_first(rows)[:PAGE_LIMIT]]
    if len(rows) > PAGE_LIMIT:
        lines += ["", f"_Showing the newest {PAGE_LIMIT} of {len(rows)}._"]
    return lines + [""]


def _is_new(row: Row, now: datetime) -> bool:
    value = row.opportunity.first_seen_utc
    if not value:
        return False
    try:
        seen = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    return now - seen <= NEW_WITHIN


def build_pages(opportunities: list[Opportunity], *, graduation_year: int | None = None,
                has_publications: bool = False, now: datetime | None = None,
                regions: list[str] | None = None) -> dict[str, str]:
    current = now or datetime.now(IST)
    chosen = [entry for entry in REGIONS if not regions or entry[0] in regions]
    if not chosen:
        raise ValueError(f"output.regions must name at least one of: {', '.join(r[0] for r in REGIONS)}")
    rows = [row for item in opportunities
            if (row := classify(item, graduation_year=graduation_year, has_publications=has_publications, now=current))]
    rows = [r for r in rows if r.region in {entry[0] for entry in chosen}]
    updated = current.astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
    pages: dict[str, str] = {}
    fresh = [r for r in rows if r.level != "Not stated" and _is_new(r, current)]
    pages["new.md"] = "\n".join(
        ["# New jobs and internships", "", f"Updated {updated}. [All regions](README.md)", "",
         "Internships, thesis, working-student, graduate and junior roles first seen in the last 36 hours.", ""]
        + [line for region, _, name in chosen for line in _section(name, [r for r in fresh if r.region == region])])
    index = ["# Jobs and internships", "", f"AI, software and robotics roles. Updated {updated} by the scan.", "",
             f"**[New in the last 36 hours: {len(fresh)}](new.md)**", "",
             "| Region | Internships, thesis, working student | Graduate and junior | Level not stated |",
             "| --- | ---: | ---: | ---: |"]
    for region, slug, name in chosen:
        local = [r for r in rows if r.region == region]
        students = [r for r in local if r.level in STUDENT_LEVELS]
        graduates = [r for r in local if r.level == "Graduate"]
        unstated = [r for r in local if r.level == "Not stated"]
        index.append(f"| [{name}]({slug}.md) | {len(students)} | {len(graduates)} | "
                     f"[{len(unstated)}]({slug}-level-not-stated.md) |")
        pages[f"{slug}.md"] = "\n".join([f"# {name}", "", f"Updated {updated}. [All regions](README.md)", ""]
                                        + _section("Internships, thesis and working student", students)
                                        + _section("Graduate and junior", graduates))
        pages[f"{slug}-level-not-stated.md"] = "\n".join(
            [f"# {name}: level not stated", "", f"Updated {updated}. [All regions](README.md)", "",
             "These postings name no seniority or years of experience. Check each before applying.", ""]
            + _section("Level not stated", unstated))
    index += ["", "## How to read the tags", "",
              "- **Visa:** `Sponsors` means the posting mentions visa support. `Not stated` means ask or check. "
              "Postings that rule out sponsorship are left out.",
              "- **Language:** `Not stated` is not a promise that English is enough.",
              "- **Working student** roles generally need you to be enrolled and able to work locally during term.",
              "- Tags are read automatically from the posting text and can be wrong. Confirm on the employer's page.", ""]
    pages["README.md"] = "\n".join(index)
    return pages


def write_pages(opportunities: list[Opportunity], directory: str | Path = "jobs", **options) -> dict[str, str]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    pages = build_pages(opportunities, **options)
    for name, content in pages.items():
        (target / name).write_text(content, encoding="utf-8", newline="\n")
    return pages
