from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET

import httpx

from .base import SourceAdapter, SourceError
from ..kind import infer_opportunity_kind
from ..models import Opportunity, OpportunityKind


def _strip_html(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(value or ""))).strip()


def parse_positions(document: str | bytes, company: str, account: str) -> list[Opportunity]:
    """Turn a Personio public XML job feed into opportunities."""
    root = ET.fromstring(document)
    if root.tag != "workzag-jobs":
        raise SourceError(f"unexpected Personio feed root: {root.tag}")
    source_key = f"personio:{account}"
    out: list[Opportunity] = []
    for position in root.findall("position"):
        identifier = (position.findtext("id") or "").strip()
        title = (position.findtext("name") or "").strip()
        if not identifier.isdigit() or not title:
            continue
        offices = [position.findtext("office")]
        offices += [node.text for node in position.findall("additionalOffices/office")]
        location = "; ".join(dict.fromkeys(x.strip() for x in offices if x and x.strip()))
        description = " ".join(
            _strip_html(f"{node.findtext('name') or ''} {node.findtext('value') or ''}")
            for node in position.findall("jobDescriptions/jobDescription")
        ).strip()
        employment = (position.findtext("employmentType") or "").strip()
        kind = infer_opportunity_kind(title, employment)
        if employment.lower() == "intern":
            kind = OpportunityKind.INTERNSHIP
        url = f"https://{account}.jobs.personio.de/job/{identifier}"
        out.append(
            Opportunity(
                id=f"{source_key}:{identifier}",
                company=company,
                title=title,
                kind=kind,
                source="personio",
                canonical_url=url,
                application_url=url,
                description=description,
                location=location,
                remote="remote" in location.lower(),
                employment_type_raw=employment or None,
                posted_at_utc=(position.findtext("createdAt") or "").strip() or None,
                source_status="open",
                extraction_method="official_feed",
                source_confidence=0.97,
                field_provenance={"title": "personio", "location": "personio", "description": "personio"},
                last_http_status=200,
                metadata={"raw_id": identifier, "source_key": source_key},
            )
        )
    return out


class PersonioAdapter(SourceAdapter):
    source_name = "personio"

    def __init__(self, company: str, account: str) -> None:
        if not re.fullmatch(r"[a-z0-9-]+", account):
            raise ValueError(f"invalid Personio account: {account}")
        self.company = company
        self.account = account

    @property
    def source_key(self) -> str:
        return f"personio:{self.account}"

    def fetch(self) -> list[Opportunity]:
        url = f"https://{self.account}.jobs.personio.de/xml"
        try:
            response = httpx.get(
                url,
                params={"language": "en"},
                timeout=30.0,
                headers={"User-Agent": "scout-engine/0.3 (+https://github.com/rahulsiiitm/scout-engine)"},
            )
            response.raise_for_status()
            return parse_positions(response.content, self.company, self.account)
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(f"failed to fetch {url}: {exc}") from exc
