from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field


class Fact(BaseModel):
    value: str
    verified: bool = False


class ApprovedTemplate(BaseModel):
    question: str
    answer: str
    approved: bool = True


class CandidateProfile(BaseModel):
    version: int = 1
    facts: dict[str, Fact] = Field(default_factory=dict)
    canonical_resume: str | None = None
    resume_sha256: str | None = None
    resume_variants: dict[str, str] = Field(default_factory=dict)
    answer_templates: list[ApprovedTemplate] = Field(default_factory=list)


def _fernet() -> Fernet:
    key = os.getenv("SCOUT_APPLICANT_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("SCOUT_APPLICANT_ENCRYPTION_KEY is required; create a Fernet key and store it in your secret manager")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("SCOUT_APPLICANT_ENCRYPTION_KEY is not a valid Fernet key") from exc


class EncryptedProfileStore:
    def __init__(self, directory: str | Path | None = None):
        self.directory = Path(directory or os.getenv("APPLICANT_DATA_DIR", Path.home() / ".scout-applicant"))
        self.path = self.directory / "profile.json.fernet"

    def save(self, profile: CandidateProfile) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(_fernet().encrypt(profile.model_dump_json().encode("utf-8")))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def load(self) -> CandidateProfile:
        try:
            data = _fernet().decrypt(self.path.read_bytes())
        except FileNotFoundError as exc:
            raise RuntimeError("profile is not initialized; run scout-applicant profile init") from exc
        except InvalidToken as exc:
            raise RuntimeError("profile cannot be decrypted; check the encryption key") from exc
        return CandidateProfile.model_validate_json(data)


def extract_resume_draft(path: str | Path) -> CandidateProfile:
    from pypdf import PdfReader

    resume = Path(path).expanduser().resolve(strict=True)
    if resume.suffix.lower() != ".pdf":
        raise ValueError("canonical resume must be a PDF")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(resume)).pages)
    values: dict[str, Fact] = {}
    email = re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", text, re.I)
    phone = re.search(r"(?<!\w)(?:\+?\d[\d ()-]{8,}\d)(?!\w)", text)
    if email:
        values["email"] = Fact(value=email.group(0))
    if phone:
        values["phone"] = Fact(value=phone.group(0).strip())
    for url in re.findall(r"https?://[^\s|)>]+", text, re.I):
        low = url.lower()
        field = "github" if "github.com" in low else ("linkedin" if "linkedin.com" in low else "portfolio")
        values[field] = Fact(value=url.rstrip(".,;"))
    years = re.findall(r"\b20(?:2[4-9]|3\d)\b", text)
    if years:
        values["graduation_year"] = Fact(value=years[0])
    # Name and education remain deliberately unset unless the user enters them.
    return CandidateProfile(facts=values, canonical_resume=str(resume), resume_sha256=hashlib.sha256(resume.read_bytes()).hexdigest())


def verify_fact(profile: CandidateProfile, field: str, value: str) -> CandidateProfile:
    if not value.strip():
        raise ValueError("verified fact cannot be empty")
    profile.facts[field] = Fact(value=value.strip(), verified=True)
    return profile


def select_resume(profile: CandidateProfile, path: str | Path, *, role: str | None = None) -> CandidateProfile:
    candidate = Path(path).expanduser().resolve(strict=True)
    if candidate.suffix.lower() != ".pdf":
        raise ValueError("resume variants must be PDF files")
    if role:
        profile.resume_variants[role] = str(candidate)
    else:
        profile.canonical_resume = str(candidate)
        profile.resume_sha256 = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return profile
