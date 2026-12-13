from dataclasses import replace

import pytest

from scout_engine import runner
from scout_engine.cli import cmd_health
from scout_engine.engine import EngineConfig, evaluate
from scout_engine.europe import in_germany, location_matches
from scout_engine.models import Compensation, Decision, Opportunity, OpportunityKind, Stage
from scout_engine.policies import salary_gate
from scout_engine.scoring import fit_score
from scout_engine.table import build_pages

PROFILE = {"skills": {"strong": ["python", "pytorch"]}, "roles": {"primary": ["ml_engineer", "sde"]},
           "locations": {"preferred": ["Europe", "Remote"]}}
RELAXED = EngineConfig(require_verified_compensation=False)


def _job(identifier="1", title="Junior Machine Learning Engineer", location="Berlin, Germany", **extra):
    values = {"id": f"ashby:acme:{identifier}", "company": "Acme", "title": title, "kind": OpportunityKind.FULL_TIME,
              "source": "ashby", "canonical_url": f"https://jobs.example.com/{identifier}", "location": location,
              "description": "Python and PyTorch.", "source_status": "open", "source_confidence": 0.98,
              "first_seen_utc": "2026-12-04T00:00:00+00:00"}
    return Opportunity(**(values | extra))


def _inr(amount):
    return Compensation(currency="INR", min_annual=amount, verified=True)


def test_unknown_pay_is_rejected_only_when_verified_pay_is_required():
    assert not salary_gate(_job(), 10).passed
    assert salary_gate(_job(), 10, require_verified=False).passed


def test_pay_that_cannot_be_converted_counts_as_unknown():
    unconverted = _job(compensation=Compensation(currency="EUR", min_annual=60_000, verified=True))
    assert not salary_gate(unconverted, 10).passed
    assert salary_gate(unconverted, 10, require_verified=False).passed


def test_pay_known_to_be_too_low_is_always_rejected():
    assert not salary_gate(_job(compensation=_inr(800_000)), 10, require_verified=False).passed


def test_table_role_without_pay_is_scored_and_surfaced():
    job = _job()
    result = evaluate(job, profile=PROFILE, existing=[], config=runner._policy_for(job, RELAXED))
    assert (result.decision, result.fit_score is not None) == (Decision.SURFACED, True)


@pytest.mark.parametrize("change", [{"location": "Austin, TX"}, {"title": "Marketing Manager"}])
def test_role_outside_the_tables_still_needs_verified_pay(change):
    job = _job(**change)
    assert runner._policy_for(job, RELAXED).require_verified_compensation
    assert runner._out_of_scope(job, RELAXED)


def test_role_missing_from_one_scan_is_not_rejected_for_unknown_pay():
    job = _job(source_status="possibly_closed", stage=Stage.QUALIFIED, decision=Decision.SURFACED)
    assert runner._revalidate_active_policy({job.id: job}, {}, RELAXED)[1] == 0
    assert job.decision == Decision.SURFACED


def test_strict_setting_is_left_alone():
    strict = replace(RELAXED, require_verified_compensation=True)
    assert runner._policy_for(_job(), strict) is strict


@pytest.mark.parametrize("location,wanted,expected", [
    ("Berlin, Germany", "Europe", True), ("Ulm, BW, de", "Germany", True), ("Munich", "Germany", True),
    ("Paris, France", "Germany", False), ("Paris, France", "Europe", True), ("NYC", "New York", True),
    ("Singapore, sg", "Singapore", True), ("York", "New York", False), ("San Francisco, CA", "Europe", False),
    ("London, UK", "Remote", False), (None, "Europe", False), ("Berlin", "", False),
])
def test_preferred_location(location, wanted, expected):
    assert location_matches(location, wanted) is expected


def test_preferred_region_raises_the_fit_score():
    assert fit_score(_job(), PROFILE) == fit_score(_job(location="Austin, TX"), PROFILE) + 0.5


def test_role_family_counts_when_no_exact_role_term_matches():
    german, other = _job(title="Praktikum KI"), _job(title="Praktikum Einkauf")
    assert fit_score(german, PROFILE) == fit_score(other, PROFILE) + 0.5


@pytest.mark.parametrize("location,expected", [
    ("Berlin", True), ("Paris; Munich", True), ("Walldorf, BW, de", True), ("Paris, France", False),
    ("Berlin, CT", False), ("Essen, be", False), (None, False),
])
def test_in_germany(location, expected):
    assert in_germany(location) is expected


def test_germany_has_its_own_page_and_stays_in_the_eu_page():
    pages = build_pages([_job("1", "AI Intern Berlin"), _job("2", "AI Intern Paris", "Paris, France")])
    assert "AI Intern Berlin" in pages["germany.md"] and "AI Intern Paris" not in pages["germany.md"]
    assert "AI Intern Berlin" in pages["europe.md"] and "AI Intern Paris" in pages["europe.md"]
    assert pages["README.md"].index("(germany.md)") < pages["README.md"].index("(europe.md)")


def test_best_page_puts_germany_first_and_orders_by_fit():
    page = build_pages([
        _job("1", "AI Intern Low", fit_score=5.0), _job("2", "AI Intern High", fit_score=8.0),
        _job("3", "AI Intern Paris", "Paris, France", fit_score=9.5), _job("4", "AI Intern Unscored"),
        _job("5", "AI Engineer Unstated", fit_score=9.9),
    ])["best.md"]
    assert page.index("AI Intern High") < page.index("AI Intern Low") < page.index("AI Intern Paris")
    assert "Unscored" not in page and "Unstated" not in page


def test_one_company_cannot_fill_the_best_page():
    jobs = [_job(str(n), f"AI Intern {n}", fit_score=9.0) for n in range(5)]
    page = build_pages(jobs + [_job("9", "AI Intern Other", company="Beta", fit_score=4.0)])["best.md"]
    assert page.count("| Acme |") == 3 and "AI Intern Other" in page


def test_roles_no_scan_has_seen_lately_leave_the_tables():
    jobs = [_job("1", "AI Intern Current", last_seen_utc="2026-12-13T00:00:00+00:00"),
            _job("2", "AI Intern Recent", last_seen_utc="2026-12-05T00:00:00+00:00"),
            _job("3", "AI Intern Forgotten", last_seen_utc="2026-11-20T00:00:00+00:00"),
            _job("4", "AI Intern Undated")]
    page = build_pages(jobs)["europe.md"]
    assert all(name in page for name in ("Current", "Recent", "Undated"))
    assert "Forgotten" not in page


def test_run_log_entry_stays_on_one_line(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner._append_run_log("greenhouse:acme", "404 Not Found\nFor more information | check")
    assert len((tmp_path / "run-log.md").read_text(encoding="utf-8").splitlines()) == 1


def test_health_lists_sources_that_never_returned_a_posting(monkeypatch, capsys):
    sources = {"career:acme.com": {"last_good_count": 0, "bad_runs": 0}, "ashby:ok": {"last_good_count": 4, "bad_runs": 0}}
    monkeypatch.setattr("scout_engine.cli.load_health", lambda: {"sources": sources, "broken": [], "alerts": []})
    assert cmd_health(None) == 0
    output = capsys.readouterr().out
    assert "never returned a posting: career:acme.com" in output and "ashby:ok" not in output
