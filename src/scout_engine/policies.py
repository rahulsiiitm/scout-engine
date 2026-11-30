from __future__ import annotations

from dataclasses import dataclass
import re
from datetime import datetime, timezone

from .models import Opportunity, OpportunityKind
from .time_utils import days_until


@dataclass(frozen=True, slots=True)
class GateResult:
    passed: bool
    reason: str | None = None


# Explicitly non-engineering titles can otherwise score highly when their
# descriptions mention AI, Python or other skills in a business context.
# Keep this deliberately narrow: technical titles are not excluded merely
# because they build systems used by legal/procurement teams.
_NON_ENGINEERING_TITLE = re.compile(
    r"\b(?:procurement|contract management|licens(?:e|ing)|intellectual property|"
    r"data annotation|content annotation|translator|translation|writer)\b",
    re.IGNORECASE,
)
_TECHNICAL_TITLE = re.compile(
    r"\b(?:engineer(?:ing)?|software|developer|technical|platform|"
    r"machine learning|ml|ai|backend|infrastructure|robotics|"
    r"data scientist|devops|computer vision)\b",
    re.IGNORECASE,
)


def role_alignment_gate(opportunity: Opportunity) -> GateResult:
    title = opportunity.title
    if _NON_ENGINEERING_TITLE.search(title) and not _TECHNICAL_TITLE.search(title):
        return GateResult(False, "title explicitly identifies a non-engineering career track")
    return GateResult(True)


def salary_gate(opportunity: Opportunity, minimum_lpa_exclusive: float = 10.0) -> GateResult:
    if opportunity.kind != OpportunityKind.FULL_TIME:
        return GateResult(True)
    comp = opportunity.compensation
    if comp is None or not comp.verified:
        return GateResult(False, "full-time compensation is missing or unverified")
    min_lpa = comp.min_lpa_inr
    if min_lpa is None:
        return GateResult(False, "full-time compensation cannot be verified in INR")
    if min_lpa <= minimum_lpa_exclusive:
        return GateResult(
            False,
            f"full-time compensation floor is {min_lpa:.2f} LPA; must be > {minimum_lpa_exclusive:.2f} LPA",
        )
    return GateResult(True)


def seniority_gate(opportunity: Opportunity, max_years_without_override: float = 2.0) -> GateResult:
    """
    Enforce a seniority threshold while allowing explicit new‑grad overrides.

    The gate blocks senior‑level titles regardless of any generic “new grad”
    language in the description, but permits the override when the description
    explicitly mentions “new grad” *and* the title itself signals an early‑career
    role (e.g. contains “new grad” or “early career”).  For non‑senior titles,
    any of the historic override tokens still grant a pass.
    """
    # 1️⃣  Senior‑level title check – always blocks if not an internship.
    if opportunity.kind != OpportunityKind.INTERNSHIP and re.search(
        r"\b(?:senior|sr\.?|staff|principal|director|head|vice president|vp)\b",
        opportunity.title,
        flags=re.IGNORECASE,
    ):
        return GateResult(False, "title explicitly identifies a senior-level role")

    # 2️⃣  Explicit new‑grad override: description must contain “new grad”.
    description = (opportunity.description or "").lower()
    title = (opportunity.title or "").lower()
    if "new grad" in description:
        # Allow if the title also signals a new‑grad / early‑career role.
        if "new grad" in title or "early career" in title:
            return GateResult(True)
        # For non‑senior titles we also allow a generic “new grad” mention.
        return GateResult(True)

    # 3️⃣  Historic generic override tokens (freshers, students, etc.).
    text = f"{opportunity.title} {opportunity.description}".lower()
    generic_override = any(
        token in text
        for token in (
            "new graduate",
            "freshers",
            "fresher",
            "0-2 years",
            "0–2 years",
            "students",
            "graduating",
        )
    )
    if generic_override:
        return GateResult(True)

    # 4️⃣  Experience‑based threshold.
    exp_min = opportunity.experience_min if opportunity.experience_min is not None else 0
    if exp_min > max_years_without_override:
        return GateResult(
            False,
            f"minimum experience is {exp_min:g} years with no new-grad override",
        )

    # 5️⃣  Default pass.
    return GateResult(True)


def graduation_gate(opportunity: Opportunity, candidate_graduation_year: int | None) -> GateResult:
    if candidate_graduation_year is None or not opportunity.graduation_years:
        return GateResult(True)
    if candidate_graduation_year not in opportunity.graduation_years:
        years = ", ".join(str(x) for x in opportunity.graduation_years)
        return GateResult(
            False,
            f"posting explicitly targets graduation year(s) {years}; candidate is {candidate_graduation_year}",
        )
    return GateResult(True)


def research_gate(opportunity: Opportunity, candidate_has_publications: bool = False) -> GateResult:
    # A PhD/doctoral title is explicit eligibility evidence even when upstream
    # JSON-LD does not populate the research-heavy/publication flags.
    if re.search(
        r"\b(?:ph\.?\s*d\.?|doctoral)\b",
        opportunity.title,
        flags=re.IGNORECASE,
    ):
        return GateResult(False, "role title explicitly targets PhD/doctoral candidates")
    if not opportunity.research_heavy and not opportunity.requires_publications:
        return GateResult(True)
    if opportunity.requires_publications and not candidate_has_publications:
        return GateResult(False, "role materially expects publications/research credentials")
    return GateResult(True)



def candidate_stage_gate(opportunity: Opportunity) -> GateResult:
    """Block only explicit posting text that rejects students/new graduates."""
    text = f"{opportunity.title}\n{opportunity.description}"
    patterns = (
        r"\b(?:new grads?|new graduates?|current students?)\b.{0,80}\b(?:auto[- ]?rejected|automatically rejected|not eligible|ineligible|not considered)\b",
        r"\b(?:not accepting|do not accept|not open to)\b.{0,80}\b(?:new grads?|new graduates?|current students?)\b",
    )
    if any(re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL) for pattern in patterns):
        return GateResult(False, "posting explicitly excludes new graduates/current students")
    return GateResult(True)


def deadline_gate(opportunity: Opportunity, now: datetime | None = None) -> GateResult:
    if not opportunity.deadline_utc:
        return GateResult(True)
    if days_until(opportunity.deadline_utc, now=now or datetime.now(timezone.utc)) < 0:
        return GateResult(False, "deadline has passed")
    return GateResult(True)


def apply_hard_gates(
    opportunity: Opportunity,
    *,
    minimum_lpa_exclusive: float = 10.0,
    candidate_has_publications: bool = False,
    max_years_without_override: float = 2.0,
    candidate_graduation_year: int | None = None,
    now: datetime | None = None,
) -> GateResult:
    gates = (
        role_alignment_gate(opportunity),
        candidate_stage_gate(opportunity),
        salary_gate(opportunity, minimum_lpa_exclusive),
        seniority_gate(opportunity, max_years_without_override),
        graduation_gate(opportunity, candidate_graduation_year),
        research_gate(opportunity, candidate_has_publications),
        deadline_gate(opportunity, now=now),
    )
    for result in gates:
        if not result.passed:
            return result
    return GateResult(True)
