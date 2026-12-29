from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Opportunity


_RECOVERY_MIGRATION = "recovery-2026-09-24.json"
# GitHub rejects files over 100 MB; stop well before a push would fail.
SIZE_WARNING_BYTES = 50_000_000
SIZE_LIMIT_BYTES = 95_000_000


def _read_ledger(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}: {exc.msg}). "
            f"Restore the last good version; see: git log -- {path.as_posix()}"
        ) from exc


def _record_id(item: dict[str, Any]) -> str:
    return str(item.get("id") or item.get("stable_id") or "")


def _merge_recovery(base_items: list[dict[str, Any]], recovery_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {_record_id(item): dict(item) for item in base_items if _record_id(item)}
    for recovery in recovery_items:
        identifier = _record_id(recovery)
        if not identifier:
            continue
        prior = by_id.get(identifier)
        if prior is None:
            by_id[identifier] = dict(recovery)
            continue

        merged = dict(prior)
        # Recovery snapshots are authoritative only for lifecycle/cockpit state.
        # Keep richer canonical job facts from the full V3 ledger.
        if "stage" in recovery:
            merged["stage"] = "not_pursuing" if recovery["stage"] == "historical" else recovery["stage"]
        if "issue" in recovery:
            merged["issue_number"] = recovery["issue"]
        if "issue_number" in recovery:
            merged["issue_number"] = recovery["issue_number"]
        if "reason" in recovery:
            merged["suppression_reason"] = recovery["reason"]
        if "suppression_reason" in recovery:
            merged["suppression_reason"] = recovery["suppression_reason"]
        if "decision" in recovery:
            merged["decision"] = recovery["decision"]

        stage = str(merged.get("stage") or "")
        if stage in {"qualified", "reviewing", "applied", "oa", "interview", "offer", "offer_accepted"}:
            merged["decision"] = "surfaced"
        elif stage == "expired":
            merged["decision"] = "expired"
        elif stage in {"not_pursuing", "rejected", "withdrawn", "closed"}:
            merged["decision"] = "suppressed"
        by_id[identifier] = merged
    return list(by_id.values())


def _merge_application_reconciliation(base_items: list[dict[str, Any]], reconciliation: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply only minimal records with explicit L1/L2 confirmation, idempotently."""
    by_id = {_record_id(item): dict(item) for item in base_items if _record_id(item)}
    for record in reconciliation.get("applications", []) if isinstance(reconciliation, dict) else []:
        if not isinstance(record, dict) or record.get("status") != "applied" or record.get("confirmation_level") not in {"L1", "L2"}:
            continue
        item = by_id.get(str(record.get("opportunity_id") or ""))
        if item is None:
            continue
        stage = str(item.get("stage") or "")
        if stage in {"qualified", "reviewing"}:
            item["stage"] = "applied"
            item["decision"] = "surfaced"
        metadata = dict(item.get("metadata") or {})
        metadata["application_confirmation_level"] = record["confirmation_level"]
        metadata["application_confirmed_utc"] = record.get("timestamp")
        item["metadata"] = metadata
        by_id[str(record["opportunity_id"])] = item
    return list(by_id.values())


class OpportunityStore:
    def __init__(self, path: str | Path = "data/opportunities.json") -> None:
        self.path = Path(path)
        self._applied_recovery_migrations: set[str] = set()

    def load(self) -> list[Opportunity]:
        if not self.path.exists():
            return []
        raw = _read_ledger(self.path)
        items = list(raw.get("opportunities", []))
        applied = set(raw.get("applied_recovery_migrations", []) or [])

        recovery_path = self.path.parent / _RECOVERY_MIGRATION
        if recovery_path.exists() and _RECOVERY_MIGRATION not in applied:
            recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
            items = _merge_recovery(items, list(recovery.get("opportunities", [])))
            applied.add(_RECOVERY_MIGRATION)

        reconciliation_path = self.path.parent / "applications-reconciliation.json"
        if reconciliation_path.exists():
            reconciliation = json.loads(reconciliation_path.read_text(encoding="utf-8"))
            items = _merge_application_reconciliation(items, reconciliation)

        self._applied_recovery_migrations = applied
        return [Opportunity.from_dict(item) for item in items]

    def save(self, opportunities: list[Opportunity], *, archived_ids: set[str] | None = None) -> None:
        """Write the ledger atomically. It may only lose records that are named in `archived_ids`."""
        ids = [o.id for o in opportunities]
        if len(ids) != len(set(ids)):
            raise RuntimeError("refusing to save a ledger with duplicate opportunity IDs")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing_markers: set[str] = set()
        if self.path.exists():
            existing = _read_ledger(self.path)
            previous = existing.get("opportunities", [])
            previous_count = len(previous)
            existing_markers = set(existing.get("applied_recovery_migrations", []) or [])
            allowed = archived_ids or set()
            unexplained = {_record_id(item) for item in previous} - set(ids) - allowed
            if previous_count and len(opportunities) < previous_count and (not allowed or unexplained):
                raise RuntimeError(
                    f"refusing to shrink canonical opportunity ledger from {previous_count} to {len(opportunities)} records"
                )

        payload: dict[str, Any] = {
            "version": 3,
            "opportunities": [o.to_dict() for o in sorted(opportunities, key=lambda x: x.id)],
        }
        markers = sorted(existing_markers | self._applied_recovery_migrations)
        if markers:
            payload["applied_recovery_migrations"] = markers

        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        size = len(serialized.encode("utf-8"))
        if size > SIZE_LIMIT_BYTES:
            raise RuntimeError(f"refusing to save a {size / 1e6:.0f} MB ledger; GitHub rejects files over 100 MB")
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(serialized, encoding="utf-8")
        temporary.replace(self.path)
