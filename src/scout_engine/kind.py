from __future__ import annotations

import re

from .models import OpportunityKind


_INTERN_RE = re.compile(r"\b(?:intern|internship|internships)\b", re.IGNORECASE)
_CONTRACT_RE = re.compile(r"\b(?:contract|contractor|temporary)\b", re.IGNORECASE)


def infer_opportunity_kind(title: str, employment: str = "") -> OpportunityKind:
    """
    Infer the opportunity kind based on the job title and optional employment string.

    This implementation uses regular expressions that match whole words for
    internship‑related and contract‑related terms, avoiding false positives such
    as “International” or “Internal” where the substring “intern” appears as part
    of a larger word.
    """
    text = f"{title} {employment}"
    # Detect internships
    if _INTERN_RE.search(text):
        return OpportunityKind.INTERNSHIP
    # Detect contract / temporary roles
    if _CONTRACT_RE.search(text):
        return OpportunityKind.CONTRACT
    # Default to full‑time for all other cases
    return OpportunityKind.FULL_TIME
