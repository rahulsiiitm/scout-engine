from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import load_profile, load_yaml
from .discovery.registry import load_company_registry
from .engine import EngineConfig, evaluate
from .enrich import enrich_opportunity
from .europe import classify, compact_descriptions, in_scope
from .github_sync import GitHubClient
from .maintenance import append_to_archive, prune_reports, split_archivable, trim_lines
from .models import Decision, Opportunity, Stage
from .policies import apply_hard_gates
from .sources import AshbyAdapter, CareerPageAdapter, GreenhouseAdapter, LeverAdapter, PersonioAdapter, SmartRecruitersAdapter, WorkableAdapter
from .source_health import record_health
from .sources.base import SourceAdapter
from .state import OpportunityStore


IST = ZoneInfo("Asia/Kolkata")


def _engine_config() -> EngineConfig:
    source_cfg = load_yaml("config/sources.yaml")
    matching = source_cfg.get("matching", {})
    profile = load_profile()
    constraints = profile.get("constraints", {})
    return EngineConfig(
        minimum_score=float(matching.get("minimum_score", 6)),
        urgent_score_floor=float(matching.get("urgent_score_floor", 4)),
        urgent_deadline_days=float(matching.get("urgent_deadline_days", 5)),
        high_fit_score=float(matching.get("high_fit_score", 8)),
        confidence_floor=float(matching.get("confidence_floor", 0.55)),
        minimum_lpa_exclusive=float(constraints.get("full_time_min_lpa_exclusive", 10)),
        require_verified_compensation=bool(matching.get("require_verified_pay", True)),
        candidate_has_publications=bool(constraints.get("research_publications", False)),
        candidate_graduation_year=int(profile.get("candidate", {}).get("graduation_year"))
        if profile.get("candidate", {}).get("graduation_year") is not None
        else None,
        max_years_without_override=float(
            constraints.get("max_years_experience_without_explicit_new_grad_override", 2)
        ),
        dedupe_threshold=float(
            source_cfg.get("dedupe", {}).get("fuzzy_company_title_threshold", 0.86)
        ),
    )


def configured_adapters() -> list[SourceAdapter]:
    boards = load_yaml("config/boards.yaml")
    source_cfg = load_yaml("config/sources.yaml")
    crawl_cfg = source_cfg.get("crawl", {})
    adapters: list[SourceAdapter] = []
    configured_companies: set[str] = set()

    for item in boards.get("greenhouse", []) or []:
        adapters.append(GreenhouseAdapter(item["company"], item["board"]))
        configured_companies.add(item["company"].lower())
    for item in boards.get("lever", []) or []:
        adapters.append(LeverAdapter(item["company"], item["site"], item.get("region", "us")))
        configured_companies.add(item["company"].lower())
    for item in boards.get("ashby", []) or []:
        adapters.append(AshbyAdapter(item["company"], item["board"]))
        configured_companies.add(item["company"].lower())
    for item in boards.get("workable", []) or []:
        adapters.append(WorkableAdapter(item["company"], item["subdomain"]))
        configured_companies.add(item["company"].lower())
    for item in boards.get("smartrecruiters", []) or []:
        adapters.append(SmartRecruitersAdapter(item["company"], item["identifier"]))
        configured_companies.add(item["company"].lower())

    for item in boards.get("personio", []) or []:
        adapters.append(PersonioAdapter(item["company"], item["account"]))
        configured_companies.add(item["company"].lower())

    if crawl_cfg.get("enabled", True):
        default_max_pages = int(crawl_cfg.get("max_pages_per_company", 30))
        browser_fallback = bool(crawl_cfg.get("browser_fallback", True))
        timeout = int(crawl_cfg.get("request_timeout_seconds", 20))
        user_agent = str(
            crawl_cfg.get(
                "user_agent",
                "ScoutEngineBot/1.0 (+https://github.com/rahulsiiitm/scout-engine)",
            )
        )
        registry_path = str(crawl_cfg.get("registry", "config/companies.yaml"))
        for company in load_company_registry(registry_path):
            if company.name.lower() in configured_companies:
                continue
            adapters.append(
                CareerPageAdapter(
                    company.name,
                    company.domain,
                    careers_url=company.careers_url,
                    max_pages=company.max_pages or default_max_pages,
                    browser_fallback=browser_fallback,
                    timeout_seconds=timeout,
                    user_agent=user_agent,
                )
            )
    return adapters


def _append_run_log(source: str, result: str) -> None:
    path = Path("run-log.md")
    timestamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M")
    line = f"| {timestamp} | {source} | {' '.join(result.split()).replace('|', '/')} |\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)


def _append_suppression(opportunity: Opportunity) -> None:
    path = Path("data/suppressions.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "id": opportunity.id,
        "reason": opportunity.suppression_reason,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _issue_labels(opportunity: Opportunity, cfg: EngineConfig) -> list[str]:
    labels = ["hackathon" if opportunity.kind.value in {"competition", "hackathon"} else "job"]
    if (opportunity.fit_score or 0) >= cfg.high_fit_score:
        labels.append("high-fit")
    if bool(opportunity.metadata.get("urgent")):
        labels.append("urgent")
    if opportunity.decision == Decision.SUPPRESSED:
        labels.append("suppressed")
    else:
        labels.append(f"stage/{opportunity.stage.value}")
    return labels


def _closure_evidence_keys(adapter: SourceAdapter, fetched: list[Opportunity]) -> set[str]:
    """Only complete, populated source scans can establish absence.

    Bounded career-page crawls may skip listings, blocked detail pages, or
    browser-only content. They prove presence, never disappearance. A
    successfully delegated structured ATS source retains its own key.
    Empty results are conservatively not treated as closure evidence.
    """
    if not fetched:
        return set()
    keys = adapter.effective_source_keys()
    if adapter.source_name == "career_page":
        keys.discard(adapter.source_key)
    return keys



def _preserve_rediscovered_lifecycle(
    old: Opportunity, evaluated: Opportunity, *, miss_limit: int
) -> None:
    """Refresh evidence without overriding terminal user choices or stranding reopened jobs."""
    # These are user/funnel decisions, not inferred source disappearance.
    if old.stage in {
        Stage.NOT_PURSUING, Stage.REJECTED, Stage.WITHDRAWN,
        Stage.CLOSED, Stage.OFFER_ACCEPTED,
    }:
        evaluated.stage = old.stage
        evaluated.decision = old.decision
        evaluated.suppression_reason = old.suppression_reason
        return

    if old.stage != Stage.EXPIRED or evaluated.decision != Decision.SURFACED:
        return

    # An expired record may become qualified again only when the current
    # posting passes all hard gates AND its expiry was inferred from two
    # successful misses. Repair the legacy surfaced/expired mismatch too.
    inferred_closure = (
        old.source_status == "closed"
        and old.missing_successful_scans >= miss_limit
        and old.decision == Decision.EXPIRED
        and old.metadata.get("expired_by_successful_misses") is True
    )
    legacy_mismatch = (
        old.source_status == "open" and old.decision == Decision.SURFACED
    )
    if inferred_closure or legacy_mismatch:
        evaluated.stage = Stage.QUALIFIED
        evaluated.metadata["reopened_after_inferred_closure"] = True
    else:
        evaluated.decision = Decision.EXPIRED


def _mark_source_disappearances(
    by_id: dict[str, Opportunity],
    *,
    successful_keys: set[str],
    seen_by_key: dict[str, set[str]],
    miss_limit: int,
) -> int:
    changed = 0
    pre_application = {Stage.DISCOVERED, Stage.QUALIFIED, Stage.REVIEWING}
    for item in by_id.values():
        key = str(item.metadata.get("source_key") or "")
        if not key or key not in successful_keys:
            continue
        if item.id in seen_by_key.get(key, set()):
            if item.missing_successful_scans or item.source_status != "open":
                changed += 1
            item.missing_successful_scans = 0
            item.source_status = "open"
            continue
        # Once a source has met the closure threshold, repeating the same
        # successful absence cannot create another stale-state mutation.
        # Retain the capped count as auditable closure evidence.
        if item.source_status == "closed" and item.missing_successful_scans >= miss_limit:
            continue
        item.missing_successful_scans = min(miss_limit, item.missing_successful_scans + 1)
        item.source_status = "possibly_closed" if item.missing_successful_scans < miss_limit else "closed"
        changed += 1
        if item.missing_successful_scans >= miss_limit and item.stage in pre_application:
            item.metadata["expired_by_successful_misses"] = True
            item.decision = Decision.EXPIRED
            if item.stage != Stage.EXPIRED:
                item.transition(Stage.EXPIRED)
    return changed


def _policy_for(opportunity: Opportunity, cfg: EngineConfig) -> EngineConfig:
    """The gate settings for one posting. Unknown pay is tolerated only for roles the jobs/ tables can show.

    Everything else still needs verified pay, which also keeps thousands of unrelated postings out of the data file.
    """
    if not isinstance(cfg, EngineConfig) or cfg.require_verified_compensation:
        return cfg
    if in_scope(opportunity, graduation_year=cfg.candidate_graduation_year,
                has_publications=cfg.candidate_has_publications) is not None:
        return cfg
    return replace(cfg, require_verified_compensation=True)


def _revalidate_active_policy(
    by_id: dict[str, Opportunity],
    profile: dict,
    cfg: EngineConfig,
) -> tuple[int, int, Counter[str]]:
    """Re-apply current hard gates to active career records without closure or funnel transitions.

    Only pre-application career records are eligible. User-controlled and terminal
    stages, competitions, and previously expired decisions are left untouched.
    A passing hard-gate check never unsuppresses a record because it may still be
    blocked by confidence or fit scoring from its original evaluation.
    """
    active_stages = {Stage.DISCOVERED, Stage.QUALIFIED, Stage.REVIEWING}
    career_kinds = {"full_time", "internship", "contract"}
    checked = 0
    newly_suppressed = 0
    reasons: Counter[str] = Counter()
    now = datetime.now(timezone.utc)

    for item in by_id.values():
        if item.stage not in active_stages or item.kind.value not in career_kinds:
            continue
        if item.decision == Decision.EXPIRED:
            continue

        checked += 1
        gate = apply_hard_gates(
            item,
            minimum_lpa_exclusive=cfg.minimum_lpa_exclusive,
            require_verified_compensation=_policy_for(item, cfg).require_verified_compensation,
            candidate_has_publications=cfg.candidate_has_publications,
            max_years_without_override=cfg.max_years_without_override,
            candidate_graduation_year=cfg.candidate_graduation_year,
            now=now,
        )
        if gate.passed:
            continue

        if item.decision != Decision.SUPPRESSED:
            newly_suppressed += 1
            reasons[gate.reason or "unknown"] += 1
        if item.decision != Decision.SUPPRESSED or item.suppression_reason != gate.reason:
            item.decision = Decision.SUPPRESSED
            item.suppression_reason = gate.reason

    return checked, newly_suppressed, reasons


def _write_scan_snapshot(counters: dict[str, int], reasons: Counter[str]) -> None:
    now = datetime.now(IST)
    path = Path("daily") / f"{now.date().isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    source_cfg = load_yaml("config/sources.yaml")
    target = int(source_cfg.get("discovery_targets", {}).get("actionable_career_opportunities_per_day", 10))
    lines = [
        f"# Daily Scout Snapshot — {now.date().isoformat()}",
        "",
        "Generated by Scout Engine V3 from canonical source scans.",
        "",
        f"- New qualified career opportunities: **{counters.get('new_qualified', 0)}/{target}**",
        f"- New explicit PPO/conversion internships: **{counters.get('new_conversion', 0)}**",
        f"- Raw postings fetched: **{counters.get('fetched', 0)}**",
        f"- Duplicates/history matches: **{counters.get('duplicates', 0)}**",
        f"- Suppressed: **{counters.get('suppressed', 0)}**",
        f"- Outside the table and gates, not stored: **{counters.get('out_of_scope', 0)}**",
        f"- Sources succeeded/attempted: **{counters.get('sources_succeeded', 0)}/{counters.get('sources_attempted', 0)}**",
        f"- Source errors: **{counters.get('errors', 0)}**",
        f"- Stale-state updates: **{counters.get('stale_updates', 0)}**",
        f"- Long-closed records archived: **{counters.get('archived', 0)}**",
        f"- Existing active career records revalidated: **{counters.get('policy_revalidated', 0)}**",
        f"- Existing records newly blocked by hard gates: **{counters.get('policy_newly_suppressed', 0)}**",
        "",
        "## Suppression reasons",
        "",
    ]
    if reasons:
        lines.extend(f"- {reason}: **{count}**" for reason, count in reasons.most_common())
    else:
        lines.append("- None")
    if counters.get("new_qualified", 0) < target:
        lines.extend(
            [
                "",
                "## Yield note",
                "",
                "The quality target was not filled. Hard gates were not lowered.",
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _out_of_scope(opportunity: Opportunity, cfg: EngineConfig) -> bool:
    """True for a posting that fails the hard gates and can never reach the jobs table.

    Such new postings are counted but not stored: hundreds of boards would otherwise outgrow the data file.
    Without a policy configuration nothing is filtered.
    """
    if not isinstance(cfg, EngineConfig):
        return False
    if classify(opportunity, graduation_year=cfg.candidate_graduation_year,
                has_publications=cfg.candidate_has_publications) is not None:
        return False
    return not apply_hard_gates(
        opportunity,
        minimum_lpa_exclusive=cfg.minimum_lpa_exclusive,
        candidate_has_publications=cfg.candidate_has_publications,
        max_years_without_override=cfg.max_years_without_override,
        candidate_graduation_year=cfg.candidate_graduation_year,
    ).passed


def scan_structured_sources(*, sync_github: bool = True) -> dict[str, int]:
    profile = load_profile()
    cfg = _engine_config()
    source_cfg = load_yaml("config/sources.yaml")
    miss_limit = int(source_cfg.get("crawl", {}).get("stale_after_successful_misses", 2))
    store = OpportunityStore()
    existing = store.load()
    by_id = {item.id: item for item in existing}
    github = None
    if sync_github and os.getenv("GITHUB_TOKEN") and os.getenv("GITHUB_REPOSITORY"):
        github = GitHubClient.from_env()

    counters = {
        "sources_attempted": 0,
        "sources_succeeded": 0,
        "fetched": 0,
        "surfaced": 0,
        "new_qualified": 0,
        "new_conversion": 0,
        "suppressed": 0,
        "duplicates": 0,
        "errors": 0,
        "stale_updates": 0,
        "policy_revalidated": 0,
        "policy_newly_suppressed": 0,
        "out_of_scope": 0,
        "archived": 0,
    }
    source_results: dict[str, int | None] = {}
    suppression_reasons: Counter[str] = Counter()
    surfaced_this_run: list[Opportunity] = []
    successful_keys: set[str] = set()
    incomplete_keys: set[str] = set()
    seen_by_key: dict[str, set[str]] = defaultdict(set)

    for adapter in configured_adapters():
        counters["sources_attempted"] += 1
        try:
            fetched = adapter.fetch()
            if not isinstance(fetched, list):
                raise TypeError(f"adapter returned {type(fetched).__name__}, expected list")
        except Exception as exc:
            counters["errors"] += 1
            source_results[adapter.source_key] = None
            _append_run_log(adapter.source_key, f"adapter error: {exc}")
            continue

        counters["sources_succeeded"] += 1
        source_results[adapter.source_key] = len(fetched)
        closure_keys = _closure_evidence_keys(adapter, fetched)
        successful_keys.update(closure_keys)
        counters["fetched"] += len(fetched)
        for raw in fetched:
            try:
                raw = enrich_opportunity(raw)
            except Exception as exc:
                counters["errors"] += 1
                # A partial enrichment pass must not turn unprocessed jobs
                # into successful absence evidence for this source.
                incomplete_keys.update(closure_keys)
                metadata = getattr(raw, "metadata", {})
                if isinstance(metadata, dict):
                    incomplete_keys.add(str(metadata.get("source_key") or adapter.source_key))
                _append_run_log(adapter.source_key, f"enrichment error for {getattr(raw, 'id', 'unknown')}: {exc}")
                continue
            source_key = str(raw.metadata.get("source_key") or adapter.source_key)
            raw.metadata["source_key"] = source_key
            seen_by_key[source_key].add(raw.id)

            if raw.id not in by_id and _out_of_scope(raw, cfg):
                counters["out_of_scope"] += 1
                continue

            old = by_id.get(raw.id)
            if old:
                raw.first_seen_utc = old.first_seen_utc or raw.first_seen_utc
                raw.stage = old.stage
                raw.issue_number = old.issue_number
                raw.source_urls = sorted(set(old.source_urls + raw.source_urls + [raw.canonical_url]))
                # Funnel history is authoritative. Re-discovery may refresh evidence,
                # but must never demote an already-actioned opportunity into suppression.
                if old.stage in {Stage.APPLIED, Stage.OA, Stage.INTERVIEW, Stage.OFFER, Stage.OFFER_ACCEPTED}:
                    raw.decision = old.decision
                    raw.suppression_reason = old.suppression_reason
            observed_at = datetime.now(timezone.utc).isoformat()
            raw.first_seen_utc = raw.first_seen_utc or observed_at
            raw.last_seen_utc = observed_at
            raw.last_verified_utc = raw.last_verified_utc or observed_at
            evaluated = evaluate(
                raw,
                profile=profile,
                existing=list(by_id.values()),
                config=_policy_for(raw, cfg),
            )
            if old and old.stage in {Stage.APPLIED, Stage.OA, Stage.INTERVIEW, Stage.OFFER, Stage.OFFER_ACCEPTED}:
                evaluated.stage = old.stage
                evaluated.decision = Decision.SURFACED
                evaluated.suppression_reason = None
            if old and evaluated.id == raw.id:
                _preserve_rediscovered_lifecycle(
                    old, evaluated, miss_limit=max(2, miss_limit)
                )
            if evaluated.id != raw.id:
                counters["duplicates"] += 1
                seen_by_key[source_key].add(evaluated.id)
            discovered_via = str(raw.metadata.get("discovered_via") or "")
            if discovered_via:
                seen_by_key[discovered_via].add(evaluated.id)
            is_new = old is None and evaluated.id == raw.id
            by_id[evaluated.id] = evaluated

            if evaluated.kind.value in {"competition", "hackathon"}:
                # Competitions remain outside the production career-opportunity lane.
                evaluated.decision = Decision.SUPPRESSED
                evaluated.suppression_reason = "competition excluded from career production lane"

            if evaluated.decision == Decision.SURFACED:
                counters["surfaced"] += 1
                if is_new and evaluated.kind.value in {"full_time", "internship", "contract"}:
                    counters["new_qualified"] += 1
                    if evaluated.kind.value == "internship" and evaluated.conversion_signal == "explicit":
                        counters["new_conversion"] += 1
                if is_new:
                    surfaced_this_run.append(evaluated)
            elif evaluated.decision == Decision.SUPPRESSED:
                counters["suppressed"] += 1
                suppression_reasons[evaluated.suppression_reason or "unknown"] += 1
                if is_new:
                    _append_suppression(evaluated)

    # Create issues only after the full scan so one prolific employer cannot
    # monopolize the newest issue cluster. Round-robin companies by priority.
    if github and surfaced_this_run and source_cfg.get("output", {}).get("create_issues", False):
        buckets: dict[str, list[Opportunity]] = defaultdict(list)
        for item in sorted(
            surfaced_this_run,
            key=lambda x: (x.priority_score or 0.0, x.fit_score or 0.0),
            reverse=True,
        ):
            buckets[item.company.strip().lower()].append(item)
        diversified: list[Opportunity] = []
        while buckets:
            for company in list(buckets):
                diversified.append(buckets[company].pop(0))
                if not buckets[company]:
                    del buckets[company]
        for item in diversified:
            if item.issue_number is None:
                item.issue_number = github.create_issue_for(item, _issue_labels(item, cfg))

    # Never infer closure from a source with any failed enrichment.
    successful_keys.difference_update(incomplete_keys)
    counters["stale_updates"] = _mark_source_disappearances(
        by_id,
        successful_keys=successful_keys,
        seen_by_key=seen_by_key,
        miss_limit=max(2, miss_limit),
    )
    checked, newly_suppressed, policy_reasons = _revalidate_active_policy(by_id, profile, cfg)
    counters["policy_revalidated"] = checked
    counters["policy_newly_suppressed"] = newly_suppressed
    counters["suppressed"] += newly_suppressed
    suppression_reasons.update(policy_reasons)
    if newly_suppressed:
        _append_run_log(
            "policy_revalidation",
            f"re-applied current hard gates to {checked} active career records; newly suppressed {newly_suppressed}",
        )
    maintenance = source_cfg.get("maintenance", {})
    keep, archive = split_archivable(
        list(by_id.values()), older_than_days=int(maintenance.get("archive_closed_after_days", 30))
    )
    compact_descriptions(keep)
    if not source_cfg.get("output", {}).get("store_evidence", False):
        # Evidence names the candidate's own projects; the ledger may be public.
        for item in keep:
            item.evidence = {}
    if archive:
        # Archive first: if saving then fails, nothing has been lost.
        append_to_archive(archive)
        store.save(keep, archived_ids={item.id for item in archive})
    else:
        store.save(keep)
    counters["archived"] = len(archive)
    trim_lines("data/suppressions.jsonl", keep=int(maintenance.get("keep_suppression_entries", 2000)))
    trim_lines("run-log.md", keep=int(maintenance.get("keep_run_log_entries", 500)), header_until="| ---")
    record_health(source_results)
    _write_scan_snapshot(counters, suppression_reasons)
    prune_reports("daily", keep=int(maintenance.get("keep_daily_reports", 14)))
    Path("data/scan-stats.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "counters": counters,
                "suppression_reasons": dict(suppression_reasons),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return counters


def push_github_issue_labels() -> int:
    if not os.getenv("GITHUB_TOKEN") or not os.getenv("GITHUB_REPOSITORY"):
        return 0
    client = GitHubClient.from_env()
    cfg = _engine_config()
    changed = 0
    for item in OpportunityStore().load():
        if item.issue_number is None:
            continue
        client.sync_issue_labels(item.issue_number, _issue_labels(item, cfg))
        changed += 1
    return changed


def reconcile_github_stage_labels() -> int:
    if not os.getenv("GITHUB_TOKEN") or not os.getenv("GITHUB_REPOSITORY"):
        return 0
    client = GitHubClient.from_env()
    issues = client.list_issues(state="all")
    stage_by_issue: dict[int, Stage] = {}
    for issue in issues:
        if "pull_request" in issue:
            continue
        stage_labels = [
            label["name"].split("/", 1)[1]
            for label in issue.get("labels", [])
            if str(label.get("name", "")).startswith("stage/")
        ]
        if len(stage_labels) != 1:
            continue
        try:
            stage_by_issue[int(issue["number"])] = Stage(stage_labels[0])
        except ValueError:
            continue

    store = OpportunityStore()
    items = store.load()
    changed = 0
    for item in items:
        if item.issue_number is None or item.issue_number not in stage_by_issue:
            continue
        desired = stage_by_issue[item.issue_number]
        if desired != item.stage:
            item.transition(desired)
            changed += 1
        # Historical manually dismissed and expired issues must not retain a
        # "surfaced" decision in canonical state after stage reconciliation.
        terminal_decision = {
            Stage.NOT_PURSUING: Decision.SUPPRESSED,
            Stage.EXPIRED: Decision.EXPIRED,
        }.get(desired)
        if terminal_decision is not None and item.decision != terminal_decision:
            item.decision = terminal_decision
            changed += 1
    if changed:
        store.save(items)
    return changed
