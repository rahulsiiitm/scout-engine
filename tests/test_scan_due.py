import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scan_due", ROOT / "scripts" / "scan_due.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

NOW = datetime(2026, 12, 5, 5, 20, tzinfo=timezone.utc)  # 10:50 IST on 5 December


def _stats(tmp_path, stamp):
    path = tmp_path / "scan-stats.json"
    path.write_text(json.dumps({"generated_at": stamp}), encoding="utf-8")
    return path


@pytest.mark.parametrize("stamp,due", [
    ("2026-12-04T16:38:20+00:00", True),   # 22:08 IST yesterday
    ("2026-12-04T18:29:00+00:00", True),   # 23:59 IST yesterday
    ("2026-12-04T18:31:00+00:00", False),  # 00:01 IST today
    ("2026-12-05T02:20:00+00:00", False),
])
def test_one_timed_scan_per_indian_day(tmp_path, stamp, due):
    assert module.scan_due("schedule", _stats(tmp_path, stamp), NOW)[0] is due


def test_manual_runs_always_scan(tmp_path):
    assert module.scan_due("workflow_dispatch", _stats(tmp_path, "2026-12-05T02:20:00+00:00"), NOW)[0]


def test_missing_or_broken_record_still_scans(tmp_path):
    assert module.scan_due("schedule", tmp_path / "absent.json", NOW)[0]
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert module.scan_due("schedule", tmp_path / "bad.json", NOW)[0]


def test_every_working_step_waits_for_the_gate():
    workflow = yaml.safe_load((ROOT / ".github/workflows/scout-daily.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["maintain"]["steps"]
    assert steps[0]["with"]["ref"] == "main" and steps[1]["id"] == "gate"
    assert all(step.get("if") == "steps.gate.outputs.due == 'true'" for step in steps[2:])
    assert len(workflow[True]["schedule"]) == 4  # YAML reads the key `on` as true
