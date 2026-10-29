import pytest
from cryptography.fernet import Fernet

from scout_engine.applications.answers import check_claims, resolve_answer
from scout_engine.applications.profile import (
    ApprovedTemplate, CandidateProfile, EncryptedProfileStore, Fact, select_resume, verify_fact,
)


def test_profile_fields_must_be_verified_before_auto_answer():
    profile = CandidateProfile(facts={"email": Fact(value="candidate@example.com")})
    answer = resolve_answer("What is your email address?", profile)
    assert (answer.classification, answer.reason) == ("HUMAN_ONLY", "fact_missing_or_unverified")
    verify_fact(profile, "email", "candidate@example.com")
    answer = resolve_answer("What is your email address?", profile)
    assert (answer.classification, answer.value, answer.fact_ids) == ("AUTO", "candidate@example.com", ("email",))


def test_sensitive_unknown_questions_are_always_human_only():
    profile = CandidateProfile(facts={"work_authorization": Fact(value="yes", verified=True)})
    answer = resolve_answer("Will you now or in the future require visa sponsorship?", profile)
    assert answer.classification == "HUMAN_ONLY"


def test_approved_templates_match_exact_question_only():
    profile = CandidateProfile()
    profile.answer_templates.append(ApprovedTemplate(question="Why this company?", answer="An answer I approved."))
    assert resolve_answer("Why this company?", profile).classification == "APPROVED_TEMPLATE"
    assert resolve_answer("Why this company and role?", profile).classification == "HUMAN_ONLY"


def test_demographic_decline_is_used_only_when_option_is_present():
    profile = CandidateProfile()
    no_choice = resolve_answer("What is your gender?", profile)
    with_choice = resolve_answer("What is your gender?", profile, ["Female", "Male", "Decline to self-identify"])
    assert no_choice.classification == "HUMAN_ONLY"
    assert (with_choice.classification, with_choice.value) == ("AUTO", "Decline to self-identify")


def test_claim_check_requires_verified_fact_ids():
    profile = CandidateProfile(facts={"email": Fact(value="candidate@example.com", verified=True),
                                      "school": Fact(value="IIIT", verified=False)})
    assert check_claims([{"text": "I studied here", "fact_ids": ["email"]}], profile) == (True, [])
    valid, errors = check_claims([{"text": "I attended IIIT", "fact_ids": ["school"]}], profile)
    assert valid is False
    assert "claim_0_unverified_fact:school" in errors


def test_profile_encryption_and_wrong_key_handling(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_APPLICANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    store = EncryptedProfileStore(tmp_path)
    profile = CandidateProfile(facts={"email": Fact(value="private@example.com", verified=True)})
    store.save(profile)
    raw = store.path.read_bytes()
    assert b"private@example.com" not in raw
    assert store.load().facts["email"].value == "private@example.com"
    monkeypatch.setenv("SCOUT_APPLICANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(RuntimeError, match="cannot be decrypted"):
        store.load()


def test_resume_variant_must_be_a_pdf(tmp_path):
    file = tmp_path / "resume.txt"
    file.write_text("not a resume")
    with pytest.raises(ValueError, match="must be PDF"):
        select_resume(CandidateProfile(), file)
