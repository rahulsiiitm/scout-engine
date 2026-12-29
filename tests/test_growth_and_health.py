import json
from datetime import datetime, timezone

import pytest

from scout_engine.maintenance import append_to_archive, prune_reports, split_archivable, trim_lines
from scout_engine.models import Opportunity, OpportunityKind, Stage
from scout_engine.source_health import record_health, update_health
from scout_engine.state import OpportunityStore

NOW = datetime(2026, 12, 4, tzinfo=timezone.utc)


def _job(n, **extra):
    values = {"id": f"x:{n}", "company": "Acme", "title": "Engineer", "kind": OpportunityKind.FULL_TIME,
              "source": "x", "canonical_url": f"https://x.test/{n}", "source_status": "closed",
              "stage": Stage.EXPIRED, "last_seen_utc": "2026-10-01T00:00:00+00:00", "description": "d" * 1000}
    return Opportunity(**(values | extra))


def test_only_long_closed_untouched_records_are_archived():
    jobs = [_job(1), _job(2, stage=Stage.APPLIED), _job(3, source_status="open"), _job(4, issue_number=7),
            _job(5, last_seen_utc="2026-12-01T00:00:00+00:00"), _job(6, last_seen_utc=None),
            _job(7, stage=Stage.NOT_PURSUING)]
    keep, archive = split_archivable(jobs, older_than_days=30, now=NOW)
    assert [j.id for j in archive] == ["x:1"]
    assert len(keep) == 6


def test_archived_records_are_written_shortened(tmp_path):
    path = append_to_archive([_job(1)], tmp_path, now=NOW)
    append_to_archive([_job(2)], tmp_path, now=NOW)
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert path.name == "2026-12.jsonl"
    assert [r["id"] for r in records] == ["x:1", "x:2"] and len(records[0]["description"]) == 400


def test_ledger_may_shrink_only_by_the_archived_records(tmp_path):
    store = OpportunityStore(tmp_path / "opportunities.json")
    store.save([_job(1), _job(2), _job(3)])
    with pytest.raises(RuntimeError, match="refusing to shrink"):
        store.save([_job(1)], archived_ids={"x:2"})
    store.save([_job(1), _job(3)], archived_ids={"x:2"})
    assert [j.id for j in store.load()] == ["x:1", "x:3"]


def test_corrupt_ledger_says_how_to_recover(tmp_path):
    path = tmp_path / "opportunities.json"
    path.write_text('{"version": 3, "opportunities": []}\n[1]\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="not valid JSON .*git log"):
        OpportunityStore(path).load()


def test_duplicate_ids_are_never_saved(tmp_path):
    with pytest.raises(RuntimeError, match="duplicate"):
        OpportunityStore(tmp_path / "o.json").save([_job(1), _job(1)])


def test_logs_keep_header_and_newest_whole_entries(tmp_path):
    log = tmp_path / "run-log.md"
    log.write_text("# Log\n\n| T | R |\n| --- | --- |\n| 1 | a |\n| 2 | b\nmore |\n| 3 | c |\n", encoding="utf-8")
    assert trim_lines(log, keep=2, header_until="| ---") == 1
    assert log.read_text(encoding="utf-8") == "# Log\n\n| T | R |\n| --- | --- |\n| 2 | b\nmore |\n| 3 | c |\n"


def test_source_that_stops_working_alerts_once(tmp_path):
    path = tmp_path / "health.json"
    others = {f"ok:{i}": 10 for i in range(8)}
    record_health(others | {"a": 40, "b": None}, path)
    assert record_health(others | {"a": 0, "b": None}, path)["alerts"] == []
    third = record_health(others | {"a": None, "b": None}, path)
    assert third["broken"] == ["a"] and len(third["alerts"]) == 1
    fourth = record_health(others | {"a": 0, "b": None}, path)
    assert fourth["broken"] == ["a"] and fourth["alerts"] == []
    assert record_health(others | {"a": 12, "b": None}, path)["broken"] == []


def test_mass_failure_alerts_immediately():
    alerts = update_health({}, {"a": None, "b": None, "c": 3})["alerts"]
    assert alerts == ["2 of 3 sources failed in this run"]


def test_only_newest_reports_are_kept(tmp_path):
    for day in (1, 2, 3):
        (tmp_path / f"2026-12-0{day}.md").write_text("x", encoding="utf-8")
    assert prune_reports(tmp_path, keep=2) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-12-02.md", "2026-12-03.md"]
