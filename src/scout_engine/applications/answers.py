from __future__ import annotations

import re
from dataclasses import dataclass

from .profile import CandidateProfile


HUMAN_ONLY_PATTERNS = (
    r"sponsor|visa|work authorization|authorized to work|work permit|immigration",
    r"legal|attest|certif|criminal|convict|disabilit|medical|salary expectation|expected salary",
    r"race|ethnic|gender|veteran|sexual orientation|self.identif|equal employment|eeo",
)
AUTO_FIELD_HINTS = {
    "email": ("email",), "phone": ("phone", "mobile"), "name": ("full name", "first name", "last name", "name"),
    "graduation_year": ("graduation year", "when do you graduate", "expected graduation"),
    "degree": ("degree", "education"), "school": ("school", "university", "college"),
    "github": ("github",), "linkedin": ("linkedin",), "portfolio": ("portfolio", "website"),
}


@dataclass(frozen=True)
class Answer:
    classification: str
    value: str | None
    fact_ids: tuple[str, ...] = ()
    reason: str | None = None


def resolve_answer(question: str, profile: CandidateProfile, options: list[str] | None = None) -> Answer:
    text = re.sub(r"\s+", " ", question).strip().lower()
    if any(re.search(pattern, text) for pattern in HUMAN_ONLY_PATTERNS[2:]):
        decline = next((option for option in options or [] if re.search(r"decline to self.identify|prefer not to say|do not wish to disclose", option, re.I)), None)
        if decline:
            return Answer("AUTO", decline)
        return Answer("HUMAN_ONLY", None, reason="demographic_question_without_decline_option")
    if any(re.search(pattern, text) for pattern in HUMAN_ONLY_PATTERNS):
        return Answer("HUMAN_ONLY", None, reason="sensitive_or_legal_question")
    for template in profile.answer_templates:
        if template.approved and re.sub(r"\s+", " ", template.question).strip().lower() == text:
            return Answer("APPROVED_TEMPLATE", template.answer)
    for fact_id, hints in AUTO_FIELD_HINTS.items():
        if any(hint in text for hint in hints):
            fact = profile.facts.get(fact_id)
            if fact and fact.verified:
                return Answer("AUTO", fact.value, (fact_id,))
            return Answer("HUMAN_ONLY", None, reason="fact_missing_or_unverified")
    return Answer("HUMAN_ONLY", None, reason="unrecognized_question")


def check_claims(claims: list[dict], profile: CandidateProfile) -> tuple[bool, list[str]]:
    """Require each factual claim in structured generation output to cite verified fact IDs."""
    errors: list[str] = []
    if not claims:
        return False, ["no_claims_provided"]
    for index, claim in enumerate(claims):
        text = str(claim.get("text") or "").strip()
        facts = claim.get("fact_ids")
        if not text or not isinstance(facts, list) or not facts:
            errors.append(f"claim_{index}_missing_text_or_fact_ids")
            continue
        for fact_id in facts:
            fact = profile.facts.get(str(fact_id))
            if not fact or not fact.verified:
                errors.append(f"claim_{index}_unverified_fact:{fact_id}")
    return not errors, errors
