from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from .models import Opportunity


@lru_cache(maxsize=200_000)
def normalize_text(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", " ", value.lower())
    return " ".join(value.split())


@lru_cache(maxsize=200_000)
def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower() or "https", host, path, "", ""))


@lru_cache(maxsize=200_000)
def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _distinct_postings(a: Opportunity, b: Opportunity) -> bool:
    """One board listing two ids in two places means two openings, not one."""
    key_a, key_b = a.metadata.get("source_key"), b.metadata.get("source_key")
    if not key_a or key_a != key_b or a.source == "career_page":
        return False
    place_a, place_b = normalize_text(a.location or ""), normalize_text(b.location or "")
    return bool(place_a and place_b) and place_a != place_b


def duplicate_similarity(a: Opportunity, b: Opportunity, *, floor: float = 0.0) -> float:
    if a.id == b.id:
        return 1.0
    if canonicalize_url(a.canonical_url) == canonicalize_url(b.canonical_url):
        return 1.0

    if _distinct_postings(a, b):
        return 0.0

    company = _ratio(normalize_text(a.company), normalize_text(b.company))
    # Title and location add at most 0.55, so a weak company match can never reach a useful score.
    if company < floor:
        return 0.0
    title = _ratio(normalize_text(a.title), normalize_text(b.title))
    location = _ratio(
        normalize_text(a.location or ""),
        normalize_text(b.location or ""),
    ) if (a.location or b.location) else 1.0

    return round(company * 0.45 + title * 0.45 + location * 0.10, 4)


def find_duplicate(
    candidate: Opportunity,
    existing: list[Opportunity],
    threshold: float = 0.86,
) -> Opportunity | None:
    best: tuple[float, Opportunity] | None = None
    floor = max(0.0, (threshold - 0.55) / 0.45 - 0.001)
    for item in existing:
        score = duplicate_similarity(candidate, item, floor=floor)
        if score >= threshold and (best is None or score > best[0]):
            best = (score, item)
    return best[1] if best else None
