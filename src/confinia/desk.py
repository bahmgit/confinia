from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Sequence, Tuple

from .agent_runtime import run_agent_role
from .artifacts import generate_artifacts
from .audit_pack import build_audit_packs
from .config import load_data_sources, load_program
from .context_files import prepare_task_program_bundle
from .cycle import (
    CycleInvalidated,
    _acquire_cycle_lock,
    _release_cycle_lock,
    _analysis_result_summary,
    _copy_latest,
    _failure_backoff_seconds,
    _forum_context_markdown,
    _load_policy,
    _prompt_artifact_access,
    _prompt_limits,
    _record_generated_artifacts,
    _record_role_execution,
    _record_trigger_events,
    _role_approval_policy,
    _role_fallback_models,
    _role_model,
    _role_packet_view,
    _role_reasoning_effort,
    _role_sandbox_mode,
    _role_timeout_sec,
    _run_analysis_lane,
    _run_quant_engineer_if_needed,
    _source_policy,
    _validate_source_state,
    _web_search_roles,
    _write_failure_report,
    _write_process_report,
    artifact_root,
    cycle_lock_path,
    load_operator_directive,
    preflight,
    state_db_path,
    workspace_root,
)
from .domain_profile import domain_asset_code, packet_domain_pack, replace_domain_text
from .mandate_program import MandateProgram
from .packet import build_research_packet, evaluate_triggers
from .positions import fetch_position_awareness
from .proposal_eval import reconcile_proposal_ledger
from .process_leases import reap_orphaned_process_leases
from .publisher import publish_site
from .research_jobs import (
    queue_case_analysis_jobs,
    queue_case_external_research_job,
    queue_lab_research_jobs,
    render_research_job_summary,
)
from .render import render_forum_snapshot, render_markdown_brief, render_process_report
from .run_settlement import reconcile_run_after_async
from .runtime_services import ensure_research_worker
from .scheduler_journal import capture_scheduler_events
from .source_access import source_connection
from .storage import Storage
from .truth_anchors import truth_anchor_from_packet
from .truth_contracts import normalize_forecast_contract
from .truth_intelligence import (
    build_case_truth_routing_context,
    compact_truth_scorecard,
    prompt_compaction_receipt,
    rank_prompt_rows,
)
from .truth_scoring import reconcile_truth_scoring
from .util import (
    canonical_json,
    compact_head_tail,
    ensure_dir,
    excerpt,
    hash_file,
    load_json,
    run_id,
    sha256_text,
    stable_key,
    utc_now,
    utc_timestamp,
    write_json,
    write_text,
)


def _iso_after(seconds: int) -> str:
    return (utc_now() + timedelta(seconds=max(0, int(seconds)))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _operator_ping_dedupe_key(case: Dict[str, Any], operator_ping: Dict[str, Any]) -> str:
    case_key = str(case.get("case_key") or "").strip()
    case_kind = str(case.get("case_kind") or "").strip()
    scope = case.get("scope", {}) or {}
    if case_kind == "packet_freshness":
        gate = scope.get("primary_decision_gate", {}) or {}
        basis = {
            "case_key": case_key,
            "case_kind": case_kind,
            "mode": gate.get("mode"),
            "current_packet_admissible": bool(gate.get("current_packet_admissible")),
            "inventory_management_allowed": bool(gate.get("inventory_management_allowed")),
            "directional_routing_allowed": bool(gate.get("directional_routing_allowed")),
            "blocking_reasons": sorted(str(item) for item in (gate.get("blocking_reasons") or [])),
            "management_routing_allowed": bool(scope.get("management_routing_allowed")),
            "live_position_exposed": bool(scope.get("live_position_exposed")),
            "primary_inventory_proven": bool(scope.get("primary_inventory_proven")),
        }
    else:
        basis = {
            "case_key": case_key,
            "case_kind": case_kind,
            "severity": str(operator_ping.get("severity") or "").strip(),
            "title": str(operator_ping.get("title") or "").strip(),
            "message": str(operator_ping.get("message") or "").strip(),
        }
    return sha256_text(canonical_json(basis))


def _operator_ping_cooldown_seconds(program) -> int:
    cases_cfg = getattr(program, "cases", {}) or {}
    return max(60, int(cases_cfg.get("operator_ping_cooldown_seconds", 21_600)))


def _should_emit_operator_ping(storage: Storage, program, case: Dict[str, Any], operator_ping: Dict[str, Any]) -> tuple[bool, str]:
    dedupe_key = _operator_ping_dedupe_key(case, operator_ping)
    suppress = storage.has_recent_event_dedupe_key(
        event_type="operator_ping",
        dedupe_key=dedupe_key,
        case_key=str(case.get("case_key") or "").strip() or None,
        lookback_seconds=_operator_ping_cooldown_seconds(program),
    )
    return (not suppress, dedupe_key)


def _position_size_active(size: Any) -> bool:
    if size in (None, "", False):
        return False
    try:
        return abs(float(size)) > 1e-12
    except (TypeError, ValueError):
        return str(size).strip() not in {"", "0", "0.0", "-0", "-0.0"}


_RATE_LIMIT_TIME_PATTERN = re.compile(r"try again at (\d{1,2}:\d{2}\s?[AP]M)", re.IGNORECASE)


def _rate_limit_backoff_seconds(error_text: str, *, now: datetime | None = None) -> int | None:
    lowered = str(error_text or "").lower()
    if "usage limit" not in lowered:
        return None
    match = _RATE_LIMIT_TIME_PATTERN.search(error_text or "")
    current = now or datetime.now().astimezone()
    if not match:
        return 6 * 3600
    reset_text = match.group(1).upper().replace(" ", "")
    try:
        reset_clock = datetime.strptime(reset_text, "%I:%M%p").time()
    except ValueError:
        return 6 * 3600
    target = current.replace(
        hour=reset_clock.hour,
        minute=reset_clock.minute,
        second=0,
        microsecond=0,
    )
    if target <= current:
        target += timedelta(days=1)
    return max(60, int((target - current).total_seconds()) + 60)


def _parse_utc_timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _scheduler_wait_seconds(storage: Storage, supervisor_cfg: Dict[str, Any], now_utc: str) -> int:
    probe_seconds = max(5, int(supervisor_cfg.get("scheduler_probe_sec", 60)))
    next_deadline_utc = storage.load_next_scheduler_deadline(now_utc)
    if not next_deadline_utc:
        return probe_seconds
    deadline_seconds = int((_parse_utc_timestamp(next_deadline_utc) - _parse_utc_timestamp(now_utc)).total_seconds())
    if deadline_seconds <= 0:
        return 1
    return max(1, min(probe_seconds, deadline_seconds))


def _scheduler_probe(
    *,
    program_path: Path,
    data_sources_path: Path,
    force: bool,
) -> Dict[str, Any]:
    program = load_program(program_path)
    repo = workspace_root(program)
    data_sources = load_data_sources(data_sources_path)
    policy_path = program.resolve_path(program.prompting["policy_path"])
    storage = Storage(state_db_path(program))
    market_conn = source_connection("market_core", data_sources.market_core)
    indicator_conn = source_connection("market_indicator", data_sources.market_indicator)
    macro_conn = None
    options_conn = None
    macro_issue = None
    options_issue = None
    try:
        if data_sources.macro.get("enabled", True):
            try:
                macro_conn = source_connection("macro", data_sources.macro)
            except Exception as exc:
                if data_sources.macro.get("required", False):
                    raise
                macro_issue = str(exc)
        if data_sources.options.get("enabled", True):
            try:
                options_conn = source_connection("options", data_sources.options)
            except Exception as exc:
                if data_sources.options.get("required", False):
                    raise
                options_issue = str(exc)
        now_utc = utc_timestamp()
        snapshot = storage.load_memory_snapshot(
            max_hypotheses=int(program.memory["max_active_hypotheses"]),
            max_posts=0,
            max_notes=0,
            max_docket=0,
            max_events=0,
            max_indicator_requests=0,
            max_process_reports=0,
            max_process_publications=0,
            max_forecast_contracts=0,
            max_analysis_reports=0,
            max_cases=0,
            max_case_reports=0,
        )
        position_awareness = fetch_position_awareness(data_sources, program)
        packet = build_research_packet(
            root=repo,
            program=program,
            data_sources=data_sources,
            storage_snapshot=snapshot,
            market_conn=market_conn,
            indicator_conn=indicator_conn,
            macro_conn=macro_conn,
            options_conn=options_conn,
            macro_issue=macro_issue,
            options_issue=options_issue,
            symbol=program.data["symbol"],
            operator_directive="",
            prompt_bundle_paths=program.prompt_paths(),
            policy_path=policy_path,
            program_path=program_path,
            data_sources_path=data_sources_path,
            position_awareness=position_awareness,
        )
        macro_issue = _validate_source_state(
            "macro",
            (packet.get("macro_pack", {}) or {}).get("macro_db"),
            required=bool(data_sources.macro.get("required", False)),
        )
        options_issue = _validate_source_state(
            "options",
            packet.get("options_surface_pack"),
            required=bool(data_sources.options.get("required", False)),
        )
        due_hypotheses = storage.count_due_hypotheses(now_utc)
        due_docket_items = storage.count_due_docket_items(now_utc)
        due_cases = storage.count_due_cases(now_utc)
        journal_events = capture_scheduler_events(
            storage=storage,
            packet=packet,
            due_hypotheses=due_hypotheses,
            due_docket_items=due_docket_items,
            due_cases=due_cases,
            supervisor_cfg=program.supervisor,
            now_epoch_sec=int(time.time()),
        )
        trigger = evaluate_triggers(
            journal_events=journal_events,
            active_hypotheses=len(snapshot.active_hypotheses),
            supervisor_cfg=program.supervisor,
        )
        trigger_report = trigger.as_dict()
        trigger_report["journal_event_keys"] = [row["event_key"] for row in journal_events]
        trigger_report["journal_sources"] = sorted({row["source_key"] for row in journal_events})
        trigger_report["due_cases"] = due_cases
        wait_seconds = _scheduler_wait_seconds(storage, program.supervisor, now_utc)
        return {
            "run_full_cycle": force or trigger.run_full_cycle,
            "wait_seconds": wait_seconds,
            "trigger_report": trigger_report,
            "next_deadline_utc": storage.load_next_scheduler_deadline(now_utc),
        }
    finally:
        if options_conn is not None:
            options_conn.close()
        if macro_conn is not None:
            macro_conn.close()
        if indicator_conn is not None:
            indicator_conn.close()
        if market_conn is not None:
            market_conn.close()
        storage.close()


def _emit_progress(
    progress_hook: Callable[[Dict[str, Any]], None] | None,
    *,
    run_id: str,
    stage: str,
    **extra: Any,
) -> None:
    if progress_hook is None:
        return
    progress_hook(
        {
            "run_id": run_id,
            "stage": stage,
            "updated_at_utc": utc_timestamp(),
            **extra,
        }
    )


def _role_heartbeat_progress(update: Dict[str, Any]) -> Dict[str, Any]:
    live_artifacts = update.get("live_artifacts")
    return {
        "current_role_name": update.get("role_name"),
        "current_role_artifact_stem": update.get("artifact_stem"),
        "current_role_heartbeat_at_utc": update.get("updated_at_utc"),
        "current_role_live_artifacts": live_artifacts if isinstance(live_artifacts, dict) else None,
        "current_role_output_ready": update.get("output_ready"),
    }


def _live_role_timeout_sec(
    program,
    policy: Dict[str, Any],
    role_name: str,
    mandate_program: MandateProgram | None = None,
) -> int:
    timeout_sec = _role_timeout_sec(policy, role_name, mandate_program)
    if timeout_sec <= 0 or _mandate_execution_bool(mandate_program, "disable_timeouts", False):
        return 0
    raw = program.runtime.get("unbounded_live_roles", [])
    if isinstance(raw, str):
        enabled_roles = {item.strip() for item in raw.split(",") if item.strip()}
    elif isinstance(raw, Sequence):
        enabled_roles = {str(item).strip() for item in raw if str(item).strip()}
    else:
        enabled_roles = set()
    if role_name in enabled_roles:
        return 0
    return timeout_sec


def _union_preserve(items: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        value = str(item).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def _mandate_section_payload(mandate_program: MandateProgram | None) -> Dict[str, Any]:
    if mandate_program is None:
        return {}
    payload = mandate_program.request_payload()
    execution = payload.get("execution", {}) or {}
    research_jobs = payload.get("research_jobs", {}) or {}
    return {
        "mandate_key": payload.get("mandate_key"),
        "program_kind": payload.get("program_kind"),
        "title": payload.get("title"),
        "objective": payload.get("objective"),
        "execution": {
            key: execution.get(key)
            for key in (
                "max_cases_per_run",
                "max_rounds",
                "max_follow_up_roles",
                "max_parallel_roles",
                "editor_mode",
                "skeptic_mode",
                "memory_curator",
                "desk_chief",
                "disable_prompt_limits",
                "disable_timeouts",
                "final_synthesis_samples",
                "freeze_final_evidence",
            )
            if key in execution
        },
        "research_jobs": {
            key: research_jobs.get(key)
            for key in ("max_lab_research_jobs", "max_case_jobs")
            if key in research_jobs
        },
        "source_case_keys": payload.get("source_case_keys", []),
        "source_case_kinds": payload.get("source_case_kinds", []),
        "source_hypothesis_keys": payload.get("source_hypothesis_keys", []),
    }


def _mandate_execution_int(mandate_program: MandateProgram | None, key: str, default: int) -> int:
    if mandate_program is None:
        return default
    return mandate_program.execution_int(key, default)


def _mandate_execution_bool(mandate_program: MandateProgram | None, key: str, default: bool) -> bool:
    if mandate_program is None:
        return default
    return mandate_program.execution_bool(key, default)


def _mandate_execution_str(mandate_program: MandateProgram | None, key: str, default: str) -> str:
    if mandate_program is None:
        return default
    return mandate_program.execution_str(key, default)


def _mandate_research_jobs_cfg(program, mandate_program: MandateProgram | None) -> Dict[str, Any]:
    cfg = dict(program.research_jobs)
    if mandate_program is None:
        return cfg
    return {**cfg, **(mandate_program.research_jobs or {})}


def _mandate_role_routes(program, mandate_program: MandateProgram | None, *, review_only: bool = False) -> Dict[str, List[str]]:
    if mandate_program is not None:
        routes = mandate_program.review_routes if review_only else mandate_program.routes
        if routes:
            return routes
    route_key = "review_role_routes" if review_only else "role_routes"
    return _case_role_routes(program, route_key)


def _mandate_allowed_roles(mandate_program: MandateProgram | None) -> set[str] | None:
    if mandate_program is None:
        return None
    execution = mandate_program.execution
    raw = execution.get("allowed_roles")
    if raw is None:
        return None
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list):
        values = [str(item).strip() for item in raw if str(item).strip()]
    else:
        values = []
    return {item for item in values if item}


_FINAL_SYNTHESIS_LENSES: Tuple[Tuple[str, str], ...] = (
    ("baseline", "Work normally from the frozen evidence bundle and name the strongest thesis without forcing action."),
    ("disconfirming", "Interrogate the leading thesis harder than usual and preserve the strongest evidence-rich contrary case."),
    ("selective_business", "Be highly selective about where business is actually done and where no business should be done."),
    ("path_dependence", "Emphasize path dependence, sequencing, and the conditions that would confirm or break the thesis."),
)


def _final_synthesis_sample_count(mandate_program: MandateProgram | None) -> int:
    return max(1, _mandate_execution_int(mandate_program, "final_synthesis_samples", 1))


def _final_synthesis_freeze_evidence(mandate_program: MandateProgram | None) -> bool:
    return _mandate_execution_bool(mandate_program, "freeze_final_evidence", False)


def _final_synthesis_lens(sample_index: int) -> Dict[str, Any]:
    name, instruction = _FINAL_SYNTHESIS_LENSES[(max(1, sample_index) - 1) % len(_FINAL_SYNTHESIS_LENSES)]
    return {
        "sample_index": max(1, sample_index),
        "lens_name": name,
        "lens_instruction": instruction,
    }


def _chief_ensemble_summary(candidate_outputs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    decision_counts: Dict[str, int] = defaultdict(int)
    completion_counts: Dict[str, int] = defaultdict(int)
    action_counts: Dict[str, int] = defaultdict(int)
    monitoring_counts: Dict[str, int] = defaultdict(int)
    candidate_rows: List[Dict[str, Any]] = []
    for output in candidate_outputs:
        decision = str(output.get("cycle_decision") or "").strip()
        completion_state = str(output.get("completion_state") or "").strip()
        if decision:
            decision_counts[decision] += 1
        if completion_state:
            completion_counts[completion_state] += 1
        for proposal in output.get("ranked_proposals", []) or []:
            action = str(proposal.get("action") or "").strip()
            if action:
                action_counts[action] += 1
        for item in output.get("monitoring_board", []) or []:
            text = str(item).strip()
            if text:
                monitoring_counts[text] += 1
        candidate_rows.append(
            {
                "sample_index": output.get("_sample_index"),
                "lens_name": output.get("_lens_name"),
                "cycle_decision": decision,
                "completion_state": completion_state,
                "executive_summary": str(output.get("executive_summary") or "").strip(),
                "provisional_truth_summary": str(output.get("provisional_truth_summary") or "").strip(),
                "top_actions": [
                    str(item.get("action") or "").strip()
                    for item in (output.get("ranked_proposals", []) or [])[:3]
                    if str(item.get("action") or "").strip()
                ],
            }
        )
    return {
        "candidate_count": len(candidate_outputs),
        "decision_counts": dict(sorted(decision_counts.items())),
        "completion_state_counts": dict(sorted(completion_counts.items())),
        "top_action_counts": dict(sorted(action_counts.items(), key=lambda item: (-item[1], item[0]))[:8]),
        "common_monitoring_items": [item for item, count in sorted(monitoring_counts.items(), key=lambda pair: (-pair[1], pair[0])) if count > 1][:8],
        "candidates": candidate_rows,
    }


def _skeptic_required_by_content(
    *,
    round_reports: Dict[str, Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
) -> bool:
    hypothesis_titles: set[str] = set()
    escalated_hypotheses = 0
    analysis_request_count = 0
    watch_item_count = 0
    vote_map: Dict[str, set[str]] = {}
    for report in round_reports.values():
        for candidate in report.get("candidate_hypotheses", []):
            title = str(candidate.get("title") or "").strip().lower()
            if title:
                hypothesis_titles.add(title)
            if bool(candidate.get("should_escalate_now")):
                escalated_hypotheses += 1
        analysis_request_count += len(report.get("analysis_requests", []) or [])
        watch_item_count += len(report.get("watch_items", []) or [])
        for vote in report.get("votes", []) or []:
            hypothesis_key = str(vote.get("hypothesis_key") or "").strip()
            vote_value = str(vote.get("vote") or "").strip().lower()
            if not hypothesis_key or not vote_value:
                continue
            vote_map.setdefault(hypothesis_key, set()).add(vote_value)
    if escalated_hypotheses > 0:
        return True
    if len(hypothesis_titles) > 1:
        return True
    if any(len(votes) > 1 for votes in vote_map.values()):
        return True
    if analysis_request_count > 0 or len(list(analysis_reports or [])) > 0:
        return True
    return watch_item_count > 2


def _should_run_skeptic(
    mandate_program: MandateProgram | None,
    *,
    round_reports: Dict[str, Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
) -> bool:
    mode = _mandate_execution_str(mandate_program, "skeptic_mode", "always").lower()
    if mode == "never":
        return False
    if mode == "always":
        return True
    return _skeptic_required_by_content(
        round_reports=round_reports,
        analysis_reports=analysis_reports,
    )


def _editor_required_by_content(
    *,
    round_reports: Dict[str, Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
    skeptic_output: Dict[str, Any] | None,
) -> bool:
    hypothesis_titles: set[str] = set()
    analysis_request_count = 0
    watch_item_count = 0
    for report in round_reports.values():
        for candidate in report.get("candidate_hypotheses", []):
            title = str(candidate.get("title") or "").strip().lower()
            if title:
                hypothesis_titles.add(title)
        analysis_request_count += len(report.get("analysis_requests", []) or [])
        watch_item_count += len(report.get("watch_items", []) or [])
    if len(hypothesis_titles) > 1:
        return True
    if analysis_request_count > 0 or len(list(analysis_reports or [])) > 0:
        return True
    if watch_item_count > 2:
        return True
    skeptic_output = skeptic_output or {}
    if len(skeptic_output.get("counterpoints", []) or []) > 0:
        return True
    non_blocking_flaws = [
        item for item in (skeptic_output.get("flaw_assessments", []) or [])
        if not item.get("should_block")
    ]
    return len(non_blocking_flaws) > 0


def _should_run_editor(
    mandate_program: MandateProgram | None,
    *,
    round_reports: Dict[str, Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
    skeptic_output: Dict[str, Any] | None,
) -> bool:
    mode = _mandate_execution_str(mandate_program, "editor_mode", "conditional").lower()
    if mode == "never":
        return False
    if mode == "always":
        return True
    return _editor_required_by_content(
        round_reports=round_reports,
        analysis_reports=analysis_reports,
        skeptic_output=skeptic_output,
    )


def _case_role_routes(program, route_key: str = "role_routes") -> Dict[str, List[str]]:
    routes = program.cases.get(route_key, {})
    normalized: Dict[str, List[str]] = {}
    for key, value in routes.items():
        if isinstance(value, list):
            normalized[str(key)] = [str(item) for item in value if str(item).strip()]
    return normalized


def _role_enabled(program, role_name: str) -> bool:
    roster = getattr(program, "agent_roster", {}) or {}
    flag_map = {
        "regime_scout": "enable_regime_scout",
        "flow_scout": "enable_flow_scout",
        "options_scout": "enable_options_scout",
        "macro_scout": "enable_macro_scout",
        "portfolio_scout": "enable_portfolio_scout",
        "external_research_desk": "enable_external_research_desk",
        "research_skeptic": "enable_research_skeptic",
        "chief_strategist": "enable_chief_strategist",
        "memory_curator": "enable_memory_curator",
        "quant_engineer": "enable_quant_engineer",
    }
    flag = flag_map.get(role_name)
    if flag is None:
        return True
    return bool(roster.get(flag, True))


def _hypothesis_case_key(hypothesis_key: str) -> str:
    return f"hypothesis::{hypothesis_key}"


def _canonical_event_trigger_state(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text == "trigger":
        return "trigger"
    if text == "setup":
        return "setup"
    return text or "monitor"


def _event_focus_is_actionable(focus: Dict[str, Any]) -> bool:
    trigger_state = _canonical_event_trigger_state(focus.get("trigger_state"))
    significance_band = str(focus.get("significance_band") or "monitor")
    significance_score = float(focus.get("significance_score") or 0.0)
    promotion_state = str(focus.get("promotion_state") or "").strip().lower()
    if trigger_state not in {"setup", "trigger"}:
        return False
    if significance_band not in {"high", "medium"}:
        return False
    if promotion_state in {"promoted", "challenger"}:
        return True
    return significance_score >= 0.65


def _derive_case_seeds(
    *,
    packet: Dict[str, Any],
    trigger_report: Dict[str, Any],
    snapshot,
    program,
    mandate_program: MandateProgram | None = None,
) -> List[Dict[str, Any]]:
    domain_pack = packet_domain_pack(packet)
    asset_code = domain_asset_code(domain_pack)
    event_types = set(trigger_report.get("event_types", []))
    material_event_types = set(
        trigger_report.get("material_event_types")
        or [item for item in event_types if item not in {"hypothesis_review_due", "docket_due", "active_hypotheses"}]
    )
    seeds: List[Dict[str, Any]] = []
    now_utc = utc_timestamp()
    latest_trade = (packet.get("market_regime_pack", {}) or {}).get("latest_trade") or {}
    latest_orderbook = (packet.get("flow_microstructure_pack", {}) or {}).get("latest_orderbook") or {}
    options_surface = (packet.get("options_surface_pack", {}) or {})
    macro_pack = (packet.get("macro_pack", {}) or {})
    position_pack = (packet.get("position_awareness_pack", {}) or {})
    alpha_lab_pack = (packet.get("alpha_lab_pack", {}) or {})
    deployment_preview_pack = (packet.get("deployment_preview_pack", {}) or {})
    primary_decision_gate = ((packet.get("freshness_and_lineage", {}) or {}).get("primary_decision_gate") or {})
    directional_routing_allowed = bool(primary_decision_gate.get("directional_routing_allowed", True))
    current_packet_admissible = bool(primary_decision_gate.get("current_packet_admissible", directional_routing_allowed))
    inventory_management_allowed = bool(
        primary_decision_gate.get("inventory_management_allowed", directional_routing_allowed)
    )
    directional_blocking_reasons = list(primary_decision_gate.get("blocking_reasons", []) or [])
    position_aggregate = position_pack.get("aggregate", {}) or {}
    position_backend_pack = position_pack.get("position_backend", {}) or {}
    position_backend_exposure = position_backend_pack.get("exposure", {}) or {}
    position_backend_summary = position_backend_pack.get("summary", {}) or {}
    position_backend_position = position_backend_pack.get("position", {}) or {}
    live_position_exposed = False
    try:
        live_position_exposed = abs(float(position_backend_exposure.get("netDelta") or 0.0)) > 1e-9
    except (TypeError, ValueError):
        live_position_exposed = False
    if not live_position_exposed:
        live_position_exposed = int(position_backend_summary.get("positions_count") or 0) > 0
    primary_inventory_proven = bool(position_backend_summary.get("primary_inventory_proven"))
    if not primary_inventory_proven:
        primary_summary_position = position_backend_summary.get("primary_position") or {}
        if isinstance(primary_summary_position, dict) and _position_size_active(primary_summary_position.get("size")):
            primary_inventory_proven = True
    if not primary_inventory_proven and str(position_backend_position.get("coin") or "").strip().upper() == asset_code:
        primary_inventory_proven = _position_size_active(position_backend_position.get("size"))
    management_routing_allowed = directional_routing_allowed or (
        inventory_management_allowed and bool(position_aggregate.get("decision_safe")) and primary_inventory_proven
    )
    forced_case_kinds = {
        str(item).strip()
        for item in ((mandate_program.source_case_kinds if mandate_program is not None else []) or [])
        if str(item).strip()
    }
    dialogue_cfg = getattr(program, "dialogue", {}) or {}
    cross_context_min = max(1, int(dialogue_cfg.get("cross_context_case_min_material_events", 2)))

    def add_domain_case(case_key: str, case_kind: str, title: str, summary: str, priority: int, source_events: Sequence[str], case_thesis: str, scope: Dict[str, Any]) -> None:
        seeds.append(
            {
                "case_key": case_key,
                "case_kind": case_kind,
                "title": replace_domain_text(title, domain_pack),
                "summary": replace_domain_text(summary, domain_pack),
                "priority": priority,
                "status": "open",
                "source_event_types": list(source_events),
                "case_thesis": replace_domain_text(case_thesis, domain_pack),
                "scope": scope,
                "linked_hypotheses": [],
                "confidence": None,
                "novelty": None,
                "urgency": min(1.0, 0.35 + 0.12 * len(source_events)),
                "owner_role": None,
                "next_wake_at_utc": _iso_after(int(program.cases["default_sleep_seconds"])),
            }
        )

    if program.cases["route_domain_cases"]:
        event_focus = list((alpha_lab_pack.get("focus") or [])[:3])
        focus_event_types = {"event_trigger", "event_setup", "event_state_change"}
        if focus_event_types & event_types and event_focus:
            for focus in event_focus:
                if not _event_focus_is_actionable(focus):
                    continue
                attention_key = str(focus.get("attention_key") or focus.get("candidate_id") or "").strip()
                if not attention_key:
                    continue
                trigger_state = str(focus.get("trigger_state") or "monitor")
                canonical_trigger_state = _canonical_event_trigger_state(trigger_state)
                price_text = focus.get("price")
                indicator_type = focus.get("indicator_type")
                timeframe = focus.get("timeframe")
                significance_band = str(focus.get("significance_band") or "monitor")
                operative_label = str(focus.get("operative_label") or "").strip()
                title_label = operative_label or f"{indicator_type} {timeframe}".strip()
                add_domain_case(
                    case_key=f"domain::alpha_lab::{attention_key}",
                    case_kind="event_review",
                    title=f"Event Review | {title_label}",
                    summary=(
                        f"{title_label} is in {trigger_state.replace('_', ' ')} with "
                        f"{significance_band} significance and current proximity {focus.get('proximity_bps')} bps."
                    ),
                    priority=6 if canonical_trigger_state == "trigger" else 5,
                    source_events=sorted(focus_event_types & event_types),
                    case_thesis=(
                        "Assess whether the sleeve-backed alpha-lab attention remains valid under current context, "
                        "how the preferred strategy expression should be deployed, and what would invalidate it."
                    ),
                    scope={
                        "event_focus": focus,
                        "alpha_lab_summary": alpha_lab_pack.get("summary"),
                        "current_price": alpha_lab_pack.get("current_price"),
                        "current_context": alpha_lab_pack.get("current_context"),
                        "candidates": list((alpha_lab_pack.get("candidates") or [])[:12]),
                        "attention": list((alpha_lab_pack.get("attention") or [])[:8]),
                        "sleeves": list((alpha_lab_pack.get("sleeves") or [])[:8]),
                        "latest_research": alpha_lab_pack.get("latest_research"),
                        "deployment_preview": deployment_preview_pack,
                        "significance_band": significance_band,
                        "significance_score": focus.get("significance_score"),
                        "latest_trade": latest_trade,
                        "latest_orderbook": latest_orderbook,
                        "options_underlying_price": options_surface.get("underlying_price"),
                        "macro_db": macro_pack.get("macro_db"),
                        "position_aggregate": position_pack.get("aggregate", {}),
                        "attention_key": focus.get("attention_key"),
                        "level_price": price_text,
                    },
                )
        directional_events = sorted(
            {
                "price_move",
                "indicator_update",
                "flow_regime_change",
                "options_iv_move",
                "options_surface_change",
                "macro_update",
            }
            & event_types
        )
        packet_freshness_required = not directional_routing_allowed and (directional_events or len(material_event_types) >= cross_context_min)
        if (
            ("packet_freshness" in forced_case_kinds)
            or (
                packet_freshness_required
                and (not forced_case_kinds or not current_packet_admissible)
            )
        ):
            if management_routing_allowed:
                blocked_summary = (
                    "Fresh directional PRIMARY sponsorship stays fail-closed until synchronized trade, orderbook, "
                    "indicator, and lineage confirmation gates pass. Existing live inventory may still be managed "
                    "under the current admissible packet."
                )
                blocked_thesis = (
                    "Keep fresh sponsorship fail-closed until packet lineage confirmation repairs, while using the "
                    "current admissible packet to manage already-live PRIMARY inventory."
                )
            elif inventory_management_allowed and bool(position_aggregate.get("decision_safe")):
                blocked_summary = (
                    "Fresh directional PRIMARY sponsorship stays fail-closed until the canonical PRIMARY decision gate "
                    "clears. The current packet is observation-safe but does not explicitly prove live PRIMARY inventory, "
                    "so the desk should stay monitor-only rather than implying management authority."
                )
                blocked_thesis = (
                    "Keep fresh sponsorship fail-closed, bind all reopen logic to the canonical machine-checkable "
                    "PRIMARY decision gate, and avoid PRIMARY inventory-management language until PRIMARY-specific exposure is "
                    "explicit in the packet."
                )
            else:
                blocked_summary = (
                    "Directional PRIMARY work is hard-blocked until synchronized trade, orderbook, indicator, and "
                    "required pane freshness gates pass."
                )
                blocked_thesis = (
                    "Repair packet freshness, replay integrity, and fail-closed consumer gating before reopening "
                    "any PRIMARY directional debate."
                )
            add_domain_case(
                case_key="domain::packet_freshness",
                case_kind="packet_freshness",
                title="PRIMARY Packet Freshness And Admissibility",
                summary=blocked_summary,
                priority=6,
                source_events=directional_events or sorted(material_event_types),
                case_thesis=blocked_thesis,
                scope={
                    "primary_decision_gate": primary_decision_gate,
                    "blocking_reasons": directional_blocking_reasons,
                    "latest_trade": latest_trade,
                    "latest_orderbook": latest_orderbook,
                    "options_underlying_price": options_surface.get("underlying_price"),
                    "position_aggregate": position_aggregate,
                    "management_routing_allowed": management_routing_allowed,
                    "live_position_exposed": live_position_exposed,
                    "primary_inventory_proven": primary_inventory_proven,
                },
            )
        if (
            (management_routing_allowed and {"price_move", "indicator_update", "flow_regime_change"} & event_types)
            or ("market_regime" in forced_case_kinds and current_packet_admissible)
        ):
            add_domain_case(
                case_key="domain::market_regime",
                case_kind="market_regime",
                title="PRIMARY Market Structure And Regime",
                summary="Market structure, flow, and indicator state changed enough to justify a fresh PRIMARY regime review.",
                priority=5 if "price_move" in event_types else 4,
                source_events=sorted({"price_move", "indicator_update", "flow_regime_change"} & event_types),
                case_thesis="Re-evaluate PRIMARY regime, level acceptance, and flow context before escalating any directional expression.",
                scope={
                    "latest_trade": latest_trade,
                    "latest_orderbook": latest_orderbook,
                    "indicator_focus": (packet.get("indicator_pack", {}) or {}).get("levels", [])[:10],
                    "directional_routing_allowed": directional_routing_allowed,
                    "management_routing_allowed": management_routing_allowed,
                },
            )
        if (
            (management_routing_allowed and {"options_iv_move", "options_surface_change"} & event_types)
            or ("options_surface" in forced_case_kinds and current_packet_admissible)
        ):
            add_domain_case(
                case_key="domain::options_surface",
                case_kind="options_surface",
                title="PRIMARY Options Surface And Event Premium",
                summary="PRIMARY IV or skew shifted materially and may change expression quality.",
                priority=4,
                source_events=sorted({"options_iv_move", "options_surface_change"} & event_types),
                case_thesis="Assess whether the options surface now offers superior PRIMARY expression or better defined-risk structures.",
                scope={"surface": options_surface.get("expiries", [])[:5], "underlying_price": options_surface.get("underlying_price")},
            )
        if (
            (management_routing_allowed and "macro_update" in event_types)
            or ("macro_regime" in forced_case_kinds and current_packet_admissible)
        ):
            add_domain_case(
                case_key="domain::macro_regime",
                case_kind="macro_regime",
                title="PRIMARY Macro And Liquidity Regime",
                summary="Macro state changed and may alter PRIMARY directional or volatility quality.",
                priority=4,
                source_events=["macro_update"],
                case_thesis="Assess whether macro/liquidity conditions changed the quality of PRIMARY long, short, or abstention setups.",
                scope={"macro_db": macro_pack.get("macro_db"), "macro_overlay": macro_pack.get("macro_overlay")},
            )
        if ("position_update" in event_types) or ("portfolio_interaction" in forced_case_kinds and current_packet_admissible):
            add_domain_case(
                case_key="domain::portfolio_interaction",
                case_kind="portfolio_interaction",
                title="PRIMARY Portfolio Interaction And Exposure",
                summary="Read-only venue state changed and should reshape how PRIMARY ideas interact with current exposure.",
                priority=5,
                source_events=["position_update"],
                case_thesis="Assess PRIMARY ideas against current Position Backend exposure, open orders, and portfolio interaction risk.",
                scope=position_pack,
            )
        if {"hypothesis_review_due", "docket_due"} & event_types:
            add_domain_case(
                case_key="domain::review_queue",
                case_kind="review_queue",
                title="Open Review Queue",
                summary="Dormant hypotheses or docket items are due for bounded review and promotion/demotion.",
                priority=3,
                source_events=sorted({"hypothesis_review_due", "docket_due"} & event_types),
                case_thesis="Review existing open work instead of only chasing fresh events.",
                scope={"due_hypotheses": trigger_report.get("due_hypotheses"), "due_docket_items": trigger_report.get("due_docket_items")},
            )
        if (
            (management_routing_allowed and len(material_event_types) >= cross_context_min)
            or ("cross_context_research" in forced_case_kinds and current_packet_admissible)
        ):
            add_domain_case(
                case_key="domain::cross_context_research",
                case_kind="cross_context_research",
                title="PRIMARY Cross-Context Research Synthesis",
                summary="Multiple material signals changed and warrant a broader cross-context research synthesis before action quality is judged.",
                priority=5,
                source_events=sorted(material_event_types),
                case_thesis="Integrate structure, flow, options, macro, portfolio state, and external research into a broader PRIMARY research view rather than a single-slice reaction.",
                scope={
                    "latest_trade": latest_trade,
                    "latest_orderbook": latest_orderbook,
                    "options_underlying_price": options_surface.get("underlying_price"),
                    "macro_overlay": macro_pack.get("macro_overlay"),
                    "position_aggregate": position_pack.get("aggregate", {}),
                },
            )

    if program.cases["route_active_hypotheses"]:
        route_non_due = bool(program.cases["route_non_due_active_hypotheses"])
        for row in snapshot.active_hypotheses[: int(program.cases["max_case_hypotheses"])]:
            next_review_at_utc = row.get("next_review_at_utc")
            if not route_non_due and (not next_review_at_utc or next_review_at_utc > now_utc):
                continue
            venue_scope = load_json_value(row.get("venue_scope_json"), [])
            event_source = ["active_hypothesis"]
            seeds.append(
                {
                    "case_key": _hypothesis_case_key(row["hypothesis_key"]),
                    "case_kind": "hypothesis_followup",
                    "title": f"Hypothesis Follow-up: {row['title']}",
                    "summary": row.get("last_summary") or excerpt(row["thesis"], 220),
                    "priority": max(2, int(round(float(row.get("last_urgency") or 0.5) * 5))),
                    "status": row.get("status") or "watch",
                    "source_event_types": event_source,
                    "case_thesis": row["thesis"],
                    "scope": {
                        "hypothesis_key": row["hypothesis_key"],
                        "venue_scope": venue_scope,
                        "expression_preferences": load_json_value(row.get("expression_preferences_json"), []),
                    },
                    "linked_hypotheses": [row["hypothesis_key"]],
                    "confidence": row.get("last_confidence"),
                    "novelty": row.get("last_novelty"),
                    "urgency": row.get("last_urgency"),
                    "owner_role": None,
                    "next_wake_at_utc": next_review_at_utc or _iso_after(int(program.cases["default_sleep_seconds"])),
                }
            )
    return seeds


def load_json_value(raw: Any, default: Any) -> Any:
    import json

    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    return json.loads(raw)


def _merge_case_seed(existing: Dict[str, Any] | None, seed: Dict[str, Any]) -> Dict[str, Any]:
    if not existing:
        return seed
    merged = dict(existing)
    merged.update({k: v for k, v in seed.items() if k not in {"linked_hypotheses", "source_event_types", "scope", "summary", "case_thesis"}})
    merged["source_event_types"] = _union_preserve(list(existing.get("source_event_types", [])) + list(seed.get("source_event_types", [])))
    merged["linked_hypotheses"] = _union_preserve(list(existing.get("linked_hypotheses", [])) + list(seed.get("linked_hypotheses", [])))
    merged["scope"] = {**(existing.get("scope") or {}), **(seed.get("scope") or {})}
    merged["summary"] = seed.get("summary") or existing.get("summary")
    merged["case_thesis"] = seed.get("case_thesis") or existing.get("case_thesis")
    merged["priority"] = max(int(existing.get("priority", 1)), int(seed.get("priority", 1)))
    merged["urgency"] = max(float(existing.get("urgency") or 0.0), float(seed.get("urgency") or 0.0))
    merged["confidence"] = seed.get("confidence") if seed.get("confidence") is not None else existing.get("confidence")
    merged["novelty"] = seed.get("novelty") if seed.get("novelty") is not None else existing.get("novelty")
    merged["next_wake_at_utc"] = seed.get("next_wake_at_utc") or existing.get("next_wake_at_utc")
    merged["status"] = seed.get("status") or existing.get("status")
    return merged


def _case_roles(
    program,
    case: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    trigger_report: Dict[str, Any],
    mandate_program: MandateProgram | None = None,
) -> List[Tuple[str, Path]]:
    review_only = trigger_report.get("classification") in {"review", "sleep"} and not trigger_report.get("material_wake")
    routes = _mandate_role_routes(program, mandate_program, review_only=review_only)
    selected = _union_preserve(
        list(routes.get(case["case_kind"], routes.get("market_regime", [])))
        + _conditional_case_roles(program, case, review_only=review_only)
    )
    allowed_roles = _mandate_allowed_roles(mandate_program)
    return [
        (role, role_prompt_paths[role])
        for role in selected
        if role in role_prompt_paths and _role_enabled(program, role) and (allowed_roles is None or role in allowed_roles)
    ]


def _string_set(values: Iterable[Any]) -> set[str]:
    return {str(value).strip() for value in values if str(value).strip()}


def _case_scope(case: Dict[str, Any]) -> Dict[str, Any]:
    scope = case.get("scope") or {}
    return scope if isinstance(scope, dict) else {}


def _iter_case_expression_rows(scope: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for key in ("sleeves", "candidates", "attention"):
        rows = scope.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                yield row
    deployment_preview = scope.get("deployment_preview") or {}
    if isinstance(deployment_preview, dict):
        for key in ("active_sleeves", "monitoring_watchlist"):
            rows = deployment_preview.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    yield row


def _case_has_options_expression(scope: Dict[str, Any]) -> bool:
    deployment_preview = scope.get("deployment_preview") or {}
    execution_posture = deployment_preview.get("execution_posture") if isinstance(deployment_preview, dict) else {}
    if isinstance(execution_posture, dict) and bool(execution_posture.get("hedge_friendly")):
        return True
    for row in _iter_case_expression_rows(scope):
        instrument_expression = row.get("instrument_expression") or {}
        if not isinstance(instrument_expression, dict):
            continue
        if str(instrument_expression.get("hedge_overlay") or "").strip().lower() not in {"", "none"}:
            return True
        if str(instrument_expression.get("delta_mode") or "").strip().lower() not in {"", "full_delta"}:
            return True
        if bool(instrument_expression.get("options_context_required")):
            return True
    return False


def _case_has_macro_dependency(program, scope: Dict[str, Any]) -> bool:
    for row in _iter_case_expression_rows(scope):
        instrument_expression = row.get("instrument_expression") or {}
        if isinstance(instrument_expression, dict) and bool(instrument_expression.get("macro_context_required")):
            return True
    macro_db = scope.get("macro_db") or {}
    if isinstance(macro_db, dict):
        status = str(macro_db.get("regime_status") or "").strip().lower()
        cfg = (program.cases.get("specialist_activation") or {}) if hasattr(program, "cases") else {}
        macro_statuses = _string_set(cfg.get("macro_regime_statuses", []))
        if status and status in macro_statuses:
            return True
    macro_overlay = scope.get("macro_overlay") or {}
    regime_score = None
    if isinstance(macro_overlay, dict):
        regime_score = macro_overlay.get("score")
    if regime_score is None and isinstance(macro_db, dict):
        regime_score = macro_db.get("regime_score")
    if regime_score is None:
        return False
    try:
        score_value = abs(float(regime_score))
    except (TypeError, ValueError):
        return False
    deployment_cfg = getattr(program, "deployment", {}) or {}
    regime_thresholds = deployment_cfg.get("regime_thresholds", {}) if isinstance(deployment_cfg, dict) else {}
    stressed_macro = abs(float(regime_thresholds.get("stressed_macro", -0.45)))
    supportive_macro = abs(float(regime_thresholds.get("supportive_macro", 0.15)))
    active_thresholds = [value for value in (stressed_macro, supportive_macro) if value > 0.0]
    trigger_threshold = min(active_thresholds) if active_thresholds else 0.15
    return score_value >= trigger_threshold


def _conditional_case_roles(program, case: Dict[str, Any], *, review_only: bool) -> List[str]:
    cfg = program.cases.get("specialist_activation") or {}
    case_kind = str(case.get("case_kind") or "").strip()
    source_events = _string_set(case.get("source_event_types", []))
    scope = _case_scope(case)
    routing_context = dict(case.get("routing_context") or {})
    conditional_roles: List[str] = []

    flow_source_events = _string_set(cfg.get("flow_source_events", []))
    flow_trigger_states = {_canonical_event_trigger_state(item) for item in _string_set(cfg.get("flow_trigger_states", []))}
    event_focus = scope.get("event_focus") or {}
    event_trigger_state = _canonical_event_trigger_state((event_focus.get("trigger_state") or "") if isinstance(event_focus, dict) else "")
    if source_events & flow_source_events:
        conditional_roles.append("flow_scout")
    elif case_kind in {"event_review", "event_review"} and event_trigger_state in flow_trigger_states:
        conditional_roles.append("flow_scout")

    options_source_events = _string_set(cfg.get("options_source_events", []))
    if (source_events & options_source_events) or _case_has_options_expression(scope):
        conditional_roles.append("options_scout")

    macro_source_events = _string_set(cfg.get("macro_source_events", []))
    macro_supported_case_kinds = {"event_review", "event_review", "market_regime", "cross_context_research", "macro_regime", "hypothesis_followup"}
    if case_kind in macro_supported_case_kinds and ((source_events & macro_source_events) or _case_has_macro_dependency(program, scope)):
        conditional_roles.append("macro_scout")

    if not (review_only and bool(cfg.get("review_disable_external", True))):
        external_case_kinds = _string_set(cfg.get("external_case_kinds", []))
        external_source_events = _string_set(cfg.get("external_source_events", []))
        min_priority = max(1, int(cfg.get("external_min_priority", 4)))
        priority = int(case.get("priority") or 0)
        external_voi_floor = 0.8 if review_only else 0.62
        external_research_value = float(routing_context.get("external_research_value") or 0.0)
        if priority >= min_priority and case_kind in external_case_kinds:
            if case_kind == "cross_context_research" or bool(source_events & external_source_events) or external_research_value >= external_voi_floor:
                conditional_roles.append("external_research_desk")

    return conditional_roles


def _case_context_payload(
    case: Dict[str, Any],
    hypotheses: List[Dict[str, Any]],
    events: List[Dict[str, Any]],
    research_jobs: Sequence[Dict[str, Any]] | None = None,
    context_spine: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    return {
        "case_key": case["case_key"],
        "case_kind": case["case_kind"],
        "title": case["title"],
        "status": case.get("status"),
        "priority": case.get("priority"),
        "routing_context": case.get("routing_context", {}),
        "summary": case.get("summary"),
        "case_thesis": case.get("case_thesis"),
        "source_event_types": case.get("source_event_types", []),
        "scope": case.get("scope", {}),
        "linked_hypotheses": [
            {
                "hypothesis_key": row["hypothesis_key"],
                "title": row["title"],
                "status": row["status"],
                "thesis": row["thesis"],
                "confidence": row.get("last_confidence"),
                "novelty": row.get("last_novelty"),
                "urgency": row.get("last_urgency"),
            }
            for row in hypotheses
        ],
        "recent_case_events": [
            {
                "created_at_utc": row.get("created_at_utc"),
                "event_type": row.get("event_type"),
                "severity": row.get("severity"),
                "title": row.get("title"),
                "body_markdown": row.get("body_markdown"),
            }
            for row in events[:12]
        ],
        "research_jobs": render_research_job_summary(list(research_jobs or [])[:12]),
        "context_summary": (context_spine or {}).get("summary", {}),
        "context_views": (context_spine or {}).get("views", {}),
    }


def _compact_context_rows(rows: Sequence[Dict[str, Any]], *, limit: int, fields: Sequence[str]) -> List[Dict[str, Any]]:
    compact: List[Dict[str, Any]] = []
    for row in list(rows)[:limit]:
        item = {field: row.get(field) for field in fields if row.get(field) is not None}
        if item:
            compact.append(item)
    return compact


def _compact_terminal_prompt_grandchild(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return excerpt(json.dumps(value, sort_keys=True, default=str), 160)


def _compact_terminal_prompt_child(value: Any, *, item_limit: int = 5) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        compact: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= item_limit:
                compact["_truncated_keys"] = max(0, len(value) - item_limit)
                break
            compact[str(key)] = _compact_terminal_prompt_grandchild(item)
        return compact
    if isinstance(value, list):
        compacted = compact_head_tail(list(value), head=2, tail=1)
        items = []
        for item in compacted:
            if isinstance(item, dict) and "_prompt_note" in item:
                items.append({"_truncated_items": str(item["_prompt_note"])})
                continue
            if isinstance(item, dict):
                compact_item: Dict[str, Any] = {}
                for child_idx, (child_key, child_value) in enumerate(item.items()):
                    if child_idx >= item_limit:
                        compact_item["_truncated_keys"] = max(0, len(item) - item_limit)
                        break
                    compact_item[str(child_key)] = _compact_terminal_prompt_grandchild(child_value)
                items.append(compact_item)
                continue
            if isinstance(item, list):
                compact_item = []
                for child_idx, child_value in enumerate(item):
                    if child_idx >= item_limit:
                        compact_item.append({"_truncated_items": max(0, len(item) - item_limit)})
                        break
                    compact_item.append(_compact_terminal_prompt_grandchild(child_value))
                items.append(compact_item)
                continue
            items.append(_compact_terminal_prompt_grandchild(item))
        return items
    return excerpt(json.dumps(value, sort_keys=True, default=str), 160)


def _compact_terminal_prompt_value(value: Any, *, item_limit: int = 8) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        compact: Dict[str, Any] = {}
        child_limit = max(3, item_limit // 2)
        for idx, (key, item) in enumerate(value.items()):
            if idx >= item_limit:
                compact["_truncated_keys"] = max(0, len(value) - item_limit)
                break
            compact[str(key)] = _compact_terminal_prompt_child(item, item_limit=child_limit)
        return compact
    if isinstance(value, list):
        compacted = compact_head_tail(list(value), head=4, tail=3)
        child_limit = max(3, item_limit // 2)
        items = []
        for item in compacted:
            if isinstance(item, dict) and "_prompt_note" in item:
                items.append({"_truncated_items": str(item["_prompt_note"])})
                continue
            items.append(_compact_terminal_prompt_child(item, item_limit=child_limit))
        return items
    return excerpt(json.dumps(value, sort_keys=True, default=str), 240)


def _compact_prompt_value(value: Any, *, depth: int = 2) -> Any:
    if depth <= 0:
        return _compact_terminal_prompt_value(value)
    if isinstance(value, dict):
        key_limit = 14
        compact: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= key_limit:
                compact["_truncated_keys"] = max(0, len(value) - key_limit)
                break
            compact[str(key)] = _compact_prompt_value(item, depth=depth - 1)
        return compact
    if isinstance(value, list):
        compacted = compact_head_tail(list(value), head=4, tail=3)
        items = []
        for item in compacted:
            if isinstance(item, dict) and "_prompt_note" in item:
                items.append({"_truncated_items": str(item["_prompt_note"])})
                continue
            items.append(_compact_prompt_value(item, depth=depth - 1))
        return items
    return value


def _case_snapshot_brief(
    compact_case: Dict[str, Any],
    *,
    linked_hypothesis_limit: int = 4,
    event_limit: int = 5,
    research_job_limit: int = 4,
) -> Dict[str, Any]:
    return {
        "case_key": compact_case.get("case_key"),
        "case_kind": compact_case.get("case_kind"),
        "title": compact_case.get("title"),
        "status": compact_case.get("status"),
        "priority": compact_case.get("priority"),
        "routing_context": compact_case.get("routing_context", {}),
        "summary": compact_case.get("summary"),
        "case_thesis": compact_case.get("case_thesis"),
        "source_event_types": compact_case.get("source_event_types", []),
        "scope": compact_case.get("scope", {}),
        "linked_hypotheses": list(compact_case.get("linked_hypotheses", []) or [])[:linked_hypothesis_limit],
        "recent_case_events": list(compact_case.get("recent_case_events", []) or [])[:event_limit],
        "research_jobs": list(compact_case.get("research_jobs", []) or [])[:research_job_limit],
        "compaction_receipts": list(compact_case.get("compaction_receipts", []) or []),
        "context_summary": compact_case.get("context_summary", {}),
        "context_views": _compact_prompt_value(compact_case.get("context_views", {}), depth=1),
    }


def _case_prompt_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    context_summary = payload.get("context_summary", {}) or {}
    context_views = payload.get("context_views", {}) or {}
    by_kind = context_summary.get("by_kind", {}) or {}
    ordered_hypotheses = rank_prompt_rows(list(payload.get("linked_hypotheses", []) or []), kind="linked_hypotheses")
    ordered_events = rank_prompt_rows(list(payload.get("recent_case_events", []) or []), kind="recent_case_events")
    ordered_jobs = rank_prompt_rows(list(payload.get("research_jobs", []) or []), kind="research_jobs")
    compaction_receipts = [
        prompt_compaction_receipt(kind="linked_hypotheses", total_count=len(payload.get("linked_hypotheses", []) or []), kept_rows=ordered_hypotheses[:5]),
        prompt_compaction_receipt(kind="recent_case_events", total_count=len(payload.get("recent_case_events", []) or []), kept_rows=ordered_events[:6]),
        prompt_compaction_receipt(kind="research_jobs", total_count=len(payload.get("research_jobs", []) or []), kept_rows=ordered_jobs[:5]),
    ]

    def compact_rows(rows: Sequence[Dict[str, Any]], *, head: int, tail: int) -> List[Dict[str, Any]]:
        compacted: List[Dict[str, Any]] = []
        for item in compact_head_tail(list(rows), head=head, tail=tail):
            if isinstance(item, dict) and "_prompt_note" in item:
                compacted.append({"_compression_note": str(item["_prompt_note"])})
            elif isinstance(item, dict):
                compacted.append(item)
        return compacted

    return {
        "case_key": payload.get("case_key"),
        "case_kind": payload.get("case_kind"),
        "title": payload.get("title"),
        "status": payload.get("status"),
        "priority": payload.get("priority"),
        "routing_context": _compact_prompt_value(payload.get("routing_context", {}), depth=2),
        "summary": excerpt(str(payload.get("summary") or ""), 400),
        "case_thesis": excerpt(str(payload.get("case_thesis") or ""), 500),
        "source_event_types": payload.get("source_event_types", []),
        "scope": _compact_prompt_value(payload.get("scope", {}), depth=2),
        "linked_hypotheses": [
            {
                **({"_compression_note": row["_compression_note"]} if row.get("_compression_note") else {}),
                "hypothesis_key": row.get("hypothesis_key"),
                "title": row.get("title"),
                "status": row.get("status"),
                "thesis_excerpt": excerpt(str(row.get("thesis") or ""), 280),
                "confidence": row.get("confidence"),
                "novelty": row.get("novelty"),
                "urgency": row.get("urgency"),
            }
            for row in compact_rows(ordered_hypotheses, head=2, tail=3)
        ],
        "recent_case_events": [
            {
                **({"_compression_note": row["_compression_note"]} if row.get("_compression_note") else {}),
                "created_at_utc": row.get("created_at_utc"),
                "event_type": row.get("event_type"),
                "severity": row.get("severity"),
                "title": row.get("title"),
                "body_excerpt": excerpt(str(row.get("body_markdown") or ""), 220),
            }
            for row in compact_rows(ordered_events, head=3, tail=3)
        ],
        "research_jobs": [
            {
                **({"_compression_note": row["_compression_note"]} if row.get("_compression_note") else {}),
                "job_key": row.get("job_key"),
                "job_kind": row.get("job_kind"),
                "status": row.get("status"),
                "title": row.get("title"),
                "summary": excerpt(str(row.get("summary") or ""), 220),
            }
            for row in compact_rows(ordered_jobs, head=3, tail=2)
        ],
        "compaction_receipts": compaction_receipts,
        "context_summary": {
            "node_count": context_summary.get("node_count"),
            "edge_count": context_summary.get("edge_count"),
            "family_count": context_summary.get("family_count"),
            "kind_counts": {kind: len(items or []) for kind, items in by_kind.items() if items},
            "featured_nodes": _compact_context_rows(
                context_summary.get("featured_nodes", []) or [],
                limit=6,
                fields=("kind", "title", "status", "importance", "hotness", "updated_at_utc"),
            ),
            "family_summaries": _compact_context_rows(
                context_summary.get("family_summaries", []) or [],
                limit=4,
                fields=("family_key", "kind", "title", "member_count", "hotness", "summary"),
            ),
        },
        "context_views": {
            "patterns": _compact_context_rows(context_views.get("patterns", []) or [], limit=4, fields=("title", "summary", "status")),
            "failure_modes": _compact_context_rows(context_views.get("failure_modes", []) or [], limit=4, fields=("title", "summary", "status")),
            "scenario_runs": _compact_context_rows(context_views.get("scenario_runs", []) or [], limit=4, fields=("title", "summary", "status")),
            "scenario_triggers": _compact_context_rows(context_views.get("scenario_triggers", []) or [], limit=6, fields=("title", "summary", "status")),
            "publications": _compact_context_rows(context_views.get("publications", []) or [], limit=4, fields=("title", "summary", "status")),
            "relation_counts": context_views.get("relation_counts", {}),
        },
    }


_CASE_REASONING_EVENT_TYPES = {
    "analysis_completed",
    "case_review_completed",
    "flow_regime_change",
    "frontier_report_written",
    "indicator_update",
    "macro_update",
    "operator_ping",
    "position_update",
    "price_move",
    "publication_written",
    "research_job_completed",
}


def _case_reasoning_events(*, case_key: str, storage: Storage, program) -> List[Dict[str, Any]]:
    rows = storage.load_case_events(case_key, limit=max(8, int(program.cases["max_case_events"]) * 3))
    filtered = [row for row in rows if str(row.get("event_type") or "") in _CASE_REASONING_EVENT_TYPES]
    return filtered[: int(program.cases["max_case_events"])]


def _case_research_job_context(
    *,
    case_key: str,
    run_id: str | None,
    storage: Storage,
    program,
    mandate_program: MandateProgram | None = None,
    truth_anchor: Dict[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    research_cfg = _mandate_research_jobs_cfg(program, mandate_program)
    rows = storage.load_case_research_jobs(case_key, limit=max(8, int(research_cfg.get("max_case_jobs", 16)) * 3))
    filtered: List[Dict[str, Any]] = []
    for row in rows:
        status = str(row.get("status") or "")
        if status in {"failed", "cancelled"}:
            continue
        if status in {"queued", "running"} and run_id and str(row.get("source_run_id") or "") != str(run_id):
            continue
        if status == "completed" and not any(row.get(field) for field in ("summary", "report_json_path", "report_md_path")):
            continue
        if truth_anchor and row.get("truth_anchor"):
            stored_anchor = row.get("truth_anchor") or {}
            if any(stored_anchor.get(key) != truth_anchor.get(key) for key in ("position_state_hash", "decision_gate_hash") if stored_anchor.get(key) and truth_anchor.get(key)):
                continue
        filtered.append(row)
    return filtered[: int(research_cfg.get("max_case_jobs", 16))]


def _case_forum_markdown(*, case: Dict[str, Any], storage: Storage, program, truth_anchor: Dict[str, Any] | None = None) -> str:
    posts = storage.load_case_posts(case["case_key"], limit=int(program.cases["max_case_posts"]))
    events = _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program)
    hypotheses = storage.load_case_hypotheses(
        case["case_key"],
        limit=int(program.cases["max_case_hypotheses"]),
        truth_anchor=truth_anchor,
    )
    return render_forum_snapshot(posts, hypotheses, recent_events=events)


def _apply_case_scout_round(
    storage: Storage,
    run_id: str,
    case_key: str,
    round_name: str,
    reports: Dict[str, Dict[str, Any]],
    *,
    truth_anchor: Dict[str, Any] | None = None,
) -> List[str]:
    linked: List[str] = []
    for role_name, report in reports.items():
        for observation in report.get("observations", []):
            storage.add_forum_post(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                post_type="observation",
                hypothesis_key=None,
                title=observation["title"],
                body_markdown=observation["body_markdown"],
                confidence=observation.get("confidence"),
                novelty=observation.get("novelty"),
                urgency=observation.get("urgency"),
                cited_sources=observation.get("cited_sources", []),
                questions=observation.get("questions", []),
                case_key=case_key,
            )
        for candidate in report.get("candidate_hypotheses", []):
            hypothesis_key = storage.upsert_hypothesis(
                run_id=run_id,
                title=candidate["title"],
                thesis=candidate["thesis"],
                venue_scope=candidate.get("venue_scope", []),
                expression_preferences=candidate.get("expression_preferences", []),
                confidence=float(candidate.get("confidence", 0.0)),
                novelty=float(candidate.get("novelty", 0.0)),
                urgency=float(candidate.get("urgency", 0.0)),
                support=candidate.get("supporting_evidence", []),
                counter=candidate.get("counter_evidence", []),
                next_review_at_utc=candidate.get("next_review_at_utc"),
                status="watch" if not candidate.get("should_escalate_now") else "proposal",
                truth_anchor=truth_anchor,
            )
            linked.append(hypothesis_key)
            storage.add_forum_post(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                post_type="hypothesis",
                hypothesis_key=hypothesis_key,
                title=candidate["title"],
                body_markdown=candidate["thesis"] + "\n\nWhy now: " + candidate["why_now"],
                confidence=candidate.get("confidence"),
                novelty=candidate.get("novelty"),
                urgency=candidate.get("urgency"),
                cited_sources=candidate.get("cited_sources", []),
                questions=candidate.get("follow_up_questions", []),
                case_key=case_key,
            )
        for request in report.get("indicator_requests", []):
            storage.add_forum_post(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                post_type="indicator_request",
                hypothesis_key=request.get("hypothesis_key"),
                title=request["title"],
                body_markdown=request["objective"] + "\n\nScope: " + request["scope_markdown"],
                confidence=request.get("confidence"),
                novelty=request.get("novelty"),
                urgency=request.get("urgency"),
                cited_sources=request.get("cited_sources", []),
                questions=request.get("questions", []),
                case_key=case_key,
            )
        for request in report.get("analysis_requests", []):
            storage.add_forum_post(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                post_type="analysis_request",
                hypothesis_key=request.get("hypothesis_key"),
                title=request["title"],
                body_markdown=request["objective"] + "\n\nScope: " + request["scope_markdown"],
                confidence=None,
                novelty=None,
                urgency=float(request.get("priority", 1)),
                cited_sources=request.get("cited_sources", []),
                questions=list(request.get("preferred_methods", [])),
                case_key=case_key,
            )
    return _union_preserve(linked)


def _apply_case_follow_up_round(storage: Storage, run_id: str, case_key: str, round_name: str, reports: Dict[str, Dict[str, Any]]) -> None:
    for role_name, report in reports.items():
        for reply in report.get("replies", []):
            storage.add_forum_post(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                post_type=reply["stance"],
                hypothesis_key=reply["hypothesis_key"],
                title=reply["title"],
                body_markdown=reply["body_markdown"],
                confidence=reply.get("confidence"),
                novelty=reply.get("novelty"),
                urgency=reply.get("urgency"),
                cited_sources=reply.get("cited_sources", []),
                questions=reply.get("questions", []),
                case_key=case_key,
            )
        for vote in report.get("votes", []):
            storage.add_ballot(
                run_id=run_id,
                round_name=round_name,
                role=role_name,
                hypothesis_key=vote["hypothesis_key"],
                stance=vote["vote"],
                confidence=float(vote.get("confidence", 0.0)),
                rationale=vote["rationale"],
                case_key=case_key,
            )


def _editor_round_summary(editor_rounds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    summary: List[Dict[str, Any]] = []
    for item in editor_rounds:
        output = item["output"]
        summary.append(
            {
                "round_name": item["round_name"],
                "summary": output.get("summary"),
                "debate_state": output.get("debate_state"),
                "continue_dialogue": output.get("continue_dialogue"),
                "selected_follow_up_roles": output.get("selected_follow_up_roles", []),
                "proposal_readiness": output.get("proposal_readiness"),
                "publication_candidate": output.get("publication_candidate"),
                "key_themes": [excerpt(str(theme), 180) for theme in list(output.get("key_themes", []) or [])[:4]],
                "follow_up_questions": [excerpt(str(item), 180) for item in list(output.get("follow_up_questions", []) or [])[:3]],
            }
        )
    return summary


def _expert_round_summary(expert_rounds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def summarize_round_report(report: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "summary": report.get("summary"),
            "observations": [
                {
                    "title": item.get("title"),
                    "confidence": item.get("confidence"),
                    "novelty": item.get("novelty"),
                    "urgency": item.get("urgency"),
                }
                for item in report.get("observations", [])[:4]
            ],
            "candidate_hypotheses": [
                {
                    "title": item.get("title"),
                    "why_now": excerpt(str(item.get("why_now") or ""), 180),
                    "confidence": item.get("confidence"),
                    "novelty": item.get("novelty"),
                    "urgency": item.get("urgency"),
                    "should_escalate_now": item.get("should_escalate_now"),
                    "venue_scope": list(item.get("venue_scope", []) or [])[:3],
                    "expression_preferences": [excerpt(str(pref), 140) for pref in list(item.get("expression_preferences", []) or [])[:3]],
                }
                for item in report.get("candidate_hypotheses", [])[:3]
            ],
            "replies": [
                {
                    "hypothesis_key": item.get("hypothesis_key"),
                    "stance": item.get("stance"),
                    "title": item.get("title"),
                    "confidence": item.get("confidence"),
                }
                for item in report.get("replies", [])[:4]
            ],
            "votes": [
                {
                    "hypothesis_key": item.get("hypothesis_key"),
                    "vote": item.get("vote"),
                    "confidence": item.get("confidence"),
                    "rationale": excerpt(str(item.get("rationale") or ""), 140),
                }
                for item in report.get("votes", [])[:4]
            ],
            "indicator_requests": [
                {
                    "title": item.get("title"),
                    "objective": excerpt(str(item.get("objective") or ""), 180),
                    "label_namespace": item.get("label_namespace"),
                    "priority": item.get("priority"),
                }
                for item in report.get("indicator_requests", [])[:2]
            ],
            "analysis_requests": [
                {
                    "title": item.get("title"),
                    "objective": excerpt(str(item.get("objective") or ""), 180),
                    "priority": item.get("priority"),
                    "data_sources": list(item.get("data_sources", []) or [])[:4],
                }
                for item in report.get("analysis_requests", [])[:2]
            ],
        }

    return [
        {
            "round_name": item["round_name"],
            "roles": item["roles"],
            "failures": item["failures"],
            "reports": {role: summarize_round_report(report) for role, report in item["reports"].items()},
        }
        for item in expert_rounds
    ]


def _case_chief_input_summary(expert_rounds: List[Dict[str, Any]], editor_rounds: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "expert_rounds": _expert_round_summary(expert_rounds),
        "editor_rounds": _editor_round_summary(editor_rounds),
    }


def _case_role_evidence_brief(
    *,
    role_name: str,
    case_payload: Dict[str, Any],
    packet: Dict[str, Any],
    trigger_report: Dict[str, Any],
    analysis_reports: Sequence[Dict[str, Any]] | None = None,
    research_jobs: Sequence[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    compact_case = _case_prompt_payload(case_payload)
    packet_focus = _role_packet_view(packet, role_name)
    role_focus = packet_focus.get("role_focus") or {"role": role_name}
    packet_focus_payload = {key: value for key, value in packet_focus.items() if key != "role_focus"}
    return {
        "briefing_contract": {
            "version": "case_role_evidence_brief_v1",
            "role": role_name,
            "purpose": (
                "Role-local evidence bundle for this case. "
                "Prefer this briefing over repeated broad packet reads. Use artifact access only when escalation truly needs it."
            ),
        },
        "case_snapshot": _case_snapshot_brief(compact_case),
        "role_focus": role_focus,
        "packet_focus": _compact_prompt_value(packet_focus_payload, depth=2),
        "analysis_summary": _compact_prompt_value(_analysis_result_summary(list(analysis_reports or [])), depth=2),
        "research_job_summary": _compact_research_job_prompt_summary(list(research_jobs or [])),
        "trigger_summary": _compact_prompt_value(trigger_report, depth=2),
    }


def _case_chief_briefing(
    *,
    case_payload: Dict[str, Any],
    packet: Dict[str, Any],
    analysis_reports: List[Dict[str, Any]],
    case_jobs: Sequence[Dict[str, Any]],
    skeptic_output: Dict[str, Any] | None,
    editor_output: Dict[str, Any] | None,
    expert_rounds: List[Dict[str, Any]],
    editor_rounds: List[Dict[str, Any]],
    trigger_report: Dict[str, Any],
) -> Dict[str, Any]:
    compact_case = _case_prompt_payload(case_payload)
    key_observations: List[Dict[str, Any]] = []
    escalated_hypotheses: List[Dict[str, Any]] = []
    vote_tensions: List[Dict[str, Any]] = []
    for round_item in _expert_round_summary(expert_rounds):
        round_name = round_item.get("round_name")
        roles = list(round_item.get("roles", []) or [])
        for role_name, report in (round_item.get("reports") or {}).items():
            for observation in list(report.get("observations", []) or [])[:2]:
                key_observations.append(
                    {
                        "round_name": round_name,
                        "role": role_name,
                        "roles_in_round": roles,
                        "title": observation.get("title"),
                        "confidence": observation.get("confidence"),
                        "urgency": observation.get("urgency"),
                    }
                )
            for candidate in list(report.get("candidate_hypotheses", []) or [])[:2]:
                escalated_hypotheses.append(
                    {
                        "round_name": round_name,
                        "role": role_name,
                        "title": candidate.get("title"),
                        "should_escalate_now": candidate.get("should_escalate_now"),
                        "confidence": candidate.get("confidence"),
                        "novelty": candidate.get("novelty"),
                        "urgency": candidate.get("urgency"),
                        "why_now": candidate.get("why_now"),
                    }
                )
            for vote in list(report.get("votes", []) or [])[:2]:
                vote_tensions.append(
                    {
                        "round_name": round_name,
                        "role": role_name,
                        "hypothesis_key": vote.get("hypothesis_key"),
                        "vote": vote.get("vote"),
                        "confidence": vote.get("confidence"),
                    }
                )
    return {
        "briefing_contract": {
            "version": "case_chief_briefing_v1",
            "purpose": (
                "Compact, decision-ready synthesis for chief_strategist. "
                "Use artifact access for full dossier, context spine, or raw role outputs only when needed."
            ),
        },
        "case_snapshot": _case_snapshot_brief(compact_case),
        "packet_focus": _compact_prompt_value(_role_packet_view(packet, "chief_strategist"), depth=2),
        "analysis_summary": _compact_prompt_value(_analysis_result_summary(analysis_reports), depth=2),
        "research_job_summary": _compact_research_job_prompt_summary(case_jobs),
        "skeptic_summary": _compact_prompt_value(skeptic_output or {}, depth=1),
        "editor_summary": _compact_prompt_value(editor_output or {}, depth=1),
        "debate_summary": {
            "expert_round_count": len(expert_rounds),
            "editor_round_count": len(editor_rounds),
            "key_observations": key_observations[:8],
            "escalated_hypotheses": escalated_hypotheses[:6],
            "vote_tensions": vote_tensions[:8],
        },
        "trigger_summary": _compact_prompt_value(trigger_report, depth=2),
    }


def _editor_briefing(
    *,
    case_payload: Dict[str, Any],
    packet: Dict[str, Any],
    analysis_reports: Sequence[Dict[str, Any]],
    research_jobs: Sequence[Dict[str, Any]],
    skeptic_output: Dict[str, Any] | None,
    expert_rounds: List[Dict[str, Any]],
    editor_rounds: List[Dict[str, Any]],
    trigger_report: Dict[str, Any],
) -> Dict[str, Any]:
    compact_case = _case_prompt_payload(case_payload)
    return {
        "briefing_contract": {
            "version": "editor_briefing_v1",
            "purpose": (
                "Frozen synthesis bundle for research_editor. "
                "Integrate the expert desks from the compact evidence view instead of re-reading the broad packet."
            ),
        },
        "case_snapshot": _case_snapshot_brief(compact_case),
        "packet_focus": _compact_prompt_value(_role_packet_view(packet, "research_editor"), depth=2),
        "expert_round_summary": _compact_prompt_value(_case_chief_input_summary(expert_rounds, editor_rounds), depth=1),
        "skeptic_summary": _compact_prompt_value(skeptic_output or {}, depth=1),
        "analysis_summary": _compact_prompt_value(_analysis_result_summary(list(analysis_reports)), depth=2),
        "research_job_summary": _compact_research_job_prompt_summary(list(research_jobs)),
        "trigger_summary": _compact_prompt_value(trigger_report, depth=2),
    }


def _desk_chief_briefing(
    *,
    packet: Dict[str, Any],
    trigger_report: Dict[str, Any],
    case_report_summaries: Sequence[Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
    desk_research_jobs: Sequence[Dict[str, Any]],
    synthesis_state: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "briefing_contract": {
            "version": "desk_chief_briefing_v1",
            "purpose": (
                "Desk-wide synthesis bundle for chief_strategist. "
                "Reason from the compact operating state plus case reports; consult raw artifacts only for real escalations."
            ),
        },
        "desk_snapshot": {
            "case_count": len(list(case_report_summaries)),
            "packet_focus": _compact_prompt_value(_role_packet_view(packet, "chief_strategist"), depth=2),
            "trigger_summary": _compact_prompt_value(trigger_report, depth=2),
        },
        "case_reports": list(case_report_summaries),
        "analysis_summary": _compact_prompt_value(_analysis_result_summary(list(analysis_reports)), depth=2),
        "research_job_summary": _compact_research_job_prompt_summary(list(desk_research_jobs)),
        "synthesis_state": _compact_prompt_value(synthesis_state, depth=2),
    }


def _memory_update_briefing(
    *,
    packet: Dict[str, Any],
    final_chief_output: Dict[str, Any],
    case_report_summaries: Sequence[Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
    desk_research_jobs: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "briefing_contract": {
            "version": "memory_update_briefing_v1",
            "purpose": (
                "Compact memory update bundle for memory_curator. "
                "Update institutional memory from the desk decision and case outcomes, not from redundant raw packet bulk."
            ),
        },
        "packet_focus": _compact_prompt_value(_role_packet_view(packet, "memory_curator"), depth=2),
        "desk_brief": _compact_prompt_value(final_chief_output, depth=1),
        "case_reports": list(case_report_summaries),
        "analysis_summary": _compact_prompt_value(_analysis_result_summary(list(analysis_reports)), depth=2),
        "research_job_summary": _compact_research_job_prompt_summary(list(desk_research_jobs)),
    }


def _compact_research_job_prompt_summary(rows: Sequence[Dict[str, Any]], *, head: int = 3, tail: int = 2) -> List[Dict[str, Any]]:
    compacted: List[Dict[str, Any]] = []
    for row in compact_head_tail(list(rows), head=head, tail=tail):
        if isinstance(row, dict) and "_prompt_note" in row:
            compacted.append({"_compression_note": str(row["_prompt_note"])})
            continue
        compacted.append(
            {
                "job_key": row.get("job_key"),
                "job_kind": row.get("job_kind"),
                "status": row.get("status"),
                "priority": row.get("priority"),
                "title": row.get("title"),
                "summary": excerpt(str(row.get("summary") or row.get("objective") or ""), 220),
                "requested_by_roles": list(row.get("requested_by_roles", []) or [])[:3],
                "report_json_path": row.get("report_json_path"),
                "report_md_path": row.get("report_md_path"),
            }
        )
    return compacted


def _selected_follow_up_roles(
    editor_output: Dict[str, Any],
    available_roles: Sequence[Tuple[str, Path]],
    *,
    limit: int,
) -> List[Tuple[str, Path]]:
    desired = [str(item).strip() for item in editor_output.get("selected_follow_up_roles", []) if str(item).strip()]
    role_map = {role: path for role, path in available_roles}
    ordered: List[Tuple[str, Path]] = []
    seen: set[str] = set()
    for role_name in desired:
        if role_name in seen:
            continue
        role_prompt_path = role_map.get(role_name)
        if role_prompt_path is None:
            continue
        seen.add(role_name)
        ordered.append((role_name, role_prompt_path))
    if ordered:
        return ordered[:limit]
    return list(available_roles)[:limit]


def _actionable_proposals(chief_output: Dict[str, Any]) -> List[Dict[str, Any]]:
    actionable = {"buy", "sell", "structure", "hedge", "reduce", "close", "roll"}
    return [item for item in chief_output.get("ranked_proposals", []) if str(item.get("action")) in actionable]


def _case_status_from_decision(decision: str) -> str:
    return {
        "escalate": "escalated",
        "monitor": "watch",
        "sleep": "sleeping",
    }.get(decision, "watch")


def _position_awareness_signature(position_awareness: Dict[str, Any]) -> Dict[str, Any]:
    aggregate = (position_awareness.get("aggregate") or {}) if isinstance(position_awareness, dict) else {}

    def venue_signature(label: str) -> Dict[str, Any]:
        payload = (position_awareness.get(label) or {}) if isinstance(position_awareness, dict) else {}
        summary = payload.get("summary") or {}
        return {
            "enabled": bool(payload.get("enabled")),
            "required": bool(payload.get("required")),
            "available": bool(payload.get("available")),
            "state_hash": payload.get("state_hash"),
            "observation_ready": summary.get("observation_ready"),
            "execution_ready": summary.get("execution_ready"),
            "orders_count": summary.get("orders_count"),
            "positions_count": summary.get("positions_count"),
        }

    return {
        "aggregate": {
            "ready": aggregate.get("ready"),
            "observation_ready": aggregate.get("observation_ready"),
            "execution_ready": aggregate.get("execution_ready"),
            "decision_safe": aggregate.get("decision_safe"),
            "required_available": aggregate.get("required_available"),
            "required_observation_ready": aggregate.get("required_observation_ready"),
            "completeness_state": aggregate.get("completeness_state"),
            "unlock_state": aggregate.get("unlock_state"),
            "position_state_hash": aggregate.get("position_state_hash"),
        },
        "position_backend": venue_signature("position_backend"),
    }


def _revalidate_position_awareness(*, data_sources, program, packet: Dict[str, Any], phase: str) -> None:
    expected = _position_awareness_signature(packet.get("position_awareness_pack", {}) or {})
    current = fetch_position_awareness(data_sources, program)
    observed = _position_awareness_signature(current)
    if observed == expected:
        return
    expected_hash = sha256_text(canonical_json(expected))
    observed_hash = sha256_text(canonical_json(observed))
    raise CycleInvalidated(
        (
            f"position awareness changed during {phase}: "
            f"expected_hash={expected_hash} observed_hash={observed_hash} "
            f"expected_ready={expected['aggregate'].get('ready')} observed_ready={observed['aggregate'].get('ready')}"
        ),
        reason="position_awareness_changed",
        expected_state=expected,
        current_state=observed,
    )


def _summarize_case_report(case_manifest: Dict[str, Any]) -> Dict[str, Any]:
    chief = case_manifest["case_output"]
    latest_editor = (case_manifest.get("editor_rounds") or [{}])[-1].get("output", {})
    return {
        "case_key": case_manifest["case_key"],
        "case_kind": case_manifest["case_kind"],
        "title": case_manifest["title"],
        "status": case_manifest["status"],
        "priority": case_manifest["priority"],
        "linked_hypotheses": case_manifest.get("linked_hypotheses", []),
        "executive_summary": chief.get("executive_summary"),
        "provisional_truth_summary": chief.get("provisional_truth_summary"),
        "cycle_decision": chief.get("cycle_decision"),
        "recommended_sleep_seconds": chief.get("recommended_sleep_seconds"),
        "ranked_proposals": chief.get("ranked_proposals", []),
        "adjudications": chief.get("adjudications", []),
        "process_findings": chief.get("process_findings", []),
        "editor_summary": latest_editor.get("summary"),
        "editor_debate_state": latest_editor.get("debate_state"),
        "editor_publication_candidate": latest_editor.get("publication_candidate"),
        "analysis_reports": _analysis_result_summary(case_manifest.get("analysis_reports", [])),
        "expert_round_failures": case_manifest.get("expert_round_failures", []),
    }


def _sanitize_chief_forecast_contracts(
    chief_output: Dict[str, Any],
    *,
    scope_label: str,
) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for idx, raw in enumerate(list(chief_output.get("forecast_contracts", []) or [])):
        try:
            accepted.append(normalize_forecast_contract(raw))
        except Exception as exc:
            rejected.append(
                {
                    "contract_index": idx,
                    "question": str(raw.get("question") or "").strip(),
                    "prediction": str(raw.get("prediction") or "").strip(),
                    "owner_role": str(raw.get("owner_role") or "").strip() or "chief_strategist",
                    "error": str(exc),
                    "contract": raw,
                }
            )
    sanitized = dict(chief_output)
    sanitized["forecast_contracts"] = accepted
    if rejected:
        evidence = []
        for item in rejected[:4]:
            label = item["question"] or f"contract_{item['contract_index'] + 1}"
            evidence.append(f"{label}: {item['error']}")
        process_findings = list(sanitized.get("process_findings", []) or [])
        process_findings.append(
            {
                "title": f"Rejected non-settleable forecast contracts in {scope_label}",
                "finding": (
                    f"{len(rejected)} forecast contract(s) were rejected because they were not machine-settleable. "
                    "The accepted desk record preserves only contracts that can be deterministically settled later."
                ),
                "evidence": evidence,
                "recommended_action": "tighten_settlement_contracts",
                "publication_candidate": False,
            }
        )
        sanitized["process_findings"] = process_findings
    return sanitized, rejected


def _run_case(
    *,
    storage: Storage,
    repo: Path,
    program,
    data_sources,
    policy: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    schema_paths: Dict[str, Path],
    run_id: str,
    run_dir: Path,
    packet: Dict[str, Any],
    directive_text: str,
    trigger_report: Dict[str, Any],
    case: Dict[str, Any],
    mandate_program: MandateProgram | None = None,
    mandate_key: str | None = None,
    progress_hook: Callable[[Dict[str, Any]], None] | None = None,
) -> Dict[str, Any]:
    case_dir = ensure_dir(run_dir / "cases" / stable_key(case["case_key"], case["title"], max_slug_len=40))
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    web_roles = _web_search_roles(policy)
    directive_chars = int(program.prompting.get("operator_directive_chars", 6000))
    packet_truth_anchor = truth_anchor_from_packet(packet)
    available_roles = _case_roles(program, case, role_prompt_paths, trigger_report, mandate_program)
    research_job_cfg = _mandate_research_jobs_cfg(program, mandate_program)
    async_external_research = bool(research_job_cfg.get("enabled", False)) and bool(
        research_job_cfg.get("queue_external_research", True)
    )
    wants_external_research = any(role == "external_research_desk" for role, _ in available_roles)
    inline_roles = [(role, path) for role, path in available_roles if not (async_external_research and role == "external_research_desk")]
    available_roles = inline_roles
    if not available_roles:
        raise RuntimeError(f"no enabled case roles available for {case['case_key']}")
    follow_up_role_limit = max(
        1,
        _mandate_execution_int(
            mandate_program,
            "max_follow_up_roles",
            int(program.dialogue.get("max_follow_up_roles_per_round", len(available_roles))),
        ),
    )
    _revalidate_position_awareness(
        data_sources=data_sources,
        program=program,
        packet=packet,
        phase=f"case_start:{case['case_key']}",
    )
    current_snapshot = storage.load_memory_snapshot(
        max_hypotheses=int(program.memory["max_active_hypotheses"]),
        max_posts=int(program.forum["max_context_posts"]),
        max_notes=int(program.memory["max_memory_notes"]),
        max_docket=int(program.memory["max_docket_items"]),
        max_cases=int(program.cases["max_open_cases"]),
        truth_anchor=packet_truth_anchor,
    )
    global_memory_digest = storage.render_memory_digest(current_snapshot)
    case_posts = storage.load_case_posts(case["case_key"], limit=int(program.cases["max_case_posts"]))
    case_events = _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program)
    case_hypotheses = storage.load_case_hypotheses(
        case["case_key"],
        limit=int(program.cases["max_case_hypotheses"]),
        truth_anchor=packet_truth_anchor,
    )
    case_research_jobs = _case_research_job_context(
        case_key=case["case_key"],
        run_id=run_id,
        storage=storage,
        program=program,
        mandate_program=mandate_program,
        truth_anchor=packet_truth_anchor,
    )
    case_context_spine = storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"]))
    case_forum = render_forum_snapshot(case_posts, case_hypotheses, recent_events=case_events)
    case_payload = _case_context_payload(case, case_hypotheses, case_events, case_research_jobs, case_context_spine)
    mandate_payload = _mandate_section_payload(mandate_program)
    task_program_bundle = prepare_task_program_bundle(
        run_dir=case_dir,
        program=program,
        mandate_program_path=(mandate_program.path if mandate_program is not None else None),
    )
    task_program_paths = tuple(task_program_bundle["task_program_paths"])

    def _case_sections(
        role_name: str,
        phase: str,
        *,
        forum_context: str | None = None,
        payload: Dict[str, Any] | None = None,
        context_spine: Dict[str, Any] | None = None,
        memory_digest: str | None = None,
        extra: List[Tuple[str, Any]] | None = None,
    ) -> List[Tuple[str, Any]]:
        forum_text = forum_context or case_forum or "# Case Forum\n\nNo prior case posts yet."
        memory_text = memory_digest or global_memory_digest
        dossier_payload = payload or case_payload
        prompt_payload = _case_prompt_payload(dossier_payload)
        context_payload = context_spine or case_context_spine
        role_evidence_brief = _case_role_evidence_brief(
            role_name=role_name,
            case_payload=dossier_payload,
            packet=packet,
            trigger_report=trigger_report,
        )
        artifact_stem = f"{phase.replace(':', '_')}__{role_name}"
        forum_context_path = case_dir / f"{artifact_stem}_forum_context.md"
        memory_digest_path = case_dir / f"{artifact_stem}_memory_digest.md"
        case_dossier_path = case_dir / f"{artifact_stem}_case_dossier.json"
        context_spine_path = case_dir / f"{artifact_stem}_context_spine.json"
        write_text(forum_context_path, forum_text)
        write_text(memory_digest_path, memory_text)
        write_json(case_dossier_path, dossier_payload)
        write_json(context_spine_path, context_payload)
        storage.record_context_snapshot(
            scope_kind="case",
            scope_key=case["case_key"],
            source_run_id=run_id,
            snapshot_json_path=context_spine_path,
            snapshot_sha256=hash_file(context_spine_path),
            summary=(context_payload or {}).get("summary", {}),
        )
        artifact_access = _prompt_artifact_access(
            run_dir=run_dir,
            packet_path=run_dir / "research_packet.json",
            forum_context_path=forum_context_path,
            memory_digest_path=memory_digest_path,
            case_dir=case_dir,
            extra_artifacts={
                "case_dossier_json": case_dossier_path,
                "context_spine_json": context_spine_path,
                "trigger_report_json": run_dir / "trigger_report.json",
            },
        )
        sections: List[Tuple[str, Any]] = [
            ("MANDATE JSON", mandate_payload),
            ("PHASE JSON", {"round": phase, "role": role_name, "mode": "case", "case_key": case["case_key"], "case_kind": case["case_kind"], "mission": "Advance only this case with scarce, evidence-backed updates."}),
            ("OPERATOR DIRECTIVE", directive_text),
            ("SOURCE POLICY JSON", _source_policy(policy)),
            ("ARTIFACT ACCESS JSON", artifact_access),
            ("CASE DOSSIER JSON", prompt_payload),
            ("ROLE EVIDENCE BRIEF JSON", role_evidence_brief),
        ]
        if role_name in {"research_skeptic", "external_research_desk"}:
            sections.append(("FORUM CONTEXT MARKDOWN", forum_text))
        if extra:
            sections.extend(extra)
        return sections

    def _run_role_set(round_name: str, builder, *, selected_roles: Sequence[Tuple[str, Path]] | None = None):
        outputs: Dict[str, Dict[str, Any]] = {}
        metas: Dict[str, Dict[str, Any]] = {}
        failures: List[Dict[str, Any]] = []
        roles = list(selected_roles or available_roles)
        role_sections: Dict[str, List[Tuple[str, Any]]] = {}

        # Build all storage-backed prompt sections on the owning thread before
        # fan-out. Storage wraps a single SQLite connection and must not be
        # touched from case worker threads.
        for role_name, _role_prompt_path in roles:
            role_sections[role_name] = list(builder(role_name))

        def job(role_name: str, role_prompt_path: Path):
            _emit_progress(
                progress_hook,
                run_id=run_id,
                stage=f"{round_name}:running:{role_name}",
                current_case_key=case["case_key"],
                current_case_title=case["title"],
            )
            data, meta = run_agent_role(
                program=program,
                repo_root=repo,
                role_name=role_name,
                artifact_stem=f"{round_name}__{case['case_key'].replace(':', '_')}__{role_name}",
                system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
                role_prompt_path=role_prompt_path,
                research_program_path=program.constitution_prompt_path(),
                task_program_paths=task_program_paths,
                schema_path=schema_paths["expert"],
                model=_role_model(policy, role_name),
                fallback_models=_role_fallback_models(policy, role_name),
                reasoning_effort=_role_reasoning_effort(policy, role_name),
                approval_policy=_role_approval_policy(policy, role_name),
                sandbox_mode=_role_sandbox_mode(policy, role_name),
                web_search_enabled=role_name in web_roles,
                js_repl_node_path=policy.get("js_repl_node_path"),
                run_dir=case_dir,
                context_sections=role_sections[role_name],
                prompt_limits=_prompt_limits(policy, directive_chars, role_name, mandate_program),
                timeout_sec=_role_timeout_sec(policy, role_name, mandate_program),
                lease_root=lease_root,
                process_owner={"kind": "run", "key": run_id},
                heartbeat_sec=max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
                heartbeat_callback=lambda update, role_name=role_name: _emit_progress(
                    progress_hook,
                    run_id=run_id,
                    stage=f"{round_name}:running:{role_name}",
                    current_case_key=case["case_key"],
                    current_case_title=case["title"],
                    **_role_heartbeat_progress(update),
                ),
            )
            return role_name, data, meta

        with ThreadPoolExecutor(
            max_workers=max(1, _mandate_execution_int(mandate_program, "max_parallel_roles", int(policy.get("max_parallel_roles", 3))))
        ) as pool:
            future_roles = {
                pool.submit(job, role_name, role_prompt_path): role_name
                for role_name, role_prompt_path in roles
            }
            for future in as_completed(future_roles):
                role_name = future_roles[future]
                try:
                    role_name, data, meta = future.result()
                except Exception as exc:
                    error_text = f"{type(exc).__name__}: {exc}"
                    storage.record_event(
                        run_id=run_id,
                        event_type="case_role_failed",
                        severity="elevated",
                        title=f"Case role failed: {role_name}",
                        body_markdown=error_text,
                        payload={
                            "case_key": case["case_key"],
                            "round_name": round_name,
                            "role_name": role_name,
                            "error": error_text,
                        },
                        case_key=case["case_key"],
                    )
                    failures.append(
                        {
                            "role_name": role_name,
                            "round_name": round_name,
                            "error": error_text,
                        }
                    )
                    _emit_progress(
                        progress_hook,
                        run_id=run_id,
                        stage=f"{round_name}:failed:{role_name}",
                        current_case_key=case["case_key"],
                        current_case_title=case["title"],
                    )
                    continue
                outputs[role_name] = data
                metas[role_name] = meta
                _record_role_execution(storage=storage, run_id=run_id, role_name=role_name, metadata=meta, case_key=case["case_key"])
                _emit_progress(
                    progress_hook,
                    run_id=run_id,
                    stage=f"{round_name}:completed:{role_name}",
                    current_case_key=case["case_key"],
                    current_case_title=case["title"],
                )
        if not outputs:
            raise RuntimeError(f"all case roles failed during {round_name}")
        return outputs, metas, failures

    expert_round1, expert_round1_meta, expert_round1_failures = _run_role_set(
        "case_round1",
        lambda role_name: _case_sections(role_name, "case_round1"),
    )
    write_json(case_dir / "expert_round1.json", expert_round1)
    write_json(case_dir / "expert_round1_meta.json", expert_round1_meta)
    linked_hypotheses = _union_preserve(
        case.get("linked_hypotheses", [])
        + _apply_case_scout_round(
            storage,
            run_id,
            case["case_key"],
            "case_round1",
            expert_round1,
            truth_anchor=packet_truth_anchor,
        )
    )
    queued_external_research = None
    if wants_external_research:
        queued_external_research = queue_case_external_research_job(
            storage=storage,
            program=program,
            policy=policy,
            run_id=run_id,
            mandate_key=mandate_key,
            case=case,
            run_dir=run_dir,
            packet=packet,
            directive_text=directive_text,
            trigger_report=trigger_report,
            memory_digest=global_memory_digest,
            forum_context=_case_forum_markdown(case=case, storage=storage, program=program, truth_anchor=packet_truth_anchor),
            case_payload=_case_context_payload(
                case,
                storage.load_case_hypotheses(
                    case["case_key"],
                    limit=int(program.cases["max_case_hypotheses"]),
                    truth_anchor=packet_truth_anchor,
                ),
                _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program),
                _case_research_job_context(
                    case_key=case["case_key"],
                    run_id=run_id,
                    storage=storage,
                    program=program,
                    mandate_program=mandate_program,
                    truth_anchor=packet_truth_anchor,
                ),
                storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"])),
            ),
            context_spine=storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"])),
        )
    expert_rounds: List[Dict[str, Any]] = [
        {
            "round_name": "case_round1",
            "roles": [role for role, _ in available_roles],
            "reports": expert_round1,
            "meta": expert_round1_meta,
            "failures": expert_round1_failures,
        }
    ]
    expert_round_failures = list(expert_round1_failures)

    case_forum_round1 = _case_forum_markdown(case=case, storage=storage, program=program, truth_anchor=packet_truth_anchor)
    case_hypotheses_round1 = storage.load_case_hypotheses(
        case["case_key"],
        limit=int(program.cases["max_case_hypotheses"]),
        truth_anchor=packet_truth_anchor,
    )
    case_events_round1 = _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program)
    case_jobs_round1 = _case_research_job_context(
        case_key=case["case_key"], run_id=run_id, storage=storage, program=program, mandate_program=mandate_program
    )
    case_context_round1 = storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"]))
    case_payload_round1 = _case_context_payload(case, case_hypotheses_round1, case_events_round1, case_jobs_round1, case_context_round1)
    analysis_reports: List[Dict[str, Any]] = []
    queued_analysis_jobs, analysis_manifest = queue_case_analysis_jobs(
        storage=storage,
        program=program,
        data_sources=data_sources,
        policy=policy,
        run_id=run_id,
        mandate_key=mandate_key,
        case_key=case["case_key"],
        run_dir=run_dir,
        packet=packet,
        directive_text=directive_text,
        forum_context=case_forum_round1,
        scout_round1=expert_round1,
        case_payload=case_payload_round1,
        context_spine=case_context_round1,
    )
    _queued_lab_research_jobs, lab_research_manifest = queue_lab_research_jobs(
        storage=storage,
        program=program,
        run_id=run_id,
        mandate_key=mandate_key,
        case_key=case["case_key"],
        reports=expert_round1,
        source_role="research_editor",
    )
    write_json(case_dir / "analysis_reports.json", _analysis_result_summary(analysis_reports))
    write_json(case_dir / "analysis_manifest.json", analysis_manifest)
    write_json(case_dir / "lab_research_manifest.json", lab_research_manifest)

    _revalidate_position_awareness(
        data_sources=data_sources,
        program=program,
        packet=packet,
        phase=f"case_post_analysis:{case['case_key']}",
    )
    case_forum_round1 = _case_forum_markdown(case=case, storage=storage, program=program)
    case_jobs_round1 = _case_research_job_context(
        case_key=case["case_key"], run_id=run_id, storage=storage, program=program, mandate_program=mandate_program
    )
    skeptic_output: Dict[str, Any] = {}
    skeptic_meta: Dict[str, Any] = {}
    if _should_run_skeptic(
        mandate_program,
        round_reports=expert_round1,
        analysis_reports=analysis_reports,
    ):
        try:
            skeptic_output, skeptic_meta = run_agent_role(
                program=program,
                repo_root=repo,
                role_name="research_skeptic",
                artifact_stem=f"case_skeptic__{case['case_key'].replace(':', '_')}__research_skeptic",
                system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
                role_prompt_path=role_prompt_paths["research_skeptic"],
                research_program_path=program.constitution_prompt_path(),
                task_program_paths=task_program_paths,
                schema_path=schema_paths["skeptic"],
                model=_role_model(policy, "research_skeptic"),
                fallback_models=_role_fallback_models(policy, "research_skeptic"),
                reasoning_effort=_role_reasoning_effort(policy, "research_skeptic"),
                approval_policy=_role_approval_policy(policy, "research_skeptic"),
                sandbox_mode=_role_sandbox_mode(policy, "research_skeptic"),
                web_search_enabled="research_skeptic" in web_roles,
                js_repl_node_path=policy.get("js_repl_node_path"),
                run_dir=case_dir,
                context_sections=_case_sections(
                    "research_skeptic",
                    "case_skeptic",
                    forum_context=case_forum_round1,
                    payload=case_payload_round1,
                    context_spine=case_context_round1,
                    extra=[
                        ("ANALYSIS RESULT JSON", _analysis_result_summary(analysis_reports)),
                        ("RESEARCH JOB SUMMARY JSON", render_research_job_summary(case_jobs_round1)),
                    ],
                ),
                prompt_limits=_prompt_limits(policy, directive_chars, "research_skeptic", mandate_program),
                timeout_sec=_live_role_timeout_sec(program, policy, "research_skeptic", mandate_program),
                lease_root=lease_root,
                process_owner={"kind": "run", "key": run_id},
                heartbeat_sec=max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
                heartbeat_callback=lambda update: _emit_progress(
                    progress_hook,
                    run_id=run_id,
                    stage="case_skeptic:running:research_skeptic",
                    current_case_key=case["case_key"],
                    current_case_title=case["title"],
                    updated_at_utc=update.get("updated_at_utc"),
                    **_role_heartbeat_progress(update),
                ),
            )
        except RuntimeError as exc:
            skeptic_output = {}
            skeptic_meta = {
                "role": "research_skeptic",
                "artifact_stem": f"case_skeptic__{case['case_key'].replace(':', '_')}__research_skeptic",
                "status": "failed",
                "error": str(exc),
            }
            write_json(case_dir / "research_skeptic_error.json", {"error": str(exc)})
            write_json(case_dir / "research_skeptic_meta.json", skeptic_meta)
            _emit_progress(
                progress_hook,
                run_id=run_id,
                stage="case_skeptic:failed:research_skeptic",
                current_case_key=case["case_key"],
                current_case_title=case["title"],
                error=str(exc),
            )
        else:
            write_json(case_dir / "research_skeptic.json", skeptic_output)
            write_json(case_dir / "research_skeptic_meta.json", skeptic_meta)
            _record_role_execution(storage=storage, run_id=run_id, role_name="research_skeptic", metadata=skeptic_meta, case_key=case["case_key"])
            _emit_progress(
                progress_hook,
                run_id=run_id,
                stage="case_skeptic:completed:research_skeptic",
                current_case_key=case["case_key"],
                current_case_title=case["title"],
            )
            storage.record_flaw_assessments(run_id=run_id, source_role="research_skeptic", assessments=skeptic_output.get("flaw_assessments", []), case_key=case["case_key"])
            for counterpoint in skeptic_output.get("counterpoints", []):
                storage.add_forum_post(
                    run_id=run_id,
                    round_name="case_skeptic",
                    role="research_skeptic",
                    post_type="counterpoint",
                    hypothesis_key=counterpoint.get("hypothesis_key"),
                    title=counterpoint["title"],
                    body_markdown=counterpoint["body_markdown"],
                    confidence=counterpoint.get("confidence"),
                    novelty=None,
                    urgency=counterpoint.get("urgency"),
                    cited_sources=counterpoint.get("cited_sources", []),
                    questions=counterpoint.get("questions", []),
                    case_key=case["case_key"],
                )

    editor_rounds: List[Dict[str, Any]] = []
    max_rounds = max(1, _mandate_execution_int(mandate_program, "max_rounds", int(program.forum["max_rounds"])))
    run_editor = _should_run_editor(
        mandate_program,
        round_reports=expert_round1,
        analysis_reports=analysis_reports,
        skeptic_output=skeptic_output,
    )
    while run_editor:
        _revalidate_position_awareness(
            data_sources=data_sources,
            program=program,
            packet=packet,
            phase=f"case_post_skeptic:{case['case_key']}",
        )
        current_forum = _case_forum_markdown(case=case, storage=storage, program=program, truth_anchor=packet_truth_anchor)
        current_hypotheses = storage.load_case_hypotheses(
            case["case_key"],
            limit=int(program.cases["max_case_hypotheses"]),
            truth_anchor=packet_truth_anchor,
        )
        current_events = _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program)
        current_jobs = _case_research_job_context(
            case_key=case["case_key"],
            run_id=run_id,
            storage=storage,
            program=program,
            mandate_program=mandate_program,
            truth_anchor=packet_truth_anchor,
        )
        current_context_spine = storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"]))
        current_payload = _case_context_payload(case, current_hypotheses, current_events, current_jobs, current_context_spine)
        editor_round_number = len(editor_rounds) + 1
        editor_phase = f"case_editor_{editor_round_number}"
        editor_forum_path = case_dir / f"{editor_phase}__forum_context.md"
        editor_dossier_path = case_dir / f"{editor_phase}__case_dossier.json"
        editor_context_spine_path = case_dir / f"{editor_phase}__context_spine.json"
        write_text(editor_forum_path, current_forum)
        write_json(editor_dossier_path, current_payload)
        write_json(editor_context_spine_path, current_context_spine)
        storage.record_context_snapshot(
            scope_kind="case",
            scope_key=case["case_key"],
            source_run_id=run_id,
            snapshot_json_path=editor_context_spine_path,
            snapshot_sha256=hash_file(editor_context_spine_path),
            summary=current_context_spine.get("summary", {}),
        )
        editor_artifact_access = _prompt_artifact_access(
            run_dir=run_dir,
            packet_path=run_dir / "research_packet.json",
            forum_context_path=editor_forum_path,
            case_dir=case_dir,
            extra_artifacts={
                "case_dossier_json": editor_dossier_path,
                "context_spine_json": editor_context_spine_path,
                "trigger_report_json": run_dir / "trigger_report.json",
            },
        )
        try:
            editor_briefing = _editor_briefing(
                case_payload=current_payload,
                packet=packet,
                analysis_reports=analysis_reports,
                research_jobs=current_jobs,
                skeptic_output=skeptic_output,
                expert_rounds=expert_rounds,
                editor_rounds=editor_rounds,
                trigger_report=trigger_report,
            )
            editor_output, editor_meta = run_agent_role(
                program=program,
                repo_root=repo,
                role_name="research_editor",
                artifact_stem=f"{editor_phase}__research_editor",
                system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
                role_prompt_path=role_prompt_paths["research_editor"],
                research_program_path=program.constitution_prompt_path(),
                task_program_paths=task_program_paths,
                schema_path=schema_paths["research_editor"],
                model=_role_model(policy, "research_editor"),
                fallback_models=_role_fallback_models(policy, "research_editor"),
                reasoning_effort=_role_reasoning_effort(policy, "research_editor"),
                approval_policy=_role_approval_policy(policy, "research_editor"),
                sandbox_mode=_role_sandbox_mode(policy, "research_editor"),
                web_search_enabled="research_editor" in web_roles,
                js_repl_node_path=policy.get("js_repl_node_path"),
                run_dir=case_dir,
                context_sections=[
                    ("MANDATE JSON", mandate_payload),
                    (
                        "PHASE JSON",
                        {
                            "round": editor_phase,
                            "role": "research_editor",
                            "mode": "case",
                            "case_key": case["case_key"],
                            "case_kind": case["case_kind"],
                            "mission": "Integrate the expert desks into a coherent research synthesis and decide whether targeted follow-up is still justified.",
                        },
                    ),
                    ("OPERATOR DIRECTIVE", directive_text),
                    ("SOURCE POLICY JSON", _source_policy(policy)),
                    ("ARTIFACT ACCESS JSON", editor_artifact_access),
                    ("EDITOR BRIEFING JSON", editor_briefing),
                    ("SKEPTIC REPORT JSON", skeptic_output),
                ],
                prompt_limits=_prompt_limits(policy, directive_chars, "research_editor", mandate_program),
                timeout_sec=_role_timeout_sec(policy, "research_editor", mandate_program),
                lease_root=lease_root,
                process_owner={"kind": "run", "key": run_id},
                heartbeat_sec=max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
                heartbeat_callback=lambda update: _emit_progress(
                    progress_hook,
                    run_id=run_id,
                    stage=f"{editor_phase}:running:research_editor",
                    current_case_key=case["case_key"],
                    current_case_title=case["title"],
                    **_role_heartbeat_progress(update),
                ),
            )
        except RuntimeError as exc:
            write_json(case_dir / f"{editor_phase}_error.json", {"error": str(exc)})
            write_json(
                case_dir / f"{editor_phase}_meta.json",
                {
                    "role": "research_editor",
                    "artifact_stem": f"{editor_phase}__research_editor",
                    "status": "failed",
                    "error": str(exc),
                },
            )
            _emit_progress(
                progress_hook,
                run_id=run_id,
                stage=f"{editor_phase}:failed:research_editor",
                current_case_key=case["case_key"],
                current_case_title=case["title"],
                error=str(exc),
            )
            break
        write_json(case_dir / f"{editor_phase}.json", editor_output)
        write_json(case_dir / f"{editor_phase}_meta.json", editor_meta)
        _record_role_execution(storage=storage, run_id=run_id, role_name="research_editor", metadata=editor_meta, case_key=case["case_key"])
        _emit_progress(
            progress_hook,
            run_id=run_id,
            stage=f"{editor_phase}:completed:research_editor",
            current_case_key=case["case_key"],
            current_case_title=case["title"],
        )
        editor_rounds.append(
            {
                "round_name": editor_phase,
                "output": editor_output,
                "meta": editor_meta,
            }
        )
        operator_ping = editor_output.get("operator_ping")
        if operator_ping:
            should_emit, dedupe_key = _should_emit_operator_ping(storage, program, case, operator_ping)
            if should_emit:
                storage.record_event(
                    run_id=run_id,
                    event_type="operator_ping",
                    severity=operator_ping["severity"],
                    title=operator_ping["title"],
                    body_markdown=operator_ping["message"],
                    payload={
                        "case_key": case["case_key"],
                        "why_operator_should_know": operator_ping.get("why_operator_should_know"),
                        "operator_attention_required": True,
                        "dedupe_key": dedupe_key,
                    },
                    case_key=case["case_key"],
                )
        if len(expert_rounds) >= max_rounds or not bool(editor_output.get("continue_dialogue")):
            break
        follow_up_roles = _selected_follow_up_roles(
            editor_output,
            available_roles,
            limit=follow_up_role_limit,
        )
        if not follow_up_roles:
            break
        next_round_number = len(expert_rounds) + 1
        round_name = f"case_round{next_round_number}"
        follow_up_reports, follow_up_meta, follow_up_failures = _run_role_set(
            round_name,
            lambda role_name: _case_sections(
                role_name,
                round_name,
                forum_context=current_forum,
                payload=current_payload,
                context_spine=current_context_spine,
                extra=[
                    ("ANALYSIS RESULT JSON", _analysis_result_summary(analysis_reports)),
                    ("RESEARCH JOB SUMMARY JSON", render_research_job_summary(current_jobs)),
                    ("SKEPTIC REPORT JSON", skeptic_output),
                    ("RESEARCH EDITOR JSON", editor_output),
                    ("CHIEF INPUT JSON", _case_chief_input_summary(expert_rounds, editor_rounds)),
                ],
            ),
            selected_roles=follow_up_roles,
        )
        write_json(case_dir / f"expert_round{next_round_number}.json", follow_up_reports)
        write_json(case_dir / f"expert_round{next_round_number}_meta.json", follow_up_meta)
        _apply_case_follow_up_round(storage, run_id, case["case_key"], round_name, follow_up_reports)
        expert_rounds.append(
            {
                "round_name": round_name,
                "roles": [role for role, _ in follow_up_roles],
                "reports": follow_up_reports,
                "meta": follow_up_meta,
                "failures": follow_up_failures,
            }
        )
        expert_round_failures.extend(follow_up_failures)

    _revalidate_position_awareness(
        data_sources=data_sources,
        program=program,
        packet=packet,
        phase=f"case_pre_chief:{case['case_key']}",
    )
    case_hypotheses = storage.load_case_hypotheses(
        case["case_key"],
        limit=int(program.cases["max_case_hypotheses"]),
        truth_anchor=packet_truth_anchor,
    )
    case_jobs = _case_research_job_context(
        case_key=case["case_key"],
        run_id=run_id,
        storage=storage,
        program=program,
        mandate_program=mandate_program,
        truth_anchor=packet_truth_anchor,
    )
    case_payload = _case_context_payload(
        case,
        case_hypotheses,
        _case_reasoning_events(case_key=case["case_key"], storage=storage, program=program),
        case_jobs,
        storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"])),
    )
    case_forum_round3 = _case_forum_markdown(case=case, storage=storage, program=program, truth_anchor=packet_truth_anchor)
    case_chief_forum_path = case_dir / "case_chief__forum_context.md"
    case_chief_dossier_path = case_dir / "case_chief__case_dossier.json"
    case_chief_context_spine_path = case_dir / "case_chief__context_spine.json"
    case_chief_briefing_path = case_dir / "case_chief__briefing.json"
    write_text(case_chief_forum_path, case_forum_round3)
    write_json(case_chief_dossier_path, case_payload)
    chief_context_spine = storage.load_case_context_graph(case["case_key"], limit=int(program.cases["max_case_context_nodes"]))
    write_json(case_chief_context_spine_path, chief_context_spine)
    case_chief_briefing = _case_chief_briefing(
        case_payload=case_payload,
        packet=packet,
        analysis_reports=analysis_reports,
        case_jobs=case_jobs,
        skeptic_output=skeptic_output,
        editor_output=editor_rounds[-1]["output"] if editor_rounds else {},
        expert_rounds=expert_rounds,
        editor_rounds=editor_rounds,
        trigger_report=trigger_report,
    )
    write_json(case_chief_briefing_path, case_chief_briefing)
    storage.record_context_snapshot(
        scope_kind="case",
        scope_key=case["case_key"],
        source_run_id=run_id,
        snapshot_json_path=case_chief_context_spine_path,
        snapshot_sha256=hash_file(case_chief_context_spine_path),
        summary=chief_context_spine.get("summary", {}),
    )
    case_chief_artifact_access = _prompt_artifact_access(
        run_dir=run_dir,
        packet_path=run_dir / "research_packet.json",
        forum_context_path=case_chief_forum_path,
        case_dir=case_dir,
        extra_artifacts={
            "case_dossier_json": case_chief_dossier_path,
            "case_briefing_json": case_chief_briefing_path,
            "context_spine_json": case_chief_context_spine_path,
            "trigger_report_json": run_dir / "trigger_report.json",
        },
    )
    case_chief_output, case_chief_meta = run_agent_role(
        program=program,
        repo_root=repo,
        role_name="chief_strategist",
        artifact_stem=f"case_chief__{case['case_key'].replace(':', '_')}__chief_strategist",
        system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
        role_prompt_path=role_prompt_paths["chief_strategist"],
        research_program_path=program.constitution_prompt_path(),
        task_program_paths=task_program_paths,
        schema_path=schema_paths["chief"],
        model=_role_model(policy, "chief_strategist"),
        fallback_models=_role_fallback_models(policy, "chief_strategist"),
        reasoning_effort=_role_reasoning_effort(policy, "chief_strategist"),
        approval_policy=_role_approval_policy(policy, "chief_strategist"),
        sandbox_mode=_role_sandbox_mode(policy, "chief_strategist"),
        web_search_enabled="chief_strategist" in web_roles,
        js_repl_node_path=policy.get("js_repl_node_path"),
        run_dir=case_dir,
        context_sections=[
            ("MANDATE JSON", mandate_payload),
            ("PHASE JSON", {"round": "case_chief", "role": "chief_strategist", "mode": "case", "case_key": case["case_key"], "case_kind": case["case_kind"], "mission": "Produce a case-level research decision, ranked proposals, and process findings for this case only."}),
            ("OPERATOR DIRECTIVE", directive_text),
            ("SOURCE POLICY JSON", _source_policy(policy)),
            ("ARTIFACT ACCESS JSON", case_chief_artifact_access),
            ("CASE CHIEF BRIEFING JSON", case_chief_briefing),
        ],
        prompt_limits=_prompt_limits(policy, directive_chars, "chief_strategist", mandate_program),
        timeout_sec=_live_role_timeout_sec(program, policy, "chief_strategist", mandate_program),
        lease_root=lease_root,
        process_owner={"kind": "run", "key": run_id},
        heartbeat_sec=max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
        heartbeat_callback=lambda update: _emit_progress(
            progress_hook,
            run_id=run_id,
            stage="case_chief:running:chief_strategist",
            current_case_key=case["case_key"],
            current_case_title=case["title"],
            updated_at_utc=update.get("updated_at_utc"),
            **_role_heartbeat_progress(update),
        ),
    )
    _record_role_execution(storage=storage, run_id=run_id, role_name="chief_strategist", metadata=case_chief_meta, case_key=case["case_key"])
    _emit_progress(
        progress_hook,
        run_id=run_id,
        stage="case_chief:completed:chief_strategist",
        current_case_key=case["case_key"],
        current_case_title=case["title"],
    )
    case_chief_output, rejected_case_contracts = _sanitize_chief_forecast_contracts(
        case_chief_output,
        scope_label=f"case {case['case_key']}",
    )
    if rejected_case_contracts:
        rejected_path = case_dir / "rejected_forecast_contracts.json"
        write_json(rejected_path, rejected_case_contracts)
        storage.record_event(
            run_id=run_id,
            case_key=case["case_key"],
            event_type="forecast_contract_rejected",
            severity="elevated",
            title="Rejected invalid case forecast contracts",
            body_markdown=(
                f"Rejected {len(rejected_case_contracts)} non-settleable forecast contract(s) "
                f"from case chief output for {case['case_key']}."
            ),
            payload={
                "case_key": case["case_key"],
                "rejected_contract_count": len(rejected_case_contracts),
                "artifact_path": str(rejected_path),
            },
        )
    case_report_payload = {
        **case_chief_output,
        "analysis_reports": _analysis_result_summary(analysis_reports),
        "research_jobs": render_research_job_summary(case_jobs),
        "case_key": case["case_key"],
        "case_kind": case["case_kind"],
        "case_title": case["title"],
        "linked_hypotheses": linked_hypotheses,
        "research_editor": editor_rounds[-1]["output"] if editor_rounds else {},
        "expert_round_failures": expert_round_failures,
    }
    case_report_json = case_dir / "case_report.json"
    case_report_md = case_dir / "case_report.md"
    write_json(case_report_json, case_report_payload)
    write_text(case_report_md, f"# Case Report {case['case_key']}\n\n- Title: {case['title']}\n- Kind: {case['case_kind']}\n- Priority: {case['priority']}\n\n" + render_markdown_brief(case_report_payload))
    case_artifact_manifest = generate_artifacts(run_dir=case_dir, packet=packet, chief_output=case_chief_output)
    write_json(case_dir / "case_artifact_manifest.json", case_artifact_manifest)
    _record_generated_artifacts(storage, run_id, case_artifact_manifest, case_key=case["case_key"])
    storage.record_case_report(
        mandate_key=mandate_key,
        case_key=case["case_key"],
        run_id=run_id,
        title=case["title"],
        case_kind=case["case_kind"],
        status=_case_status_from_decision(case_chief_output["cycle_decision"]),
        summary=case_chief_output["executive_summary"],
        report_json_path=case_report_json,
        report_md_path=case_report_md,
        artifact_manifest=case_artifact_manifest,
        truth_anchor=packet_truth_anchor,
    )
    storage.record_event(
        run_id=run_id,
        event_type="case_review_completed",
        severity="normal",
        title=f"Case reviewed: {case['title']}",
        body_markdown=case_chief_output["executive_summary"],
        payload={"case_key": case["case_key"], "cycle_decision": case_chief_output["cycle_decision"]},
        case_key=case["case_key"],
    )
    storage.upsert_case(
        run_id=run_id,
        case_key=case["case_key"],
        case_kind=case["case_kind"],
        title=case["title"],
        summary=case_chief_output["executive_summary"],
        scope=case.get("scope", {}),
        source_event_types=case.get("source_event_types", []),
        linked_hypotheses=_union_preserve(linked_hypotheses + [item.get("hypothesis_key") for item in case_chief_output.get("ranked_proposals", []) if item.get("hypothesis_key")]),
        priority=int(case.get("priority", 1)),
        status=_case_status_from_decision(case_chief_output["cycle_decision"]),
        confidence=max([float(item.get("confidence", 0.0)) for item in case_chief_output.get("ranked_proposals", [])] or [case.get("confidence") or 0.0]),
        novelty=max([float(item.get("novelty_score", 0.0)) for item in case_chief_output.get("ranked_proposals", [])] or [case.get("novelty") or 0.0]),
        urgency=case.get("urgency"),
        owner_role="chief_strategist",
        case_thesis=case.get("case_thesis"),
        next_wake_at_utc=_iso_after(int(case_chief_output.get("recommended_sleep_seconds", program.cases["default_sleep_seconds"]))),
        last_decision=case_chief_output.get("cycle_decision"),
        truth_anchor=packet_truth_anchor,
    )
    return {
        "case_key": case["case_key"],
        "case_kind": case["case_kind"],
        "title": case["title"],
        "status": _case_status_from_decision(case_chief_output["cycle_decision"]),
        "priority": int(case.get("priority", 1)),
        "linked_hypotheses": linked_hypotheses,
        "case_output": case_chief_output,
        "analysis_reports": analysis_reports,
        "analysis_manifest": analysis_manifest,
        "research_jobs": case_jobs,
        "expert_rounds": expert_rounds,
        "editor_rounds": editor_rounds,
        "expert_round_failures": expert_round_failures,
        "skeptic_meta": skeptic_meta,
        "chief_meta": case_chief_meta,
        "case_dir": str(case_dir),
        "case_report_json": str(case_report_json),
        "case_report_md": str(case_report_md),
        "case_artifact_manifest": case_artifact_manifest,
        "summary_payload": _summarize_case_report(
            {
                "case_key": case["case_key"],
                "case_kind": case["case_kind"],
                "title": case["title"],
                "status": _case_status_from_decision(case_chief_output["cycle_decision"]),
                "priority": int(case.get("priority", 1)),
                "linked_hypotheses": linked_hypotheses,
                "case_output": case_chief_output,
                "analysis_reports": analysis_reports,
                "editor_rounds": editor_rounds,
                "expert_round_failures": expert_round_failures,
            }
        ),
    }


def _select_cases(
    storage: Storage,
    seeds: List[Dict[str, Any]],
    now_utc: str,
    program,
    trigger_report: Dict[str, Any],
    truth_anchor: Dict[str, Any] | None = None,
    mandate_program: MandateProgram | None = None,
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for seed in seeds:
        existing = storage.load_case(seed["case_key"])
        merged[seed["case_key"]] = _merge_case_seed(existing, seed)
    for case in merged.values():
        storage.upsert_case(
            run_id=case["first_seen_run_id"] if case.get("first_seen_run_id") else case.get("last_seen_run_id") or "bootstrap",
            case_key=case["case_key"],
            case_kind=case["case_kind"],
            title=case["title"],
            summary=case["summary"],
            scope=case.get("scope", {}),
            source_event_types=case.get("source_event_types", []),
            linked_hypotheses=case.get("linked_hypotheses", []),
            priority=int(case.get("priority", 1)),
            status=case.get("status", "open"),
            confidence=case.get("confidence"),
            novelty=case.get("novelty"),
            urgency=case.get("urgency"),
            owner_role=case.get("owner_role"),
            case_thesis=case.get("case_thesis"),
            next_wake_at_utc=case.get("next_wake_at_utc"),
            last_decision=case.get("last_decision"),
            truth_anchor=truth_anchor,
        )
    max_open_cases = _mandate_execution_int(mandate_program, "max_open_cases", int(program.cases["max_open_cases"]))
    due_cases = storage.load_due_cases(now_utc, limit=max_open_cases)
    active_cases = storage.load_active_cases(limit=max_open_cases, statuses=["open", "watch", "sleeping", "escalated"])
    combined: Dict[str, Dict[str, Any]] = {case["case_key"]: case for case in active_cases}
    for case in due_cases:
        combined[case["case_key"]] = case
    for seed in merged.values():
        combined[seed["case_key"]] = storage.load_case(seed["case_key"]) or seed
    truth_scorecard = compact_truth_scorecard(storage.load_truth_scorecard())
    open_contracts = storage.load_open_forecast_contracts(limit=max(64, max_open_cases * 6), truth_anchor=truth_anchor)
    open_contract_count_by_case: Dict[str, int] = defaultdict(int)
    open_contract_count_by_hypothesis: Dict[str, int] = defaultdict(int)
    for row in open_contracts:
        case_ref = str(row.get("case_key") or "").strip()
        if case_ref:
            open_contract_count_by_case[case_ref] += 1
        hypothesis_ref = str(row.get("hypothesis_key") or "").strip()
        if hypothesis_ref:
            open_contract_count_by_hypothesis[hypothesis_ref] += 1
    for case in combined.values():
        linked_hypotheses = [str(item).strip() for item in list(case.get("linked_hypotheses", []) or []) if str(item).strip()]
        linked_open_contract_count = open_contract_count_by_case.get(str(case.get("case_key") or ""), 0)
        linked_open_contract_count += sum(open_contract_count_by_hypothesis.get(key, 0) for key in linked_hypotheses)
        case["routing_context"] = build_case_truth_routing_context(
            case,
            trigger_report=trigger_report,
            truth_scorecard=truth_scorecard,
            linked_open_contract_count=linked_open_contract_count,
            review_only=False,
        )
    selected = sorted(
        combined.values(),
        key=lambda item: (
            -int(item.get("priority", 1)),
            -float(((item.get("routing_context") or {}).get("voi_score") or 0.0)),
            -float(((item.get("routing_context") or {}).get("impact_score") or 0.0)),
            -float(item.get("urgency") or 0.0),
            -float(((item.get("routing_context") or {}).get("uncertainty_score") or 0.0)),
            -float(item.get("confidence") or 0.0),
            str(item.get("updated_at_utc") or ""),
        ),
    )
    forced_case_keys = set((mandate_program.source_case_keys if mandate_program is not None else []) or [])
    forced_case_keys.update(f"hypothesis::{key}" for key in ((mandate_program.source_hypothesis_keys if mandate_program is not None else []) or []))
    if forced_case_keys:
        selected = [case for case in selected if case["case_key"] in forced_case_keys]
        missing = [case_key for case_key in forced_case_keys if case_key not in {case["case_key"] for case in selected}]
        for case_key in missing:
            loaded = storage.load_case(case_key)
            if loaded is not None:
                selected.append(loaded)
        return selected[: max(1, _mandate_execution_int(mandate_program, "max_cases_per_run", int(program.cases["max_cases_per_run"])))]

    forced_case_kinds = {
        str(item).strip()
        for item in ((mandate_program.source_case_kinds if mandate_program is not None else []) or [])
        if str(item).strip()
    }
    if forced_case_kinds:
        seeded_case_keys = {str(case_key).strip() for case_key in merged}
        selected = [
            case
            for case in selected
            if str(case.get("case_kind") or "").strip() in forced_case_kinds
            and str(case.get("case_key") or "").strip() in seeded_case_keys
        ]

    review_only = (
        trigger_report.get("classification") == "review" and not trigger_report.get("material_wake")
    ) or _mandate_execution_bool(mandate_program, "force_review_only", False)
    if review_only:
        for case in selected:
            linked_open_contract_count = int(((case.get("routing_context") or {}).get("linked_open_contract_count") or 0))
            case["routing_context"] = build_case_truth_routing_context(
                case,
                trigger_report=trigger_report,
                truth_scorecard=truth_scorecard,
                linked_open_contract_count=linked_open_contract_count,
                review_only=True,
            )
        selected = sorted(
            selected,
            key=lambda item: (
                -int(item.get("priority", 1)),
                -float(((item.get("routing_context") or {}).get("voi_score") or 0.0)),
                -float(item.get("urgency") or 0.0),
                str(item.get("updated_at_utc") or ""),
            ),
        )
    if review_only:
        due_case_keys = {case["case_key"] for case in due_cases}
        seeded_case_keys = set(merged)
        selected = [case for case in selected if case["case_key"] in due_case_keys or case["case_key"] in seeded_case_keys]
        return selected[: _mandate_execution_int(mandate_program, "max_review_cases_per_run", int(program.cases["max_review_cases_per_run"]))]

    def case_category(case: Dict[str, Any]) -> str:
        case_kind = str(case.get("case_kind") or "")
        case_key = str(case.get("case_key") or "")
        if case_kind == "cross_context_research":
            return "cross_context"
        if case_kind in {"event_review", "event_review"}:
            return "event"
        if case_key.startswith("hypothesis::") or case_kind == "hypothesis_followup":
            return "hypothesis"
        if case_kind == "review_queue":
            return "review"
        return "domain"

    def case_cost(case: Dict[str, Any]) -> int:
        case_kind = str(case.get("case_kind") or "")
        explicit_costs = program.cases.get("case_costs") or {}
        if case_kind in explicit_costs:
            return max(1, int(explicit_costs[case_kind]))
        default_costs = {
            "cross_context_research": 3,
            "hypothesis_followup": 2,
            "review_queue": 1,
        }
        return max(1, int(default_costs.get(case_kind, 2)))

    max_cases = max(1, _mandate_execution_int(mandate_program, "max_cases_per_run", int(program.cases["max_cases_per_run"])))
    max_budget = max(max_cases, _mandate_execution_int(mandate_program, "max_case_budget", int(program.cases["max_case_budget"])))
    category_caps = {
        "cross_context": max(0, _mandate_execution_int(mandate_program, "max_cross_context_cases_per_run", int(program.cases["max_cross_context_cases_per_run"]))),
        "hypothesis": max(0, _mandate_execution_int(mandate_program, "max_hypothesis_cases_per_run", int(program.cases["max_hypothesis_cases_per_run"]))),
        "event": max(0, _mandate_execution_int(mandate_program, "max_event_cases_per_run", int(program.cases["max_event_cases_per_run"]))),
        "domain": max(0, _mandate_execution_int(mandate_program, "max_domain_cases_per_run", int(program.cases["max_domain_cases_per_run"]))),
        "review": max(0, _mandate_execution_int(mandate_program, "max_review_queue_cases_per_run", int(program.cases["max_review_queue_cases_per_run"]))),
    }
    chosen: List[Dict[str, Any]] = []
    counts: Dict[str, int] = defaultdict(int)
    budget_used = 0
    for case in selected:
        if len(chosen) >= max_cases:
            break
        category = case_category(case)
        if counts[category] >= category_caps.get(category, max_cases):
            continue
        cost = case_cost(case)
        if chosen and budget_used + cost > max_budget:
            continue
        chosen.append(case)
        counts[category] += 1
        budget_used += cost
    return chosen


def _build_desk_process_report(
    *,
    run_id: str,
    final_chief_output: Dict[str, Any],
    final_chief_meta: Dict[str, Any],
    memory_meta: Dict[str, Any],
    case_manifests: List[Dict[str, Any]],
    all_analysis_reports: List[Dict[str, Any]],
    engineering_manifest: Dict[str, Any] | None,
    indicator_request_keys: List[str],
    cycle_duration_sec: float,
) -> Dict[str, Any]:
    case_reports = [item["summary_payload"] for item in case_manifests]
    process_findings: List[Dict[str, Any]] = []
    for item in case_reports:
        process_findings.append(
            {
                "source_role": item["case_kind"],
                "title": item["title"],
                "finding": item["executive_summary"],
                "evidence": [item.get("provisional_truth_summary") or "case-level chief summary"],
                "recommended_action": "monitor" if item.get("cycle_decision") != "escalate" else "keep",
                "publication_candidate": bool(item.get("ranked_proposals")) or bool(item.get("editor_publication_candidate")),
            }
        )
    process_findings.extend({**item, "source_role": "chief_strategist"} for item in final_chief_output.get("process_findings", []))
    metrics = {
        "cycle_duration_sec": round(cycle_duration_sec, 3),
        "case_count": len(case_manifests),
        "escalated_case_count": sum(1 for item in case_manifests if item["status"] == "escalated"),
        "case_analysis_count": len(all_analysis_reports),
        "case_proposal_count": sum(len(item["case_output"].get("ranked_proposals", [])) for item in case_manifests),
        "desk_proposal_count": len(final_chief_output.get("ranked_proposals", [])),
        "indicator_request_count": len(indicator_request_keys),
        "desk_chief_ensemble_candidate_count": int(final_chief_meta.get("ensemble_candidate_count") or 0),
        "desk_chief_ensemble_candidate_total_duration_sec": float(final_chief_meta.get("ensemble_candidate_total_duration_sec") or 0.0),
        "desk_chief_ensemble_candidate_total_prompt_chars": int(final_chief_meta.get("ensemble_candidate_total_prompt_chars") or 0),
        "role_duration_sec": {
            "desk_chief": final_chief_meta.get("duration_sec", 0.0),
            "desk_chief_candidates_total": float(final_chief_meta.get("ensemble_candidate_total_duration_sec") or 0.0),
            "memory_curator": memory_meta.get("duration_sec", 0.0),
            **{f"case::{item['case_key']}::chief": item['chief_meta'].get('duration_sec', 0.0) for item in case_manifests},
        },
        "role_prompt_chars": {
            "desk_chief": final_chief_meta.get("prompt_chars", 0),
            "desk_chief_candidates_total": int(final_chief_meta.get("ensemble_candidate_total_prompt_chars") or 0),
            "memory_curator": memory_meta.get("prompt_chars", 0),
            **{f"case::{item['case_key']}::chief": item['chief_meta'].get('prompt_chars', 0) for item in case_manifests},
        },
        "publication_candidate_count": sum(1 for item in process_findings if item.get("publication_candidate")),
        "quant_engineering_planned": engineering_manifest is not None,
    }
    return {
        "run_id": run_id,
        "generated_at_utc": utc_timestamp(),
        "cycle_decision": final_chief_output["cycle_decision"],
        "summary": final_chief_output["executive_summary"],
        "provisional_truth_summary": final_chief_output.get("provisional_truth_summary"),
        "adjudications": final_chief_output.get("adjudications", []),
        "forecast_contracts": final_chief_output.get("forecast_contracts", []),
        "flaw_assessments": [],
        "role_assessments": final_chief_output.get("role_assessments", []),
        "process_findings": process_findings,
        "indicator_request_keys": indicator_request_keys,
        "analysis_reports": _analysis_result_summary(all_analysis_reports),
        "case_reports": case_reports,
        "engineering_manifest": engineering_manifest,
        "metrics": metrics,
    }


def _case_key_for_hypothesis(case_manifests: Sequence[Dict[str, Any]], hypothesis_key: str | None) -> str | None:
    if not hypothesis_key:
        return None
    for case in case_manifests:
        if hypothesis_key in case.get("linked_hypotheses", []):
            return case["case_key"]
    return None


def _research_job_status_counts(rows: Sequence[Dict[str, Any]] | None) -> Dict[str, int]:
    counts = {"queued": 0, "running": 0, "completed": 0, "failed": 0, "cancelled": 0}
    for row in rows or []:
        status = str((row or {}).get("status") or "").strip()
        if status in counts:
            counts[status] += 1
    return counts


def _build_mandate_evaluation(
    *,
    mandate_program: MandateProgram | None,
    final_chief_output: Dict[str, Any],
    case_manifests: Sequence[Dict[str, Any]],
    all_analysis_reports: Sequence[Dict[str, Any]],
    process_report: Dict[str, Any],
    run_research_jobs: Sequence[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    committee_role_count = 0
    follow_up_round_count = 0
    finding_count = 0
    source_count = 0
    for item in case_manifests:
        committee_role_count += len(item.get("expert_rounds", [])[:1] and item["expert_rounds"][0].get("roles", []))
        follow_up_round_count += max(0, len(item.get("expert_rounds", [])) - 1)
        for report in item.get("analysis_reports", []) or []:
            finding_count += len(report.get("key_findings", []) or [])
            source_count += len(report.get("cited_sources", []) or [])
    research_jobs = list(run_research_jobs or [])
    if not research_jobs:
        research_jobs = [
            dict(job)
            for item in case_manifests
            for job in (item.get("research_jobs", []) or [])
            if isinstance(job, dict)
        ]
    research_job_counts = _research_job_status_counts(research_jobs)
    queued_research_job_count = research_job_counts["queued"]
    running_research_job_count = research_job_counts["running"]
    analysis_request_count = sum(
        len(report.get("analysis_requests", []) or [])
        for item in case_manifests
        for report in (item.get("expert_round1") or {}).values()
    )
    scenario_request_count = sum(
        1
        for item in case_manifests
        for report in (item.get("expert_round1") or {}).values()
        for request in (report.get("analysis_requests", []) or [])
        if str(request.get("request_kind") or "") == "scenario_lab"
    )
    executive_summary = str(final_chief_output.get("executive_summary") or "").strip()
    decision = str(final_chief_output.get("cycle_decision") or "").strip()
    uncertainty_delta = str(final_chief_output.get("uncertainty_delta") or "").strip() or (
        "narrowed" if executive_summary else "unchanged"
    )
    residual_uncertainty = str(final_chief_output.get("residual_uncertainty") or "").strip() or "Unspecified."
    mandate_title = mandate_program.title if mandate_program is not None else "Legacy decision review"
    objective_answered = bool(final_chief_output.get("objective_answered")) if "objective_answered" in final_chief_output else bool(executive_summary and decision)
    completion_state = str(final_chief_output.get("completion_state") or "").strip() or ("completed" if objective_answered else "blocked")
    if completion_state == "completed" and (queued_research_job_count > 0 or running_research_job_count > 0):
        completion_state = "waiting_research"
    unique_evidence_density = round((source_count / max(1, finding_count)) if finding_count else 0.0, 3)
    duplicate_finding_penalty = round(
        max(0.0, (finding_count - len({str(item).strip() for report in all_analysis_reports for item in report.get("key_findings", []) or [] if str(item).strip()})) / max(1, finding_count)),
        3,
    ) if finding_count else 0.0
    artifact_usefulness = "high" if process_report.get("metrics", {}).get("publication_candidate_count", 0) or all_analysis_reports else "limited"
    next_review_sharpness = "sharp" if final_chief_output.get("recommended_sleep_seconds") is not None and final_chief_output.get("monitoring_board") else "unclear"
    return {
        "mandate_title": mandate_title,
        "summary": executive_summary,
        "cycle_decision": decision,
        "objective_answered": objective_answered,
        "completion_state": completion_state,
        "decision_relevance": "high" if final_chief_output.get("ranked_proposals") or decision in {"monitor", "sleep", "escalate"} else "medium",
        "uncertainty_delta": uncertainty_delta,
        "residual_uncertainty": residual_uncertainty,
        "abstention_quality": "explicit" if any(item.get("abstention_rationale") for item in final_chief_output.get("adjudications", [])) else "implicit",
        "monitoring_sharpness": next_review_sharpness,
        "next_review_sharpness": next_review_sharpness,
        "unique_evidence_density": unique_evidence_density,
        "duplicate_finding_penalty": duplicate_finding_penalty,
        "artifact_usefulness": artifact_usefulness,
        "committee_role_count": committee_role_count,
        "follow_up_round_count": follow_up_round_count,
        "analysis_request_count": analysis_request_count,
        "scenario_request_count": scenario_request_count,
        "queued_research_job_count": queued_research_job_count,
        "running_research_job_count": running_research_job_count,
        "completed_research_job_count": research_job_counts["completed"],
        "failed_research_job_count": research_job_counts["failed"],
        "cancelled_research_job_count": research_job_counts["cancelled"],
        "artifact_count": process_report.get("metrics", {}).get("publication_candidate_count", 0) + len(list(all_analysis_reports)),
        "notes": {
            "case_count": len(case_manifests),
            "desk_proposal_count": len(final_chief_output.get("ranked_proposals", [])),
            "process_publication_candidate_count": process_report.get("metrics", {}).get("publication_candidate_count", 0),
        },
    }


def cycle(
    program_path: Path,
    data_sources_path: Path,
    directive_override: str | None,
    run_id_prefix: str,
    force: bool = False,
    progress_hook: Callable[[Dict[str, Any]], None] | None = None,
    mandate_program: MandateProgram | None = None,
    mandate_key: str | None = None,
) -> Path:
    program = load_program(program_path)
    repo = workspace_root(program)
    data_sources = load_data_sources(data_sources_path)
    policy_path = program.resolve_path(program.prompting["policy_path"])
    policy = _load_policy(policy_path)
    research_program_path = program.constitution_prompt_path()
    system_prompt_path = program.resolve_path(program.prompting["system_prompt_path"])
    role_prompt_paths = program.role_prompt_map()
    schema_paths = program.schema_map()
    root = artifact_root(program)
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    run_id_current = run_id(run_id_prefix)
    run_dir = ensure_dir(root / "runs" / run_id_current)
    storage = Storage(state_db_path(program))
    cycle_lock_handle = None
    stage = "bootstrap"
    cycle_started = time.monotonic()
    mandate_payload = _mandate_section_payload(mandate_program)
    current_truth_anchor: Dict[str, Any] | None = None

    def set_stage(name: str, **extra: Any) -> None:
        nonlocal stage
        stage = name
        _emit_progress(
            progress_hook,
            run_id=run_id_current,
            stage=name,
            run_dir=str(run_dir),
            **extra,
        )

    try:
        cycle_lock_handle, _cycle_lock_payload = _acquire_cycle_lock(
            cycle_lock_path(program),
            owner_run_id=run_id_current,
            mandate_key=mandate_key,
        )
        storage.mark_incomplete_runs_failed("interrupted before completion")
        storage.record_run_bootstrap(run_id_current, run_dir, mandate_key=mandate_key)
        set_stage("bootstrap")
        market_conn = source_connection("market_core", data_sources.market_core)
        indicator_conn = source_connection("market_indicator", data_sources.market_indicator)
        macro_conn = None
        options_conn = None
        macro_issue = None
        options_issue = None
        try:
            if data_sources.macro.get("enabled", True):
                try:
                    macro_conn = source_connection("macro", data_sources.macro)
                except Exception as exc:
                    if data_sources.macro.get("required", False):
                        raise
                    macro_issue = str(exc)
            if data_sources.options.get("enabled", True):
                try:
                    options_conn = source_connection("options", data_sources.options)
                except Exception as exc:
                    if data_sources.options.get("required", False):
                        raise
                    options_issue = str(exc)
            set_stage("directive")
            resolved_directive_path, directive_text = load_operator_directive(program, directive_override)
            position_awareness = fetch_position_awareness(data_sources, program)
            task_program_bundle = prepare_task_program_bundle(
                run_dir=run_dir,
                program=program,
                mandate_program_path=(mandate_program.path if mandate_program is not None else None),
            )
            task_program_paths = tuple(task_program_bundle["task_program_paths"])
            context_file_pack = dict(task_program_bundle["context_file_pack"])
            prompt_bundle_paths = list(program.prompt_paths())
            if mandate_program is not None and all(path.resolve() != mandate_program.path for path in prompt_bundle_paths):
                prompt_bundle_paths.append(mandate_program.path)
            for path in task_program_bundle["prompt_bundle_source_paths"]:
                if all(existing.resolve() != path.resolve() for existing in prompt_bundle_paths):
                    prompt_bundle_paths.append(path)
            if context_file_pack.get("blocked_files"):
                blocked = list(context_file_pack.get("blocked_files") or [])
                storage.record_event(
                    run_id=run_id_current,
                    event_type="context_file_blocked",
                    severity="warning",
                    title="Blocked suspicious local context file(s)",
                    body_markdown="\n".join(
                        [
                            "Confinia blocked one or more local context files after prompt-injection scanning.",
                            "",
                            *[
                                f"- {item.get('relative_path') or item.get('path')}: {', '.join(item.get('issues') or [])}"
                                for item in blocked[:8]
                            ],
                        ]
                    ),
                    payload={"context_file_pack": context_file_pack},
                )
            snapshot = storage.load_memory_snapshot(
                max_hypotheses=int(program.memory["max_active_hypotheses"]),
                max_posts=int(program.forum["max_context_posts"]),
                max_notes=int(program.memory["max_memory_notes"]),
                max_docket=int(program.memory["max_docket_items"]),
                max_cases=int(program.cases["max_open_cases"]),
            )
            set_stage("packet")
            initial_packet = build_research_packet(
                root=repo,
                program=program,
                data_sources=data_sources,
                storage_snapshot=snapshot,
                market_conn=market_conn,
                indicator_conn=indicator_conn,
                macro_conn=macro_conn,
                options_conn=options_conn,
                macro_issue=macro_issue,
                options_issue=options_issue,
                symbol=program.data["symbol"],
                operator_directive=directive_text,
                prompt_bundle_paths=prompt_bundle_paths,
                policy_path=policy_path,
                program_path=program_path,
                data_sources_path=data_sources_path,
                position_awareness=position_awareness,
                context_file_pack=context_file_pack,
            )
            current_truth_anchor = truth_anchor_from_packet(initial_packet)
            invalidation_summary = storage.invalidate_incompatible_truth(
                current_truth_anchor=current_truth_anchor,
                run_id=run_id_current,
            )
            snapshot = storage.load_memory_snapshot(
                max_hypotheses=int(program.memory["max_active_hypotheses"]),
                max_posts=int(program.forum["max_context_posts"]),
                max_notes=int(program.memory["max_memory_notes"]),
                max_docket=int(program.memory["max_docket_items"]),
                max_cases=int(program.cases["max_open_cases"]),
                truth_anchor=current_truth_anchor,
            )
            packet = build_research_packet(
                root=repo,
                program=program,
                data_sources=data_sources,
                storage_snapshot=snapshot,
                market_conn=market_conn,
                indicator_conn=indicator_conn,
                macro_conn=macro_conn,
                options_conn=options_conn,
                macro_issue=macro_issue,
                options_issue=options_issue,
                symbol=program.data["symbol"],
                operator_directive=directive_text,
                prompt_bundle_paths=prompt_bundle_paths,
                policy_path=policy_path,
                program_path=program_path,
                data_sources_path=data_sources_path,
                position_awareness=position_awareness,
                context_file_pack=context_file_pack,
            )
            current_truth_anchor = truth_anchor_from_packet(packet)
            storage.sync_alpha_lab_context(packet.get("alpha_lab_pack", {}) or {})
            storage.sync_alpha_lab_research_memory(
                run_id=run_id_current,
                alpha_lab_pack=packet.get("alpha_lab_pack", {}) or {},
                truth_anchor=current_truth_anchor,
            )
            storage.record_deployment_decision(
                run_id=run_id_current,
                mandate_key=mandate_key,
                decision_kind="packet_preview",
                deployment_preview=packet.get("deployment_preview_pack", {}) or {},
                truth_anchor=current_truth_anchor,
                status="proposed",
            )
            macro_issue = _validate_source_state(
                "macro",
                (packet.get("macro_pack", {}) or {}).get("macro_db"),
                required=bool(data_sources.macro.get("required", False)),
            )
            options_issue = _validate_source_state(
                "options",
                packet.get("options_surface_pack"),
                required=bool(data_sources.options.get("required", False)),
            )
            packet_path = run_dir / "research_packet.json"
            write_json(packet_path, packet)
            storage.record_packet(packet["freshness_and_lineage"]["research_packet_hash"], packet["generated_at_utc"], packet["freshness_and_lineage"]["packet_timestamp_ms"], packet_path)

            set_stage("trigger_evaluation")
            due_hypotheses = storage.count_due_hypotheses(utc_timestamp())
            due_docket_items = storage.count_due_docket_items(utc_timestamp())
            due_cases = storage.count_due_cases(utc_timestamp())
            journal_events = capture_scheduler_events(
                storage=storage,
                packet=packet,
                due_hypotheses=due_hypotheses,
                due_docket_items=due_docket_items,
                due_cases=due_cases,
                supervisor_cfg=program.supervisor,
                now_epoch_sec=int(time.time()),
            )
            trigger = evaluate_triggers(
                journal_events=journal_events,
                active_hypotheses=len(snapshot.active_hypotheses),
                supervisor_cfg=program.supervisor,
            )
            trigger_report = trigger.as_dict()
            trigger_report["journal_event_keys"] = [row["event_key"] for row in journal_events]
            trigger_report["journal_sources"] = sorted({row["source_key"] for row in journal_events})
            trigger_report["due_cases"] = due_cases
            trigger_report["truth_anchor"] = current_truth_anchor
            trigger_report["truth_anchor_invalidation"] = invalidation_summary
            write_json(run_dir / "trigger_report.json", trigger_report)
            storage.record_run_start(
                run_id_current,
                run_dir,
                packet["freshness_and_lineage"]["research_packet_hash"],
                trigger_report,
                mandate_key=mandate_key,
                truth_anchor=current_truth_anchor,
            )
            _record_trigger_events(
                storage,
                run_id_current,
                {
                    **trigger_report,
                    "domain_pack": dict(packet.get("domain_pack") or {}),
                },
            )

            set_stage("case_routing")
            seeds = _derive_case_seeds(
                packet=packet,
                trigger_report=trigger_report,
                snapshot=snapshot,
                program=program,
                mandate_program=mandate_program,
            )
            selected_cases = _select_cases(
                storage,
                seeds,
                utc_timestamp(),
                program,
                trigger_report,
                current_truth_anchor,
                mandate_program,
            )
            set_stage("case_routing", selected_case_count=len(selected_cases))
            write_json(run_dir / "case_seeds.json", seeds)
            write_json(run_dir / "case_queue.json", selected_cases)
            if not force and not trigger_report.get("run_full_cycle") and not selected_cases:
                sleep_report = {
                    "run_id": run_id_current,
                    "generated_at_utc": utc_timestamp(),
                    "classification": "sleep",
                    "reasons": trigger_report.get("reasons", ["no wake triggers"]),
                    "recommended_sleep_seconds": int(program.supervisor.get("idle_sleep_sec", 3600)),
                }
                write_json(run_dir / "sleep_report.json", sleep_report)
                storage.record_run_complete(
                    run_id_current,
                    "sleep",
                    "sleep",
                    sleep_report["recommended_sleep_seconds"],
                    sleep_report["reasons"][0],
                    truth_anchor=current_truth_anchor,
                )
                storage.mark_scheduler_journal_events_consumed(trigger_report.get("journal_event_keys", []), run_id_current)
                set_stage("sleep", recommended_sleep_seconds=sleep_report["recommended_sleep_seconds"])
                site_manifest = publish_site(
                    storage=storage,
                    artifact_root=root,
                    publishing_cfg=program.publishing,
                    current_run_id=run_id_current,
                    program=program,
                    runtime_program_path=program_path,
                )
                write_json(
                    run_dir / "run_manifest.json",
                    {
                        "run_id": run_id_current,
                        "mandate_key": mandate_key,
                        "mandate": mandate_payload,
                        "trigger_report": trigger_report,
                        "case_count": 0,
                        "site_manifest": site_manifest,
                        "cycle_duration_sec": round(time.monotonic() - cycle_started, 3),
                    },
                )
                _copy_latest(run_dir, root)
                return run_dir

            set_stage("case_execution", selected_case_count=len(selected_cases), completed_case_count=0)
            case_manifests: List[Dict[str, Any]] = []
            all_analysis_reports: List[Dict[str, Any]] = []
            for case_index, case in enumerate(selected_cases, start=1):
                set_stage(
                    "case_execution",
                    selected_case_count=len(selected_cases),
                    completed_case_count=len(case_manifests),
                    case_index=case_index,
                    current_case_key=case["case_key"],
                    current_case_title=case["title"],
                )
                case_manifests.append(
                    _run_case(
                        storage=storage,
                        repo=repo,
                        program=program,
                        data_sources=data_sources,
                        policy=policy,
                        role_prompt_paths=role_prompt_paths,
                        schema_paths=schema_paths,
                        run_id=run_id_current,
                        run_dir=run_dir,
                        packet=packet,
                        directive_text=directive_text,
                        trigger_report=trigger_report,
                        case=case,
                        mandate_program=mandate_program,
                        mandate_key=mandate_key,
                        progress_hook=progress_hook,
                    )
                )
                all_analysis_reports.extend(case_manifests[-1].get("analysis_reports", []))
                set_stage(
                    "case_execution",
                    selected_case_count=len(selected_cases),
                    completed_case_count=len(case_manifests),
                    case_index=case_index,
                )

            _revalidate_position_awareness(
                data_sources=data_sources,
                program=program,
                packet=packet,
                phase="desk_pre_chief",
            )
            set_stage("desk_chief", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            snapshot = storage.load_memory_snapshot(
                max_hypotheses=int(program.memory["max_active_hypotheses"]),
                max_posts=int(program.forum["max_context_posts"]),
                max_notes=int(program.memory["max_memory_notes"]),
                max_docket=int(program.memory["max_docket_items"]),
                max_cases=int(program.cases["max_open_cases"]),
                truth_anchor=current_truth_anchor,
            )
            case_report_summaries = [item["summary_payload"] for item in case_manifests]
            desk_research_jobs = storage.load_recent_research_jobs(
                limit=int(_mandate_research_jobs_cfg(program, mandate_program).get("max_case_jobs", 16))
            )
            desk_memory_digest = storage.render_memory_digest(snapshot)
            desk_memory_digest_path = run_dir / "desk_memory_digest.md"
            write_text(desk_memory_digest_path, desk_memory_digest)
            desk_case_reports_path = run_dir / "desk_case_reports_input.json"
            write_json(desk_case_reports_path, {"case_reports": case_report_summaries})
            desk_artifact_access = _prompt_artifact_access(
                run_dir=run_dir,
                packet_path=run_dir / "research_packet.json",
                memory_digest_path=desk_memory_digest_path,
                extra_artifacts={
                    "desk_case_reports_json": desk_case_reports_path,
                    "trigger_report_json": run_dir / "trigger_report.json",
                },
            )
            chief_candidate_metas: List[Dict[str, Any]] = []
            if _mandate_execution_bool(mandate_program, "desk_chief", True):
                chief_prompt_limits = _prompt_limits(
                    policy,
                    int(program.prompting.get("operator_directive_chars", 6000)),
                    "chief_strategist",
                    mandate_program,
                )
                chief_timeout_sec = _live_role_timeout_sec(program, policy, "chief_strategist", mandate_program)
                chief_web_search_enabled = ("chief_strategist" in _web_search_roles(policy)) and not _final_synthesis_freeze_evidence(mandate_program)
                chief_role_kwargs = {
                    "repo_root": repo,
                    "role_name": "chief_strategist",
                    "system_prompt_path": system_prompt_path,
                    "role_prompt_path": role_prompt_paths["chief_strategist"],
                    "research_program_path": research_program_path,
                    "task_program_paths": ((mandate_program.path,) if mandate_program is not None else ()),
                    "schema_path": schema_paths["chief"],
                    "model": _role_model(policy, "chief_strategist"),
                    "fallback_models": _role_fallback_models(policy, "chief_strategist"),
                    "reasoning_effort": _role_reasoning_effort(policy, "chief_strategist"),
                    "approval_policy": _role_approval_policy(policy, "chief_strategist"),
                    "sandbox_mode": _role_sandbox_mode(policy, "chief_strategist"),
                    "web_search_enabled": chief_web_search_enabled,
                    "js_repl_node_path": policy.get("js_repl_node_path"),
                    "run_dir": run_dir,
                    "prompt_limits": chief_prompt_limits,
                    "timeout_sec": chief_timeout_sec,
                    "lease_root": lease_root,
                    "process_owner": {"kind": "run", "key": run_id_current},
                    "heartbeat_sec": max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
                }

                def _run_desk_chief_pass(*, artifact_stem: str, phase_payload: Dict[str, Any], chief_input_payload: Dict[str, Any], progress_stage: str):
                    desk_chief_briefing = _desk_chief_briefing(
                        packet=packet,
                        trigger_report=trigger_report,
                        case_report_summaries=case_report_summaries,
                        analysis_reports=all_analysis_reports,
                        desk_research_jobs=desk_research_jobs,
                        synthesis_state=chief_input_payload,
                    )
                    return run_agent_role(
                        program=program,
                        artifact_stem=artifact_stem,
                        context_sections=[
                            ("MANDATE JSON", mandate_payload),
                            ("PHASE JSON", phase_payload),
                            ("OPERATOR DIRECTIVE", directive_text),
                            ("SOURCE POLICY JSON", _source_policy(policy)),
                            ("ARTIFACT ACCESS JSON", desk_artifact_access),
                            ("DESK CHIEF BRIEFING JSON", desk_chief_briefing),
                        ],
                        heartbeat_callback=lambda update: _emit_progress(
                            progress_hook,
                            run_id=run_id_current,
                            stage=progress_stage,
                            run_dir=str(run_dir),
                            selected_case_count=len(case_manifests),
                            completed_case_count=len(case_manifests),
                            updated_at_utc=update.get("updated_at_utc"),
                            **_role_heartbeat_progress(update),
                        ),
                        **chief_role_kwargs,
                    )

                final_synthesis_samples = _final_synthesis_sample_count(mandate_program)
                chief_input_payload: Dict[str, Any] = {"case_reports": case_report_summaries}
                if final_synthesis_samples > 1:
                    candidate_outputs: List[Dict[str, Any]] = []
                    for sample_index in range(1, final_synthesis_samples + 1):
                        lens = _final_synthesis_lens(sample_index)
                        candidate_output, candidate_meta = _run_desk_chief_pass(
                            artifact_stem=f"desk__chief_candidate_{sample_index}",
                            phase_payload={
                                "round": "desk_chief_candidate",
                                "role": "chief_strategist",
                                "mode": "desk",
                                "mission": "Produce one independent final synthesis over the frozen desk evidence bundle.",
                                "sample_index": sample_index,
                                "final_synthesis_samples": final_synthesis_samples,
                                "freeze_final_evidence": _final_synthesis_freeze_evidence(mandate_program),
                                "synthesis_lens": lens,
                            },
                            chief_input_payload={"case_reports": case_report_summaries},
                            progress_stage=f"desk_chief:running:candidate:{sample_index}",
                        )
                        candidate_output = {
                            **candidate_output,
                            "_sample_index": sample_index,
                            "_lens_name": lens["lens_name"],
                        }
                        chief_candidate_metas.append({**candidate_meta, "sample_index": sample_index, "lens_name": lens["lens_name"]})
                        candidate_outputs.append(candidate_output)
                        candidate_output_path = run_dir / f"chief_candidate_{sample_index}.json"
                        candidate_meta_path = run_dir / f"chief_candidate_{sample_index}_meta.json"
                        write_json(candidate_output_path, candidate_output)
                        write_json(candidate_meta_path, chief_candidate_metas[-1])
                        _record_role_execution(storage=storage, run_id=run_id_current, role_name="chief_strategist", metadata=candidate_meta)
                    ensemble_summary = _chief_ensemble_summary(candidate_outputs)
                    ensemble_candidates_path = run_dir / "chief_ensemble_candidates.json"
                    ensemble_summary_path = run_dir / "chief_ensemble_summary.json"
                    write_json(ensemble_candidates_path, {"candidates": candidate_outputs})
                    write_json(ensemble_summary_path, ensemble_summary)
                    storage.record_artifact(run_id=run_id_current, artifact_type="chief_ensemble_candidates_json", path=ensemble_candidates_path, sha256=hash_file(ensemble_candidates_path))
                    storage.record_artifact(run_id=run_id_current, artifact_type="chief_ensemble_summary_json", path=ensemble_summary_path, sha256=hash_file(ensemble_summary_path))
                    chief_input_payload = {
                        "case_reports": case_report_summaries,
                        "ensemble_candidates": candidate_outputs,
                        "ensemble_summary": ensemble_summary,
                    }

                final_chief_output, final_chief_meta = _run_desk_chief_pass(
                    artifact_stem="desk__chief_strategist",
                    phase_payload={
                        "round": "desk_chief",
                        "role": "chief_strategist",
                        "mode": "desk",
                        "mission": replace_domain_text(
                            "Select scarce, high-quality PRIMARY actions across live cases and synthesize the desk-wide truth.",
                            packet,
                        ),
                        "freeze_final_evidence": _final_synthesis_freeze_evidence(mandate_program),
                        "final_synthesis_samples": final_synthesis_samples,
                        "aggregation_mode": "ensemble" if final_synthesis_samples > 1 else "single_pass",
                    },
                    chief_input_payload=chief_input_payload,
                    progress_stage="desk_chief:running:chief_strategist",
                )
                if chief_candidate_metas:
                    final_chief_meta = {
                        **final_chief_meta,
                        "ensemble_candidate_count": len(chief_candidate_metas),
                        "ensemble_candidate_total_duration_sec": round(
                            sum(float(item.get("duration_sec") or 0.0) for item in chief_candidate_metas),
                            3,
                        ),
                        "ensemble_candidate_total_prompt_chars": sum(int(item.get("prompt_chars") or 0) for item in chief_candidate_metas),
                }
                write_json(run_dir / "chief_strategist.json", final_chief_output)
                write_json(run_dir / "chief_strategist_meta.json", final_chief_meta)
                _record_role_execution(storage=storage, run_id=run_id_current, role_name="chief_strategist", metadata=final_chief_meta)
            else:
                final_chief_output = dict(case_manifests[-1]["case_output"]) if case_manifests else {
                    "cycle_decision": "sleep",
                    "objective_answered": True,
                    "completion_state": "completed",
                    "uncertainty_delta": "unchanged",
                    "residual_uncertainty": "No desk-level chief run.",
                    "recommended_sleep_seconds": int(program.supervisor.get("idle_sleep_sec", 3600)),
                    "executive_summary": "No desk-level chief run.",
                    "ranked_proposals": [],
                    "adjudications": [],
                    "forecast_contracts": [],
                    "role_assessments": [],
                    "process_findings": [],
                }
                final_chief_meta = {"duration_sec": 0.0, "prompt_chars": 0}
            final_chief_output, rejected_desk_contracts = _sanitize_chief_forecast_contracts(
                final_chief_output,
                scope_label="desk chief",
            )
            if rejected_desk_contracts:
                rejected_path = run_dir / "rejected_forecast_contracts.json"
                write_json(rejected_path, rejected_desk_contracts)
                storage.record_event(
                    run_id=run_id_current,
                    event_type="forecast_contract_rejected",
                    severity="elevated",
                    title="Rejected invalid desk forecast contracts",
                    body_markdown=(
                        f"Rejected {len(rejected_desk_contracts)} non-settleable forecast contract(s) "
                        "from desk chief output."
                    ),
                    payload={
                        "rejected_contract_count": len(rejected_desk_contracts),
                        "artifact_path": str(rejected_path),
                    },
                )
            write_json(run_dir / "chief_strategist.json", final_chief_output)
            write_json(run_dir / "chief_strategist_meta.json", final_chief_meta)
            brief_payload = {**final_chief_output, "analysis_reports": _analysis_result_summary(all_analysis_reports), "case_reports": case_report_summaries}
            write_text(run_dir / "brief.md", render_markdown_brief(brief_payload))
            for item in final_chief_output.get("adjudications", []):
                storage.record_adjudications(run_id=run_id_current, adjudications=[item], case_key=_case_key_for_hypothesis(case_manifests, item.get("hypothesis_key")))
            forecast_contract_keys: List[str] = []
            for item in final_chief_output.get("forecast_contracts", []):
                forecast_contract_keys.extend(
                    storage.record_forecast_contracts(
                        run_id=run_id_current,
                        contracts=[item],
                        case_key=_case_key_for_hypothesis(case_manifests, item.get("hypothesis_key")),
                        truth_anchor=current_truth_anchor,
                    )
                )
            storage.record_role_assessments(run_id=run_id_current, source_role="chief_strategist", assessments=final_chief_output.get("role_assessments", []))

            from .cycle import _store_indicator_requests  # local import to avoid widening module imports

            indicator_request_keys = _store_indicator_requests(storage, run_id_current, final_chief_output, program)
            set_stage("desk_artifacts", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            artifact_manifest = generate_artifacts(run_dir=run_dir, packet=packet, chief_output=final_chief_output)
            write_json(run_dir / "artifact_manifest.json", artifact_manifest)
            _record_generated_artifacts(storage, run_id_current, artifact_manifest)

            set_stage("memory", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            if _mandate_execution_bool(mandate_program, "memory_curator", True):
                memory_update_briefing = _memory_update_briefing(
                    packet=packet,
                    final_chief_output=final_chief_output,
                    case_report_summaries=case_report_summaries,
                    analysis_reports=all_analysis_reports,
                    desk_research_jobs=desk_research_jobs,
                )
                try:
                    memory_output, memory_meta = run_agent_role(
                        program=program,
                        repo_root=repo,
                        role_name="memory_curator",
                        artifact_stem="desk__memory_curator",
                        system_prompt_path=system_prompt_path,
                        role_prompt_path=role_prompt_paths["memory_curator"],
                        research_program_path=research_program_path,
                        role_program_paths=(program.role_program_map().get("memory_curator", ()) if callable(getattr(program, "role_program_map", None)) else ()),
                        task_program_paths=task_program_paths,
                        schema_path=schema_paths["memory"],
                        model=_role_model(policy, "memory_curator"),
                        fallback_models=_role_fallback_models(policy, "memory_curator"),
                        reasoning_effort=_role_reasoning_effort(policy, "memory_curator"),
                        approval_policy=_role_approval_policy(policy, "memory_curator"),
                        sandbox_mode=_role_sandbox_mode(policy, "memory_curator"),
                        web_search_enabled=False,
                        js_repl_node_path=policy.get("js_repl_node_path"),
                        run_dir=run_dir,
                        context_sections=[
                            ("MANDATE JSON", mandate_payload),
                            ("PHASE JSON", {"round": "memory", "role": "memory_curator", "mode": "desk", "mission": "Update global desk memory, cases, and docket based on this run."}),
                            ("SOURCE POLICY JSON", _source_policy(policy)),
                            ("ARTIFACT ACCESS JSON", desk_artifact_access),
                            ("FORUM CONTEXT MARKDOWN", desk_memory_digest),
                            ("MEMORY UPDATE BRIEFING JSON", memory_update_briefing),
                        ],
                        prompt_limits=_prompt_limits(policy, int(program.prompting.get("operator_directive_chars", 6000)), "memory_curator", mandate_program),
                        timeout_sec=_role_timeout_sec(policy, "memory_curator", mandate_program),
                        lease_root=lease_root,
                        process_owner={"kind": "run", "key": run_id_current},
                        heartbeat_sec=max(5, int(program.runtime.get("health_heartbeat_sec", 30))),
                        heartbeat_callback=lambda update: _emit_progress(
                            progress_hook,
                            run_id=run_id_current,
                            stage="memory:running:memory_curator",
                            run_dir=str(run_dir),
                            selected_case_count=len(case_manifests),
                            completed_case_count=len(case_manifests),
                            updated_at_utc=update.get("updated_at_utc"),
                            **_role_heartbeat_progress(update),
                        ),
                    )
                except RuntimeError as exc:
                    memory_output = {"hypothesis_actions": [], "memory_notes": [], "docket_updates": []}
                    memory_meta = {
                        "role": "memory_curator",
                        "artifact_stem": "desk__memory_curator",
                        "status": "failed",
                        "error": str(exc),
                    }
                    write_json(run_dir / "memory_curator_error.json", {"error": str(exc)})
                    write_json(run_dir / "memory_curator_meta.json", memory_meta)
                    _emit_progress(
                        progress_hook,
                        run_id=run_id_current,
                        stage="memory:failed:memory_curator",
                        run_dir=str(run_dir),
                        selected_case_count=len(case_manifests),
                        completed_case_count=len(case_manifests),
                        error=str(exc),
                    )
                else:
                    write_json(run_dir / "memory_curator.json", memory_output)
                    write_json(run_dir / "memory_curator_meta.json", memory_meta)
                    _record_role_execution(storage=storage, run_id=run_id_current, role_name="memory_curator", metadata=memory_meta)
                    storage.apply_memory_actions(
                        run_id=run_id_current,
                        memory_actions=memory_output,
                        truth_anchor=current_truth_anchor,
                    )
            else:
                memory_output = {"hypothesis_actions": [], "memory_notes": [], "docket_updates": []}
                memory_meta = {"duration_sec": 0.0, "prompt_chars": 0}

            set_stage("quant_engineering", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            engineering_manifest = _run_quant_engineer_if_needed(
                storage=storage,
                repo=repo,
                program=program,
                policy=policy,
                role_prompt_paths=role_prompt_paths,
                schema_paths=schema_paths,
                run_dir=run_dir,
                packet=packet,
                directive_text=directive_text,
                prompt_limits=_prompt_limits(policy, int(program.prompting.get("operator_directive_chars", 6000)), "quant_engineer", mandate_program),
                web_roles=_web_search_roles(policy),
                mandate_program=mandate_program,
                mandate_key=mandate_key,
            )

            set_stage("process_report", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            process_report = _build_desk_process_report(
                run_id=run_id_current,
                final_chief_output=final_chief_output,
                final_chief_meta=final_chief_meta,
                memory_meta=memory_meta,
                case_manifests=case_manifests,
                all_analysis_reports=all_analysis_reports,
                engineering_manifest=engineering_manifest,
                indicator_request_keys=indicator_request_keys,
                cycle_duration_sec=time.monotonic() - cycle_started,
            )
            process_report_manifest = _write_process_report(
                storage=storage,
                run_id=run_id_current,
                run_dir=run_dir,
                process_report=process_report,
                mandate_key=mandate_key,
                truth_anchor=current_truth_anchor,
            )
            mandate_evaluation = _build_mandate_evaluation(
                mandate_program=mandate_program,
                final_chief_output=final_chief_output,
                case_manifests=case_manifests,
                all_analysis_reports=all_analysis_reports,
                process_report=process_report,
                run_research_jobs=storage.load_run_research_jobs(run_id_current),
            )
            write_json(run_dir / "mandate_evaluation.json", mandate_evaluation)
            run_status = "waiting_research" if mandate_evaluation.get("completion_state") == "waiting_research" else "completed"
            async_service = None
            if run_status == "waiting_research":
                async_service = ensure_research_worker(
                    runtime_program_path=program_path,
                    reason_run_id=run_id_current,
                )
            storage.record_run_complete(
                run_id_current,
                run_status,
                final_chief_output["cycle_decision"],
                int(final_chief_output["recommended_sleep_seconds"]),
                final_chief_output["executive_summary"],
                truth_anchor=current_truth_anchor,
            )
            proposal_ledger_manifest = reconcile_proposal_ledger(
                storage=storage,
                program=program,
                data_sources=data_sources,
                run_id=run_id_current,
                run_dir=run_dir,
                packet=packet,
                final_chief_output=final_chief_output,
                artifact_manifest=artifact_manifest,
                case_manifests=case_manifests,
            )
            truth_scoring_manifest = reconcile_truth_scoring(
                storage=storage,
                program=program,
                policy=policy,
                data_sources=data_sources,
                run_id=run_id_current,
                run_dir=run_dir,
            )
            truth_scorecard_pack = compact_truth_scorecard(truth_scoring_manifest.get("truth_scorecard") or {})
            truth_settlement_summary = dict(truth_scoring_manifest.get("settlement_summary") or {})
            settlement_summary_text = (
                f"{truth_settlement_summary.get('settled_count', 0)} forecast contracts settled, "
                f"{truth_settlement_summary.get('expired_count', 0)} expired, "
                f"chief accuracy {(truth_scorecard_pack.get('chief_accuracy') or {}).get('accuracy')}."
            )
            brief_payload["settlement_status"] = "truth_scored"
            brief_payload["settlement_summary"] = settlement_summary_text
            brief_payload["truth_scorecard"] = truth_scorecard_pack
            write_text(run_dir / "brief.md", render_markdown_brief(brief_payload))
            process_report["truth_settlement"] = {
                "settlement_summary": truth_settlement_summary,
                "truth_scorecard_path": truth_scoring_manifest.get("truth_scorecard_path"),
                "policy_adjustment_candidates": [
                    {
                        "title": item.get("title"),
                        "priority": item.get("priority"),
                        "target_surface": item.get("target_surface"),
                    }
                    for item in list(truth_scoring_manifest.get("policy_adjustment_candidates") or [])[:4]
                ],
            }
            process_report["truth_scorecard"] = truth_scorecard_pack
            process_report.setdefault("metrics", {})
            process_report["metrics"].update(
                {
                    "truth_contract_count": int(truth_scorecard_pack.get("contract_count") or 0),
                    "truth_open_contract_count": int(truth_scorecard_pack.get("open_count") or 0),
                    "truth_accuracy": (truth_scorecard_pack.get("overall") or {}).get("accuracy"),
                    "chief_truth_accuracy": (truth_scorecard_pack.get("chief_accuracy") or {}).get("accuracy"),
                    "abstention_precision": (truth_scorecard_pack.get("abstention_precision") or {}).get("accuracy"),
                    "skeptic_rescue_rate": (truth_scorecard_pack.get("skeptic_rescue") or {}).get("rescue_rate"),
                }
            )
            write_json(run_dir / "process_report.json", process_report)
            write_text(run_dir / "process_report.md", render_process_report(process_report))
            mandate_evaluation["truth_settlement"] = truth_settlement_summary
            mandate_evaluation["truth_scorecard"] = truth_scorecard_pack
            write_json(run_dir / "mandate_evaluation.json", mandate_evaluation)
            audit_pack_manifest = build_audit_packs(
                storage=storage,
                run_id=run_id_current,
                run_dir=run_dir,
                packet=packet,
                chief_output=final_chief_output,
                process_report=process_report,
            )
            for proposal in _actionable_proposals(final_chief_output):
                storage.record_event(
                    run_id=run_id_current,
                    event_type="action_proposed",
                    severity="elevated",
                    title=f"Action proposed: {proposal['action']} {proposal['venue']}",
                    body_markdown=(
                        f"{proposal['thesis']}\n\n"
                        f"Why now: {proposal['why_now']}\n\n"
                        f"Trigger: {proposal['trigger']}\n\n"
                        f"Invalidation: {proposal['invalidation']}\n\n"
                        f"Position interaction: {proposal['position_interaction']}"
                    ),
                    payload={
                        "action": proposal["action"],
                        "venue": proposal["venue"],
                        "expression": proposal["expression"],
                        "confidence": proposal["confidence"],
                        "novelty_score": proposal["novelty_score"],
                        "hypothesis_key": proposal.get("hypothesis_key"),
                        "operator_attention_required": True,
                    },
                    case_key=_case_key_for_hypothesis(case_manifests, proposal.get("hypothesis_key")),
                )
            if trigger_report.get("material_wake"):
                storage.record_event(
                    run_id=run_id_current,
                    event_type="material_cycle_completed",
                    severity="normal",
                    title=f"Material desk cycle completed: {final_chief_output['cycle_decision']}",
                    body_markdown=final_chief_output["executive_summary"],
                    payload={
                        "cycle_decision": final_chief_output["cycle_decision"],
                        "recommended_sleep_seconds": int(final_chief_output["recommended_sleep_seconds"]),
                        "proposal_count": len(final_chief_output.get("ranked_proposals", [])),
                        "indicator_request_count": len(indicator_request_keys),
                        "publication_candidate_count": process_report["metrics"].get("publication_candidate_count", 0),
                    },
                )
            storage.mark_scheduler_journal_events_consumed(trigger_report.get("journal_event_keys", []), run_id_current)
            set_stage(
                "completed",
                selected_case_count=len(case_manifests),
                completed_case_count=len(case_manifests),
                cycle_decision=final_chief_output["cycle_decision"],
                recommended_sleep_seconds=int(final_chief_output["recommended_sleep_seconds"]),
            )
            set_stage("site_publish", selected_case_count=len(case_manifests), completed_case_count=len(case_manifests))
            site_manifest = publish_site(
                storage=storage,
                artifact_root=root,
                publishing_cfg=program.publishing,
                current_run_id=run_id_current,
                program=program,
                runtime_program_path=program_path,
            )
            manifest = {
                "run_id": run_id_current,
                "mandate_key": mandate_key,
                "mandate": mandate_payload,
                "generated_at_utc": utc_timestamp(),
                "directive_path": None if resolved_directive_path is None else str(resolved_directive_path),
                "policy_hash": hash_file(policy_path),
                "research_packet_hash": packet["freshness_and_lineage"]["research_packet_hash"],
                "trigger_report": trigger_report,
                "truth_anchor": current_truth_anchor,
                "case_manifests": case_report_summaries,
                "indicator_request_keys": indicator_request_keys,
                "analysis_reports": _analysis_result_summary(all_analysis_reports),
                "forecast_contract_keys": forecast_contract_keys,
                "artifact_manifest": artifact_manifest,
                "process_report_manifest": process_report_manifest,
                "mandate_evaluation": mandate_evaluation,
                "async_service": async_service,
                "proposal_ledger_manifest": proposal_ledger_manifest,
                "truth_scoring_manifest": truth_scoring_manifest,
                "audit_pack_manifest": audit_pack_manifest,
                "engineering_manifest": engineering_manifest,
                "site_manifest": site_manifest,
                "cycle_duration_sec": round(time.monotonic() - cycle_started, 3),
            }
            write_json(run_dir / "run_manifest.json", manifest)
            settled_research_jobs = storage.load_run_research_jobs(run_id_current)
            settled_counts = _research_job_status_counts(settled_research_jobs)
            if settled_research_jobs and settled_counts["queued"] == 0 and settled_counts["running"] == 0:
                reconcile_run_after_async(
                    runtime_program_path=program_path,
                    run_id=run_id_current,
                    force=True,
                )
            _copy_latest(run_dir, root)
            return run_dir
        finally:
            if options_conn is not None:
                options_conn.close()
            if macro_conn is not None:
                macro_conn.close()
            if indicator_conn is not None:
                indicator_conn.close()
            if market_conn is not None:
                market_conn.close()
    except Exception as exc:
        _write_failure_report(
            storage=storage,
            run_id=run_id_current,
            run_dir=run_dir,
            stage=stage,
            error=exc,
            lease_root=lease_root,
        )
        raise
    finally:
        if cycle_lock_handle is not None:
            _release_cycle_lock(cycle_lock_handle)
        storage.close()


def daemon(
    program_path: Path,
    data_sources_path: Path,
    directive_override: str | None,
    run_id_prefix: str,
    max_cycles: int | None = None,
    force: bool = False,
    max_runtime_seconds: int | None = None,
) -> None:
    program = load_program(program_path)
    health_file = program.resolve_path(program.runtime.get("health_path", "var/health/hl_confinia_health.json"))
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    heartbeat_sec = max(5, int(program.runtime.get("health_heartbeat_sec", 30)))
    health_state: Dict[str, Any] = {
        "component": "confinia",
        "status": "ok",
        "issues": [],
        "state": "starting",
        "artifact_root": str(artifact_root(program)),
        "state_db_path": str(state_db_path(program)),
        "run_id_prefix": run_id_prefix,
        "last_run_id": None,
        "last_success_run_id": None,
        "last_run_dir": None,
        "current_run_id": None,
        "current_stage": None,
        "current_case_key": None,
        "current_case_title": None,
        "case_index": None,
        "selected_case_count": None,
        "completed_case_count": None,
        "last_progress_at_utc": None,
        "current_role_name": None,
        "current_role_artifact_stem": None,
        "current_role_heartbeat_at_utc": None,
        "current_role_live_artifacts": None,
        "current_role_output_ready": None,
        "last_cycle_decision": None,
        "last_recommended_sleep_seconds": None,
        "last_error": None,
        "consecutive_failures": 0,
        "next_wake_at_utc": None,
        "max_runtime_seconds": max_runtime_seconds,
        "research_jobs": {},
    }

    def refresh_research_jobs() -> None:
        try:
            storage = Storage(state_db_path(program))
            try:
                counts = storage.load_research_job_counts()
                if not isinstance(counts, dict):
                    counts = {}
                active_rows = storage.load_recent_research_jobs(limit=6, statuses=["queued", "running"])
                if not isinstance(active_rows, list):
                    active_rows = []
                health_state["research_jobs"] = {
                    **counts,
                    "active": render_research_job_summary(active_rows),
                }
            finally:
                storage.close()
        except Exception:
            health_state["research_jobs"] = {}

    def flush_health() -> None:
        refresh_research_jobs()
        ensure_dir(health_file.parent)
        now_ms = int(time.time() * 1000)
        write_json(
            health_file,
            {
                **health_state,
                "updated_at_ms": now_ms,
                "updated_at_utc": utc_timestamp(),
            },
        )

    def sleep_with_heartbeat(total_seconds: int) -> None:
        deadline_monotonic = time.monotonic() + max(0, int(total_seconds))
        while True:
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0:
                break
            flush_health()
            time.sleep(min(float(heartbeat_sec), remaining))

    cycles = 0
    consecutive_failures = 0
    deadline = time.time() + max_runtime_seconds if max_runtime_seconds is not None else None

    def apply_progress(update: Dict[str, Any]) -> None:
        field_map = {
            "current_run_id": "run_id",
            "current_stage": "stage",
            "current_case_key": "current_case_key",
            "current_case_title": "current_case_title",
            "case_index": "case_index",
            "selected_case_count": "selected_case_count",
            "completed_case_count": "completed_case_count",
            "last_progress_at_utc": "updated_at_utc",
            "current_role_name": "current_role_name",
            "current_role_artifact_stem": "current_role_artifact_stem",
            "current_role_heartbeat_at_utc": "current_role_heartbeat_at_utc",
            "current_role_live_artifacts": "current_role_live_artifacts",
            "current_role_output_ready": "current_role_output_ready",
        }
        for target_key, source_key in field_map.items():
            if source_key in update and update.get(source_key) is not None:
                health_state[target_key] = update.get(source_key)
        run_dir_value = update.get("run_dir")
        if run_dir_value:
            health_state["last_run_dir"] = str(run_dir_value)
        run_id_value = update.get("run_id")
        if run_id_value:
            health_state["last_run_id"] = run_id_value

    def run_cycle_once() -> Path:
        result: Dict[str, Any] = {}

        def target() -> None:
            try:
                default_mandate_path = None
                resolver = getattr(program, "default_mandate_program_path", None)
                if callable(resolver):
                    default_mandate_path = resolver()
                if default_mandate_path is None:
                    result["run_dir"] = cycle(
                        program_path,
                        data_sources_path,
                        directive_override,
                        run_id_prefix,
                        force=force,
                        progress_hook=apply_progress,
                    )
                else:
                    from .mandates import run_mandate

                    result["run_dir"] = run_mandate(
                        runtime_program_path=program_path,
                        data_sources_path=data_sources_path,
                        mandate_program_path=default_mandate_path,
                        directive_override=directive_override,
                        run_id_prefix=run_id_prefix,
                        force=force,
                        progress_hook=apply_progress,
                    )
            except BaseException as exc:  # pragma: no cover - re-raised on caller thread
                result["exc"] = exc

        worker = threading.Thread(target=target, name="confinia-cycle", daemon=True)
        worker.start()
        join_timeout = min(float(heartbeat_sec), 1.0)
        while worker.is_alive():
            flush_health()
            worker.join(timeout=join_timeout)
        worker.join()
        if "exc" in result:
            raise result["exc"]
        return result["run_dir"]

    def reap_processes_if_needed() -> List[Dict[str, Any]]:
        try:
            reconciliation_storage = Storage(state_db_path(program))
            try:
                active_run_ids = reconciliation_storage.load_active_run_ids()
                active_job_keys = reconciliation_storage.load_active_research_job_keys()
                if not isinstance(active_run_ids, list):
                    active_run_ids = []
                if not isinstance(active_job_keys, list):
                    active_job_keys = []
                return reap_orphaned_process_leases(
                    lease_root,
                    active_run_ids=active_run_ids,
                    active_job_keys=active_job_keys,
                )
            finally:
                reconciliation_storage.close()
        except Exception:
            return []

    flush_health()
    reaped = reap_processes_if_needed()
    if reaped:
        reconciliation_storage = Storage(state_db_path(program))
        try:
            reconciliation_storage.record_event(
                run_id=None,
                event_type="orphaned_processes_reaped",
                severity="elevated",
                title="Reaped orphaned Codex subprocesses",
                body_markdown=f"reaped={len(reaped)}",
                payload={"reaped": reaped},
            )
        finally:
            reconciliation_storage.close()
    while max_cycles is None or cycles < max_cycles:
        if deadline is not None and time.time() >= deadline:
            break
        if not force:
            reap_processes_if_needed()
            health_state.update(
                {
                    "state": "probing",
                    "status": "ok" if consecutive_failures == 0 else "degraded",
                    "issues": [] if consecutive_failures == 0 else list(health_state.get("issues") or []),
                    "current_stage": "scheduler_probe",
                    "current_run_id": None,
                    "current_case_key": None,
                    "current_case_title": None,
                    "case_index": None,
                    "current_role_name": None,
                    "current_role_artifact_stem": None,
                    "current_role_heartbeat_at_utc": None,
                    "current_role_live_artifacts": None,
                    "current_role_output_ready": None,
                }
            )
            flush_health()
            probe_result = _scheduler_probe(
                program_path=program_path,
                data_sources_path=data_sources_path,
                force=force,
            )
            if not probe_result["run_full_cycle"]:
                cycles += 1
                wait_seconds = int(probe_result["wait_seconds"])
                trigger_report = probe_result["trigger_report"]
                health_state.update(
                    {
                        "state": "waiting_for_events",
                        "status": "ok",
                        "issues": [],
                        "current_stage": None,
                        "current_run_id": None,
                        "current_case_key": None,
                        "current_case_title": None,
                        "case_index": None,
                        "current_role_name": None,
                        "current_role_artifact_stem": None,
                        "current_role_heartbeat_at_utc": None,
                        "current_role_live_artifacts": None,
                        "current_role_output_ready": None,
                        "last_error": None,
                        "consecutive_failures": 0,
                        "last_cycle_decision": "sleep",
                        "last_recommended_sleep_seconds": trigger_report.get("recommended_sleep_seconds"),
                        "last_completed_at_utc": utc_timestamp(),
                        "next_wake_at_utc": _iso_after(wait_seconds),
                    }
                )
                flush_health()
                if max_cycles is not None and cycles >= max_cycles:
                    break
                if deadline is not None and time.time() + wait_seconds >= deadline:
                    break
                sleep_with_heartbeat(wait_seconds)
                continue
        health_state.update(
            {
                "state": "running_cycle",
                "status": "ok" if consecutive_failures == 0 else "degraded",
                "issues": [] if consecutive_failures == 0 else list(health_state.get("issues") or []),
                "last_started_at_utc": utc_timestamp(),
                "next_wake_at_utc": None,
            }
        )
        flush_health()
        try:
            run_dir = run_cycle_once()
        except CycleInvalidated as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            health_state.update(
                {
                    "state": "refreshing",
                    "status": "ok",
                    "issues": [f"cycle_invalidated:{exc.reason}"],
                    "current_stage": None,
                    "current_case_key": None,
                    "current_case_title": None,
                    "current_role_name": None,
                    "current_role_artifact_stem": None,
                    "current_role_heartbeat_at_utc": None,
                    "current_role_live_artifacts": None,
                    "current_role_output_ready": None,
                    "last_error": error_text,
                    "next_wake_at_utc": _iso_after(2),
                }
            )
            flush_health()
            print(
                {
                    "event": "cycle_invalidated",
                    "reason": exc.reason,
                    "error_message": str(exc),
                }
            )
            if deadline is not None and time.time() + 2 >= deadline:
                break
            sleep_with_heartbeat(2)
            continue
        except Exception as exc:
            cycles += 1
            consecutive_failures += 1
            error_text = f"{type(exc).__name__}: {exc}"
            backoff_seconds = _rate_limit_backoff_seconds(error_text)
            if backoff_seconds is None:
                backoff_seconds = _failure_backoff_seconds(program, consecutive_failures)
            health_state.update(
                {
                    "state": "backoff",
                    "status": "degraded",
                    "issues": [f"cycle_failed:{error_text}"],
                    "current_stage": None,
                    "current_case_key": None,
                    "current_case_title": None,
                    "current_role_name": None,
                    "current_role_artifact_stem": None,
                    "current_role_heartbeat_at_utc": None,
                    "current_role_live_artifacts": None,
                    "current_role_output_ready": None,
                    "last_error": error_text,
                    "consecutive_failures": consecutive_failures,
                    "last_failure_at_utc": utc_timestamp(),
                    "next_wake_at_utc": _iso_after(backoff_seconds),
                }
            )
            flush_health()
            print({
                "event": "cycle_failed",
                "cycles": cycles,
                "consecutive_failures": consecutive_failures,
                "backoff_seconds": backoff_seconds,
                "error_type": type(exc).__name__,
                "error_message": str(exc),
            })
            if max_cycles is not None and cycles >= max_cycles:
                break
            if deadline is not None and time.time() + backoff_seconds >= deadline:
                break
            sleep_with_heartbeat(backoff_seconds)
            continue
        consecutive_failures = 0
        chief_path = run_dir / "chief_strategist.json"
        if chief_path.exists():
            chief_output = load_json(chief_path)
            sleep_seconds = int(chief_output.get("recommended_sleep_seconds", 0))
            cycle_decision = chief_output.get("cycle_decision")
        else:
            sleep_report = load_json(run_dir / "sleep_report.json")
            sleep_seconds = int(sleep_report.get("recommended_sleep_seconds", 0))
            cycle_decision = sleep_report.get("cycle_decision", "sleep")
        cycles += 1
        next_probe_seconds = sleep_seconds
        if not force:
            scheduler_storage = Storage(state_db_path(program))
            try:
                next_probe_seconds = _scheduler_wait_seconds(
                    scheduler_storage,
                    program.supervisor,
                    utc_timestamp(),
                )
            finally:
                scheduler_storage.close()
        health_state.update(
            {
                "state": "sleeping",
                "status": "ok",
                "issues": [],
                "last_error": None,
                "consecutive_failures": 0,
                "last_run_id": run_dir.name,
                "last_success_run_id": run_dir.name,
                "last_run_dir": str(run_dir),
                "current_run_id": None,
                "current_stage": None,
                "current_case_key": None,
                "current_case_title": None,
                "case_index": None,
                "current_role_name": None,
                "current_role_artifact_stem": None,
                "current_role_heartbeat_at_utc": None,
                "current_role_live_artifacts": None,
                "current_role_output_ready": None,
                "last_cycle_decision": cycle_decision,
                "last_recommended_sleep_seconds": sleep_seconds,
                "last_completed_at_utc": utc_timestamp(),
                "next_wake_at_utc": _iso_after(next_probe_seconds),
            }
        )
        flush_health()
        if max_cycles is not None and cycles >= max_cycles:
            break
        if deadline is not None and time.time() + next_probe_seconds >= deadline:
            break
        sleep_with_heartbeat(max(1, next_probe_seconds))
    health_state.update(
        {
            "state": "stopped",
            "current_run_id": None,
            "current_stage": None,
            "current_case_key": None,
            "current_case_title": None,
            "current_role_name": None,
            "current_role_artifact_stem": None,
            "current_role_heartbeat_at_utc": None,
            "current_role_live_artifacts": None,
            "current_role_output_ready": None,
            "next_wake_at_utc": None,
        }
    )
    flush_health()
