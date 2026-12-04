import json

from scout_engine.config import load_profile
from scout_engine.reset import reset_instance
from scout_engine.state import OpportunityStore
from scout_engine.table import build_pages


def test_private_profile_wins_over_the_example(tmp_path, monkeypatch):
    monkeypatch.delenv("SCOUT_PROFILE", raising=False)
    (tmp_path / "profile.yaml").write_text("candidate: {graduation_year: null}\n", encoding="utf-8")
    path = tmp_path / "profile.yaml"
    assert load_profile(path)["candidate"]["graduation_year"] is None
    (tmp_path / "profile.local.yaml").write_text("candidate: {graduation_year: 2028}\n", encoding="utf-8")
    assert load_profile(path)["candidate"]["graduation_year"] == 2028
    monkeypatch.setenv("SCOUT_PROFILE", "candidate:\n  graduation_year: 2029\n")
    assert load_profile(path)["candidate"]["graduation_year"] == 2029


def test_reset_leaves_an_empty_working_copy(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "sources.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "data" / "archive").mkdir(parents=True)
    (tmp_path / "data" / "archive" / "2026-12.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "data" / "opportunities.json").write_text(json.dumps({"version": 3, "opportunities": [{}]}), encoding="utf-8")
    reset_instance(tmp_path)
    assert OpportunityStore(tmp_path / "data" / "opportunities.json").load() == []
    assert not (tmp_path / "data" / "archive" / "2026-12.jsonl").exists()


def test_only_chosen_regions_get_pages():
    pages = build_pages([], regions=["singapore"])
    assert "singapore.md" in pages and "europe.md" not in pages
