from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from .agent_runtime import run_agent_role, runtime_health
from .analysis_lane import build_workspace_manifest, collect_analysis_requests, prepare_analysis_workspace, render_analysis_report, verify_created_artifacts
from .artifacts import generate_artifacts
from .config import _load_toml, load_data_sources, load_program
from .context_files import prepare_task_program_bundle
from .domain_profile import replace_domain_text
from .governance import normalize_indicator_request_payload, validate_engineering_plan
from .mandate_program import MandateProgram
from .packet import build_research_packet, evaluate_triggers
from .process_leases import cancel_process_leases
from .positions import fetch_position_awareness
from .publisher import publish_site
from .render import render_forum_snapshot, render_markdown_brief, render_process_report
from .source_access import (
    load_indicator_snapshot,
    load_macro_snapshot,
    load_market_state,
    load_options_snapshot,
    source_connection,
)
from .storage import Storage
from .truth_intelligence import compact_truth_scorecard
from .util import (
    canonical_json,
    ensure_dir,
    excerpt,
    hash_bundle,
    hash_file,
    load_json,
    read_text,
    run_id,
    sha256_text,
    utc_timestamp,
    write_json,
    write_text,
)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def workspace_root(program) -> Path:
    root = getattr(program, "root", None)
    if isinstance(root, Path):
        return root.resolve()
    return repo_root()


def _load_policy(path: Path) -> Dict[str, Any]:
    return _load_toml(path)


def _state_issue_text(state: Dict[str, Any] | None) -> str | None:
    issues = [str(item).strip() for item in (state or {}).get("issues", []) or [] if str(item).strip()]
    if not issues:
        return None
    return "; ".join(issues)


def _validate_source_state(source_name: str, state: Dict[str, Any] | None, *, required: bool) -> str | None:
    issue_text = _state_issue_text(state)
    if issue_text and required:
        raise RuntimeError(f"required {source_name} source unhealthy: {issue_text}")
    return issue_text


def artifact_root(program) -> Path:
    return ensure_dir(program.resolve_path(program.runtime.get("artifact_root", "var/confinia")))


def state_db_path(program) -> Path:
    return program.resolve_path(program.runtime.get("state_db_path", "var/confinia/state/confinia.sqlite"))


def cycle_lock_path(program) -> Path:
    root = artifact_root(program)
    return ensure_dir(root / "locks") / "cycle.lock"


def _read_cycle_lock_payload(lock_path: Path) -> Dict[str, Any]:
    try:
        text = lock_path.read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"raw": excerpt(text, 240)}
    return payload if isinstance(payload, dict) else {}


def _acquire_cycle_lock(lock_path: Path, *, owner_run_id: str, mandate_key: str | None) -> tuple[Any, Dict[str, Any]]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        payload = _read_cycle_lock_payload(lock_path)
        handle.close()
        raise CycleInvalidated(
            "another cycle already holds the runtime lock",
            reason="cycle_lock_held",
            current_state={
                "lock_path": str(lock_path),
                "holder": payload,
            },
        ) from exc
    payload = {
        "run_id": owner_run_id,
        "mandate_key": mandate_key,
        "pid": int(os.getpid()),
        "acquired_at_utc": utc_timestamp(),
    }
    handle.seek(0)
    handle.truncate()
    handle.write(json.dumps(payload, sort_keys=True))
    handle.flush()
    return handle, payload


def _release_cycle_lock(handle: Any) -> None:
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def directive_path(program, override: str | None) -> Path:
    if override:
        return Path(override).resolve()
    raw = program.operator.get("directive_path")
    if not raw:
        raise RuntimeError("directive path required via --directive or [operator].directive_path")
    return program.resolve_path(raw)


def optional_directive_path(program, override: str | None) -> Path | None:
    if override:
        return Path(override).resolve()
    raw = program.operator.get("directive_path")
    if not raw:
        return None
    return program.resolve_path(raw)


def load_operator_directive(program, override: str | None) -> tuple[Path | None, str]:
    path = optional_directive_path(program, override)
    if path is None:
        return None, ""
    if override:
        return path, read_text(path)
    try:
        return path, read_text(path)
    except FileNotFoundError:
        return path, ""


def _copy_latest(run_dir: Path, root: Path) -> None:
    latest_dir = ensure_dir(root / "latest")
    for path in latest_dir.iterdir():
        if path.is_file() or path.is_symlink():
            path.unlink()
        else:
            shutil.rmtree(path)
    for item in run_dir.iterdir():
        target = latest_dir / item.name
        if item.is_file():
            shutil.copy2(item, target)
        elif item.is_dir():
            shutil.copytree(item, target)


def _record_role_execution(
    *,
    storage: Storage,
    run_id: str,
    role_name: str,
    metadata: Dict[str, Any],
    hypothesis_key: str | None = None,
    proposal_rank: int | None = None,
    workspace_dir: Path | None = None,
    workspace_manifest_path: Path | None = None,
    workspace_manifest_sha256: str | None = None,
    case_key: str | None = None,
) -> str:
    artifacts = metadata.get("artifacts", {})
    artifact_specs = [
        ("role_prompt_txt", artifacts.get("prompt_path"), artifacts.get("prompt_sha256")),
        ("role_output_json", artifacts.get("output_path"), artifacts.get("output_sha256")),
        ("role_trace_jsonl", artifacts.get("jsonl_path"), artifacts.get("jsonl_sha256")),
        ("role_stderr_txt", artifacts.get("stderr_path"), artifacts.get("stderr_sha256")),
        ("role_trace_events_json", artifacts.get("trace_events_path"), artifacts.get("trace_events_sha256")),
    ]
    if workspace_manifest_path is not None and workspace_manifest_sha256 is not None:
        artifact_specs.append(("analysis_workspace_manifest", str(workspace_manifest_path), workspace_manifest_sha256))
    for artifact_type, raw_path, sha256 in artifact_specs:
        if not raw_path or not sha256:
            continue
        storage.record_artifact(
            run_id=run_id,
            artifact_type=artifact_type,
            path=Path(raw_path),
            sha256=sha256,
            hypothesis_key=hypothesis_key,
            proposal_rank=proposal_rank,
            case_key=case_key,
        )
    return storage.record_role_execution(
        run_id=run_id,
        role_name=role_name,
        metadata=metadata,
        workspace_dir=workspace_dir,
        workspace_manifest_path=workspace_manifest_path,
        workspace_manifest_sha256=workspace_manifest_sha256,
        case_key=case_key,
    )


def _mandate_execution_bool(mandate_program: MandateProgram | None, key: str, default: bool) -> bool:
    if mandate_program is None:
        return default
    return mandate_program.execution_bool(key, default)


def _prompt_limits(
    policy: Dict[str, Any],
    directive_chars: int,
    role_name: str | None = None,
    mandate_program: MandateProgram | None = None,
) -> Dict[str, int]:
    override = _role_override(policy, role_name) if role_name else {}

    def limit(key: str, default: int) -> int:
        return int(override.get(key, policy.get(key, default)))

    limits = {
        "RESEARCH PROGRAM": limit("prompt_max_research_program_chars", 16000),
        "ROLE PROGRAM": limit("prompt_max_role_program_chars", 12000),
        "TASK PROGRAM": limit("prompt_max_task_program_chars", 14000),
        "MANDATE JSON": limit("prompt_max_mandate_chars", 12000),
        "OPERATOR DIRECTIVE": int(override.get("operator_directive_chars", directive_chars)),
        "ARTIFACT ACCESS JSON": limit("prompt_max_artifact_access_chars", 4000),
        "CASE DOSSIER JSON": limit("prompt_max_case_dossier_chars", 12000),
        "RESEARCH PACKET JSON": limit("prompt_max_research_packet_chars", 32000),
        "ROLE EVIDENCE BRIEF JSON": limit("prompt_max_role_evidence_brief_chars", 22000),
        "EDITOR BRIEFING JSON": limit("prompt_max_editor_briefing_chars", 18000),
        "CASE CHIEF BRIEFING JSON": limit("prompt_max_case_chief_briefing_chars", 22000),
        "DESK CHIEF BRIEFING JSON": limit("prompt_max_desk_chief_briefing_chars", 26000),
        "MEMORY UPDATE BRIEFING JSON": limit("prompt_max_memory_update_briefing_chars", 18000),
        "FORUM CONTEXT MARKDOWN": limit("prompt_max_forum_context_chars", 18000),
        "MEMORY DIGEST MARKDOWN": limit("prompt_max_memory_digest_chars", 12000),
        "TRIGGER REPORT JSON": limit("prompt_max_trigger_report_chars", 4000),
        "SOURCE POLICY JSON": limit("prompt_max_source_policy_chars", 6000),
        "RESEARCH JOB SUMMARY JSON": limit("prompt_max_research_job_summary_chars", 6000),
        "ANALYSIS REQUEST JSON": limit("prompt_max_analysis_request_chars", 12000),
        "ANALYSIS RESULT JSON": limit("prompt_max_analysis_result_chars", 16000),
        "ANALYSIS WORKSPACE JSON": 4000,
        "PHASE JSON": 2000,
        "SKEPTIC REPORT JSON": limit("prompt_max_skeptic_chars", 12000),
        "CHIEF INPUT JSON": limit("prompt_max_chief_input_chars", 18000),
        "INDICATOR REQUEST JSON": limit("prompt_max_indicator_request_chars", 12000),
        "CONTEXT DIGEST MARKDOWN": limit("prompt_max_context_digest_chars", 12000),
        "CONTEXT SPINE JSON": limit("prompt_max_context_spine_chars", 20000),
        "SCENARIO REQUEST JSON": limit("prompt_max_analysis_request_chars", 12000),
        "SCENARIO WORLD JSON": limit("prompt_max_analysis_result_chars", 16000),
        "SCENARIO EVENT LOG JSON": limit("prompt_max_analysis_result_chars", 16000),
    }
    if _mandate_execution_bool(mandate_program, "disable_prompt_limits", False):
        return {key: 0 for key in limits}
    return limits


def _constitution_prompt_path(program) -> Path:
    resolver = getattr(program, "constitution_prompt_path", None)
    if callable(resolver):
        return resolver()
    prompting = getattr(program, "prompting", {}) or {}
    raw = prompting.get("constitution_path") or prompting.get("research_program_path")
    if not raw:
        raise RuntimeError("program config missing prompting.constitution_path (or research_program_path)")
    return program.resolve_path(str(raw))


def _web_search_roles(policy: Dict[str, Any]) -> set[str]:
    if not bool(policy.get("web_search_enabled", False)):
        return set()
    raw = str(
        policy.get(
            "web_search_roles",
            "macro_scout,options_scout,research_skeptic,chief_strategist,quant_engineer",
        )
    )
    return {item.strip() for item in raw.split(",") if item.strip()}


def _role_override(policy: Dict[str, Any], role_name: str) -> Dict[str, Any]:
    overrides = policy.get("role_overrides", {})
    role_override = overrides.get(role_name, {})
    return role_override if isinstance(role_override, dict) else {}


def _role_model(policy: Dict[str, Any], role_name: str) -> str:
    return str(_role_override(policy, role_name).get("model", policy["default_model"]))


def _role_fallback_models(policy: Dict[str, Any], role_name: str) -> List[str]:
    override = _role_override(policy, role_name)
    raw = override.get("fallback_models", policy.get("fallback_models", ""))
    if isinstance(raw, str):
        items = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw if str(item).strip()]
    else:
        items = []
    primary = _role_model(policy, role_name)
    return [item for item in items if item and item != primary]


def _role_reasoning_effort(policy: Dict[str, Any], role_name: str) -> str:
    return str(_role_override(policy, role_name).get("reasoning_effort", policy["default_reasoning_effort"]))


def _role_timeout_sec(policy: Dict[str, Any], role_name: str, mandate_program: MandateProgram | None = None) -> int:
    if _mandate_execution_bool(mandate_program, "disable_timeouts", False):
        return 0
    return int(_role_override(policy, role_name).get("timeout_sec", policy.get("role_timeout_sec", 600)))


def _role_sandbox_mode(policy: Dict[str, Any], role_name: str) -> str:
    return str(_role_override(policy, role_name).get("sandbox_mode", policy["sandbox_mode"]))


def _role_approval_policy(policy: Dict[str, Any], role_name: str) -> str:
    return str(_role_override(policy, role_name).get("approval_policy", policy["approval_policy"]))


def _tail(items: list[Dict[str, Any]], limit: int) -> list[Dict[str, Any]]:
    if limit <= 0 or len(items) <= limit:
        return list(items)
    return list(items[-limit:])


def _packet_base(packet: Dict[str, Any]) -> Dict[str, Any]:
    lineage = packet.get("freshness_and_lineage", {})
    return {
        "generated_at_utc": packet.get("generated_at_utc"),
        "symbol": packet.get("symbol"),
        "venue_scope": packet.get("venue_scope"),
        "freshness_and_lineage": {
            "packet_timestamp_ms": lineage.get("packet_timestamp_ms"),
            "research_packet_hash": lineage.get("research_packet_hash"),
            "prompt_bundle_hash": lineage.get("prompt_bundle_hash"),
            "policy_hash": lineage.get("policy_hash"),
            "program_hash": lineage.get("program_hash"),
            "data_sources_hash": lineage.get("data_sources_hash"),
            "primary_decision_gate": lineage.get("primary_decision_gate"),
        },
    }


def _indicator_summary(packet: Dict[str, Any], limit: int = 16) -> Dict[str, Any]:
    indicator = packet.get("indicator_pack", {})
    levels = indicator.get("levels", [])
    latest_trade = packet.get("market_regime_pack", {}).get("latest_trade") or {}
    current_price = latest_trade.get("price")

    def sort_key(level: Dict[str, Any]) -> tuple[int, float]:
        price = level.get("price")
        if price is None or current_price is None:
            return (1, 0.0)
        return (0, abs(float(price) - float(current_price)))

    nearby_levels = []
    for level in sorted(levels, key=sort_key)[:limit]:
        nearby_levels.append(
            {
                "level_id": level.get("level_id"),
                "indicator_type": level.get("indicator_type"),
                "timeframe": level.get("timeframe"),
                "price": level.get("price"),
                "status": level.get("status"),
                "naked": level.get("naked"),
                "touched_at_ms": level.get("touched_at_ms"),
            }
        )
    state_rows = indicator.get("state", []) or []
    return {
        "level_count": len(levels),
        "nearby_levels": nearby_levels,
        "state": state_rows,
    }


def _market_regime_summary(packet: Dict[str, Any], bar_limit: int = 16) -> Dict[str, Any]:
    regime = packet.get("market_regime_pack", {})
    return {
        "latest_trade": regime.get("latest_trade"),
        "trade_bucket_source": regime.get("trade_bucket_source"),
        "trade_windows": regime.get("trade_windows", []),
        "trade_bars": _tail(regime.get("trade_bars", []), bar_limit),
    }


def _flow_summary(packet: Dict[str, Any], bar_limit: int = 16) -> Dict[str, Any]:
    flow = packet.get("flow_microstructure_pack", {})
    return {
        "latest_orderbook": flow.get("latest_orderbook"),
        "microstructure_windows": flow.get("microstructure_windows", []),
        "spread_bars": _tail(flow.get("spread_bars", []), bar_limit),
    }


def _options_summary(packet: Dict[str, Any], expiry_limit: int = 4) -> Dict[str, Any]:
    options = packet.get("options_surface_pack", {})
    return {
        "issues": options.get("issues", []),
        "underlying_price": options.get("underlying_price"),
        "expiries": list(options.get("expiries", [])[:expiry_limit]),
    }


def _macro_summary(packet: Dict[str, Any], insight_limit: int = 12) -> Dict[str, Any]:
    macro_pack = packet.get("macro_pack", {})
    macro_db = macro_pack.get("macro_db", {})
    insights = []
    for item in list(macro_db.get("insights", []))[:insight_limit]:
        metadata = item.get("metadata", {})
        insights.append(
            {
                "group_name": item.get("group_name"),
                "status": item.get("status"),
                "score": item.get("score"),
                "snapshot_ms": item.get("snapshot_ms"),
                "updated_at": item.get("updated_at"),
                "probabilities": metadata.get("probabilities"),
                "status_candidates": metadata.get("status_candidates"),
                "component_ids": list(metadata.get("component_ids", []))[:5],
            }
        )
    return {
        "macro_db": {
            "snapshot_ms": macro_db.get("snapshot_ms"),
            "regime_status": macro_db.get("regime_status"),
            "regime_score": macro_db.get("regime_score"),
            "regime_confidence": macro_db.get("regime_confidence"),
            "insights": insights,
        },
        "macro_overlay": macro_pack.get("macro_overlay"),
    }


def _compact_terminal_json_grandchild(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return excerpt(json.dumps(value, sort_keys=True, default=str), 160)


def _compact_terminal_json_child(value: Any, *, item_limit: int) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        compact: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= item_limit:
                compact["_truncated_keys"] = max(0, len(value) - item_limit)
                break
            compact[str(key)] = _compact_terminal_json_grandchild(item)
        return compact
    if isinstance(value, list):
        items = []
        for idx, item in enumerate(value):
            if idx >= item_limit:
                items.append({"_truncated_items": max(0, len(value) - item_limit)})
                break
            if isinstance(item, dict):
                compact_item: Dict[str, Any] = {}
                for child_idx, (child_key, child_value) in enumerate(item.items()):
                    if child_idx >= item_limit:
                        compact_item["_truncated_keys"] = max(0, len(item) - item_limit)
                        break
                    compact_item[str(child_key)] = _compact_terminal_json_grandchild(child_value)
                items.append(compact_item)
                continue
            if isinstance(item, list):
                compact_item = []
                for child_idx, child_value in enumerate(item):
                    if child_idx >= item_limit:
                        compact_item.append({"_truncated_items": max(0, len(item) - item_limit)})
                        break
                    compact_item.append(_compact_terminal_json_grandchild(child_value))
                items.append(compact_item)
                continue
            items.append(_compact_terminal_json_grandchild(item))
        return items
    return excerpt(json.dumps(value, sort_keys=True, default=str), 160)


def _compact_terminal_json_value(value: Any, *, item_limit: int = 8) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    child_limit = max(3, item_limit // 2)
    if isinstance(value, dict):
        compact: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= item_limit:
                compact["_truncated_keys"] = max(0, len(value) - item_limit)
                break
            compact[str(key)] = _compact_terminal_json_child(item, item_limit=child_limit)
        return compact
    if isinstance(value, list):
        items = []
        for idx, item in enumerate(value):
            if idx >= item_limit:
                items.append({"_truncated_items": max(0, len(value) - item_limit)})
                break
            items.append(_compact_terminal_json_child(item, item_limit=child_limit))
        return items
    return excerpt(json.dumps(value, sort_keys=True, default=str), 240)


def _compact_json_value(value: Any, *, depth: int = 2, item_limit: int = 8) -> Any:
    if depth <= 0:
        return _compact_terminal_json_value(value, item_limit=item_limit)
    if isinstance(value, dict):
        compact: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= item_limit:
                compact["_truncated_keys"] = max(0, len(value) - item_limit)
                break
            compact[str(key)] = _compact_json_value(item, depth=depth - 1, item_limit=item_limit)
        return compact
    if isinstance(value, list):
        items = []
        for idx, item in enumerate(value):
            if idx >= item_limit:
                items.append({"_truncated_items": max(0, len(value) - item_limit)})
                break
            items.append(_compact_json_value(item, depth=depth - 1, item_limit=item_limit))
        return items
    return value


def _alpha_lab_summary(
    packet: Dict[str, Any],
    *,
    focus_limit: int | None = None,
    attention_limit: int | None = None,
    candidate_limit: int | None = None,
    sleeve_limit: int | None = None,
    promotion_limit: int | None = None,
    compact_current_context: bool = False,
    include_current_context: bool = True,
    include_focus: bool = True,
    include_attention: bool = True,
    include_candidates: bool = True,
    include_sleeves: bool = True,
    include_data_quality: bool = True,
    include_latest_research: bool = True,
    include_deployment_preview: bool = False,
) -> Dict[str, Any]:
    alpha_lab = packet.get("alpha_lab_pack", {}) or {}
    current_focus = alpha_lab.get("focus", []) or []
    attention = alpha_lab.get("attention", []) or []
    candidates = alpha_lab.get("candidates", []) or []
    sleeves = alpha_lab.get("sleeves", []) or []
    latest_research = alpha_lab.get("latest_research") or {}

    def _limited_rows(rows: List[Dict[str, Any]], limit: int | None) -> List[Dict[str, Any]]:
        return list(rows[:limit]) if limit is not None else list(rows)

    summary: Dict[str, Any] = {
        "status": alpha_lab.get("status"),
        "issues": alpha_lab.get("issues", []),
        "as_of_utc": alpha_lab.get("as_of_utc"),
        "lab_run_key": alpha_lab.get("lab_run_key"),
        "evidence_mode": alpha_lab.get("evidence_mode"),
        "actionability": alpha_lab.get("actionability"),
        "validation_state": alpha_lab.get("validation_state"),
        "evaluation_contract": alpha_lab.get("evaluation_contract"),
        "manifest": _compact_json_value(alpha_lab.get("manifest"), depth=2, item_limit=6),
        "summary": _compact_json_value(alpha_lab.get("summary"), depth=2, item_limit=6),
        "current_price": alpha_lab.get("current_price"),
    }
    if include_current_context:
        summary["current_context"] = (
            _compact_json_value(alpha_lab.get("current_context"), depth=2, item_limit=8)
            if compact_current_context
            else alpha_lab.get("current_context")
        )
    if include_focus:
        summary["focus"] = [
            {
                "attention_key": item.get("attention_key"),
                "candidate_id": item.get("candidate_id"),
                "sleeve_id": item.get("sleeve_id"),
                "indicator_type": item.get("indicator_type"),
                "timeframe": item.get("timeframe"),
                "trigger_state": item.get("trigger_state"),
                "significance_band": item.get("significance_band"),
                "proximity_bps": item.get("proximity_bps"),
                "promotion_state": item.get("promotion_state"),
                "predicate_summary": item.get("predicate_summary"),
                "operative_label": item.get("operative_label"),
                "rationale": excerpt(str(item.get("rationale") or ""), 180),
            }
            for item in _limited_rows(current_focus, focus_limit)
        ]
    if include_attention:
        summary["attention"] = [
            {
                "attention_key": item.get("attention_key"),
                "candidate_id": item.get("candidate_id"),
                "sleeve_id": item.get("sleeve_id"),
                "indicator_type": item.get("indicator_type"),
                "timeframe": item.get("timeframe"),
                "trigger_state": item.get("trigger_state"),
                "significance_band": item.get("significance_band"),
                "proximity_bps": item.get("proximity_bps"),
                "promotion_state": item.get("promotion_state"),
                "predicate_summary": item.get("predicate_summary"),
                "operative_label": item.get("operative_label"),
            }
            for item in _limited_rows(attention, attention_limit)
        ]
    if include_candidates:
        summary["candidates"] = [
            {
                "candidate_id": item.get("candidate_id"),
                "family_id": item.get("family_id"),
                "mechanism": item.get("mechanism"),
                "indicator_type": ((item.get("expression") or {}).get("indicator_type")),
                "timeframe": ((item.get("expression") or {}).get("timeframe")),
                "approach_side": ((item.get("expression") or {}).get("approach_side")),
                "predicate_summary": ((item.get("search_context") or {}).get("predicate_summary")),
                "status": ((item.get("search_context") or {}).get("status")),
                "event_count": ((item.get("search_context") or {}).get("event_count")),
                "expectancy_bps": ((item.get("search_context") or {}).get("expectancy_bps")),
                "recent_expectancy_bps": ((item.get("search_context") or {}).get("recent_expectancy_bps")),
                "edge_lift_bps": ((item.get("search_context") or {}).get("edge_lift_bps")),
                "program_signatures": ((item.get("program_contract") or {}).get("signatures")),
                "program_boundary": {
                    "planner": (((item.get("program_contract") or {}).get("planner_output") or {}).get("program_type")),
                    "executor": (((item.get("program_contract") or {}).get("executor_input") or {}).get("program_type")),
                    "verifier": (((item.get("program_contract") or {}).get("verifier_input") or {}).get("program_type")),
                },
            }
            for item in _limited_rows(candidates, candidate_limit)
        ]
    if include_sleeves:
        summary["sleeves"] = [
            {
                "sleeve_id": item.get("sleeve_id"),
                "candidate_id": item.get("candidate_id"),
                "promotion_state": item.get("promotion_state"),
                "mechanism": item.get("mechanism"),
                "predicate_summary": ((item.get("monitoring_contract") or {}).get("predicate_summary")),
                "active_expression": item.get("active_expression"),
                "risk_envelope": item.get("risk_envelope"),
                "deployment_program": item.get("deployment_program"),
                "verification_program": item.get("verification_program"),
            }
            for item in _limited_rows(sleeves, sleeve_limit)
        ]
    if include_data_quality:
        summary["data_quality_snapshot"] = _compact_json_value(alpha_lab.get("data_quality_snapshot"), depth=2, item_limit=6)
    if include_latest_research:
        summary["latest_research"] = (
            {
                "research_key": latest_research.get("research_key"),
                "summary": latest_research.get("summary"),
                "generated_at_utc": latest_research.get("generated_at_utc"),
                "program_boundary": latest_research.get("program_boundary"),
                "promotions": (latest_research.get("promotions") or [])[: (promotion_limit or 4)],
            }
            if latest_research
            else None
        )
    if include_deployment_preview:
        summary["deployment_preview_pack"] = _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=8)
    return summary


def _position_summary(packet: Dict[str, Any]) -> Dict[str, Any]:
    position_pack = packet.get("position_awareness_pack", {})
    position_backend = position_pack.get("position_backend", {})
    return {
        "aggregate": position_pack.get("aggregate", {}),
        "position_backend": {
            "available": position_backend.get("available"),
            "enabled": position_backend.get("enabled"),
            "required": position_backend.get("required"),
            "state_hash": position_backend.get("state_hash"),
            "summary": position_backend.get("summary"),
            "position": position_backend.get("position"),
            "orders": {"count": (position_backend.get("orders") or {}).get("count")},
            "health": {
                "ok": (position_backend.get("health") or {}).get("ok"),
                "halted": (position_backend.get("health") or {}).get("halted"),
                "degraded": (position_backend.get("health") or {}).get("degraded"),
                "readiness": ((position_backend.get("health") or {}).get("readiness")),
            },
        },
    }


def _event_summary(packet: Dict[str, Any], limit: int = 12) -> Dict[str, Any]:
    return {"recent_events": _tail(packet.get("event_context_pack", {}).get("recent_events", []), limit)}


def _indicator_request_summary(packet: Dict[str, Any], limit: int = 6) -> Dict[str, Any]:
    return {"open_requests": _tail(packet.get("indicator_request_pack", {}).get("open_requests", []), limit)}


def _frontier_summary(packet: Dict[str, Any], limit: int = 8) -> Dict[str, Any]:
    pack = packet.get("frontier_research_pack", {}) or {}
    return {
        "recent_reports": _tail(pack.get("recent_reports", []), limit),
        "recent_publications": _tail(pack.get("recent_publications", []), limit),
    }


def _cross_context_signal_pack(packet: Dict[str, Any]) -> Dict[str, Any]:
    market = packet.get("market_regime_pack", {}) or {}
    flow = packet.get("flow_microstructure_pack", {}) or {}
    options = packet.get("options_surface_pack", {}) or {}
    macro = packet.get("macro_pack", {}) or {}
    macro_db = macro.get("macro_db", {}) or {}
    signal_insights: List[Dict[str, Any]] = []
    for item in list(macro_db.get("insights", []) or [])[:3]:
        signal_insights.append(
            {
                "group_name": item.get("group_name"),
                "status": item.get("status"),
                "score": item.get("score"),
            }
        )
    return {
        "market": {
            "latest_trade": market.get("latest_trade"),
            "trade_bucket_source": market.get("trade_bucket_source"),
            "trade_windows": list(market.get("trade_windows", []) or [])[:4],
        },
        "flow": {
            "latest_orderbook": flow.get("latest_orderbook"),
            "microstructure_windows": list(flow.get("microstructure_windows", []) or [])[:4],
        },
        "options": {
            "issues": list(options.get("issues", []) or [])[:4],
            "underlying_price": options.get("underlying_price"),
            "expiries": _compact_json_value(list(options.get("expiries", []) or [])[:2], depth=2, item_limit=4),
        },
        "macro": {
            "regime_status": macro_db.get("regime_status"),
            "regime_score": macro_db.get("regime_score"),
            "regime_confidence": macro_db.get("regime_confidence"),
            "insights": signal_insights,
        },
    }


def _source_policy(policy: Dict[str, Any]) -> Dict[str, Any]:
    primary_domains = [item.strip() for item in str(policy.get("research_primary_domains", "")).split(",") if item.strip()]
    news_domains = [item.strip() for item in str(policy.get("research_news_domains", "")).split(",") if item.strip()]
    return {
        "internal_data_primary": True,
        "primary_domains": primary_domains,
        "news_domains": news_domains,
        "research_min_refs": int(policy.get("research_min_refs", 1)),
        "research_min_unique_domains": int(policy.get("research_min_unique_domains", 1)),
    }


def _analysis_data_access(data_sources) -> Dict[str, Any]:
    alpha_lab_cfg = getattr(data_sources, "alpha_lab", {}) or {}
    return {
        "market_core": {
            "dsn_env": data_sources.market_core.get("dsn_env"),
            "mode": data_sources.market_core.get("mode"),
            "symbol": data_sources.market_core.get("symbol"),
        },
        "market_indicator": {
            "dsn_env": data_sources.market_indicator.get("dsn_env"),
            "mode": data_sources.market_indicator.get("mode"),
            "symbol": data_sources.market_indicator.get("symbol"),
        },
        "macro": {
            "dsn_env": data_sources.macro.get("dsn_env"),
            "mode": data_sources.macro.get("mode"),
            "repo_root": data_sources.macro.get("repo_root"),
            "overlay_json_path": data_sources.macro.get("overlay_json_path"),
        },
        "options": {
            "dsn_env": data_sources.options.get("dsn_env"),
            "mode": data_sources.options.get("mode"),
            "repo_root": data_sources.options.get("repo_root"),
            "health_json_path": data_sources.options.get("health_json_path"),
            "max_snapshot_age_ms": data_sources.options.get("max_snapshot_age_ms"),
            "max_expiries": data_sources.options.get("max_expiries"),
        },
        "alpha_lab": {
            "enabled": alpha_lab_cfg.get("enabled", False),
            "latest_json_path": alpha_lab_cfg.get("latest_json_path"),
            "health_json_path": alpha_lab_cfg.get("health_json_path"),
            "max_snapshot_age_ms": alpha_lab_cfg.get("max_snapshot_age_ms"),
        },
        "position_backend": {
            "enabled": data_sources.position_backend.get("enabled", False),
            "base_url": data_sources.position_backend.get("base_url"),
            "token_env": data_sources.position_backend.get("token_env") or None,
        },
    }


def _analysis_result_summary(reports: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    summary: List[Dict[str, Any]] = []
    for report in reports:
        summary.append(
            {
                "request_key": report["request_key"],
                "request_title": report["request_title"],
                "hypothesis_key": report.get("hypothesis_key"),
                "status": report["status"],
                "summary": report["summary"],
                "key_findings": report.get("key_findings", []),
                "follow_up_questions": report.get("follow_up_questions", []),
                "created_artifacts": report.get("created_artifacts", []),
                "cited_sources": report.get("cited_sources", []),
            }
        )
    return summary


def _artifact_reference(path: Path) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"path": str(path)}
    if path.exists():
        payload["sha256"] = hash_file(path)
        payload["size_bytes"] = path.stat().st_size
    else:
        payload["missing"] = True
    return payload


def _prompt_artifact_access(
    *,
    run_dir: Path,
    packet_path: Path | None = None,
    forum_context_path: Path | None = None,
    memory_digest_path: Path | None = None,
    case_dir: Path | None = None,
    workspace_dir: Path | None = None,
    extra_artifacts: Dict[str, Path] | None = None,
) -> Dict[str, Any]:
    access: Dict[str, Any] = {
        "note": (
            "Start from the compact in-prompt views. Inspect these full artifacts only when "
            "the compact context is insufficient for a decision."
        ),
        "run_dir": str(run_dir),
    }
    if case_dir is not None:
        access["case_dir"] = str(case_dir)
    if workspace_dir is not None:
        access["workspace_dir"] = str(workspace_dir)
    if packet_path is not None:
        access["research_packet_json"] = _artifact_reference(packet_path)
    if forum_context_path is not None:
        access["forum_context_md"] = _artifact_reference(forum_context_path)
    if memory_digest_path is not None:
        access["memory_digest_md"] = _artifact_reference(memory_digest_path)
    for label, path in (extra_artifacts or {}).items():
        access[str(label)] = _artifact_reference(path)
    return access


def _forum_context_markdown(snapshot) -> str:
    return render_forum_snapshot(
        snapshot.recent_posts,
        snapshot.active_hypotheses,
        recent_events=snapshot.recent_events,
        indicator_requests=snapshot.indicator_requests,
        recent_process_reports=snapshot.recent_process_reports,
        open_forecast_contracts=snapshot.open_forecast_contracts,
        recent_analysis_reports=snapshot.recent_analysis_reports,
        recent_frontier_reports=snapshot.recent_frontier_reports,
        recent_frontier_publications=snapshot.recent_frontier_publications,
        truth_scorecard=compact_truth_scorecard(snapshot.truth_scorecard),
    )


def _combine_process_findings(skeptic_output: Dict[str, Any], chief_output: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for source_role, payload in (("research_skeptic", skeptic_output), ("chief_strategist", chief_output)):
        for item in payload.get("process_findings", []):
            findings.append({**item, "source_role": source_role})
    return findings


def _vote_metrics(round2: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    counts = {"promote": 0, "monitor": 0, "reject": 0, "abstain": 0}
    by_hypothesis: Dict[str, Dict[str, int]] = {}
    for report in round2.values():
        for vote in report.get("votes", []):
            stance = str(vote.get("vote", "abstain"))
            counts[stance] = counts.get(stance, 0) + 1
            hypothesis_key = vote.get("hypothesis_key")
            if not hypothesis_key:
                continue
            slot = by_hypothesis.setdefault(hypothesis_key, {"promote": 0, "monitor": 0, "reject": 0, "abstain": 0})
            slot[stance] = slot.get(stance, 0) + 1
    return {"counts": counts, "by_hypothesis": by_hypothesis}


def _build_process_report(
    *,
    run_id: str,
    chief_output: Dict[str, Any],
    skeptic_output: Dict[str, Any],
    scout_round1: Dict[str, Dict[str, Any]],
    scout_round1_meta: Dict[str, Dict[str, Any]],
    scout_round2: Dict[str, Dict[str, Any]],
    scout_round2_meta: Dict[str, Dict[str, Any]],
    skeptic_meta: Dict[str, Any],
    chief_meta: Dict[str, Any],
    memory_meta: Dict[str, Any],
    analysis_reports: List[Dict[str, Any]],
    analysis_manifest: Dict[str, Any] | None,
    engineering_manifest: Dict[str, Any] | None,
    indicator_request_keys: List[str],
    cycle_duration_sec: float,
) -> Dict[str, Any]:
    process_findings = _combine_process_findings(skeptic_output, chief_output)
    vote_metrics = _vote_metrics(scout_round2)
    round1_candidate_count = sum(len(report.get("candidate_hypotheses", [])) for report in scout_round1.values())
    round1_observation_count = sum(len(report.get("observations", [])) for report in scout_round1.values())
    round2_reply_count = sum(len(report.get("replies", [])) for report in scout_round2.values())
    durations = {
        **{f"round1::{role}": meta.get("duration_sec", 0.0) for role, meta in scout_round1_meta.items()},
        **{f"round2::{role}": meta.get("duration_sec", 0.0) for role, meta in scout_round2_meta.items()},
        "research_skeptic": skeptic_meta.get("duration_sec", 0.0),
        "chief_strategist": chief_meta.get("duration_sec", 0.0),
        "memory_curator": memory_meta.get("duration_sec", 0.0),
    }
    prompt_chars = {
        **{f"round1::{role}": meta.get("prompt_chars", 0) for role, meta in scout_round1_meta.items()},
        **{f"round2::{role}": meta.get("prompt_chars", 0) for role, meta in scout_round2_meta.items()},
        "research_skeptic": skeptic_meta.get("prompt_chars", 0),
        "chief_strategist": chief_meta.get("prompt_chars", 0),
        "memory_curator": memory_meta.get("prompt_chars", 0),
    }
    if analysis_manifest:
        for idx, item in enumerate(analysis_manifest.get("requests", []), start=1):
            meta = item.get("meta", {})
            durations[f"analysis_worker::{idx}"] = meta.get("duration_sec", 0.0)
            prompt_chars[f"analysis_worker::{idx}"] = meta.get("prompt_chars", 0)
    if engineering_manifest:
        meta = engineering_manifest.get("engineer_meta", {})
        durations["quant_engineer"] = meta.get("duration_sec", 0.0)
        prompt_chars["quant_engineer"] = meta.get("prompt_chars", 0)
    process_summary = chief_output["executive_summary"]
    if process_findings:
        process_summary = (
            f"{chief_output['cycle_decision']} with {len(process_findings)} process findings, "
            f"{sum(1 for item in skeptic_output.get('flaw_assessments', []) if item.get('should_block'))} blocking flaws, "
            f"and {len(chief_output.get('forecast_contracts', []))} open forecast contracts."
        )
    metrics = {
        "cycle_duration_sec": round(cycle_duration_sec, 3),
        "round1_observation_count": round1_observation_count,
        "round1_candidate_count": round1_candidate_count,
        "round2_reply_count": round2_reply_count,
        "vote_counts": vote_metrics["counts"],
        "votes_by_hypothesis": vote_metrics["by_hypothesis"],
        "counterpoint_count": len(skeptic_output.get("counterpoints", [])),
        "flaw_assessment_count": len(skeptic_output.get("flaw_assessments", [])),
        "blocking_flaw_count": sum(1 for item in skeptic_output.get("flaw_assessments", []) if item.get("should_block")),
        "adjudication_count": len(chief_output.get("adjudications", [])),
        "forecast_contract_count": len(chief_output.get("forecast_contracts", [])),
        "role_assessment_count": len(chief_output.get("role_assessments", [])),
        "process_finding_count": len(process_findings),
        "publication_candidate_count": sum(1 for item in process_findings if item.get("publication_candidate")),
        "indicator_request_count": len(indicator_request_keys),
        "analysis_request_count": len(analysis_manifest.get("requests", [])) if analysis_manifest else 0,
        "analysis_completed_count": len(analysis_reports),
        "analysis_artifact_count": sum(len(item.get("created_artifacts", [])) for item in analysis_reports),
        "quant_engineering_planned": engineering_manifest is not None,
        "role_duration_sec": durations,
        "role_prompt_chars": prompt_chars,
        "max_role_prompt_chars": max(prompt_chars.values(), default=0),
        "max_role_duration_sec": max(durations.values(), default=0.0),
    }
    return {
        "run_id": run_id,
        "generated_at_utc": utc_timestamp(),
        "cycle_decision": chief_output["cycle_decision"],
        "summary": process_summary,
        "provisional_truth_summary": chief_output.get("provisional_truth_summary"),
        "skeptic_summary": skeptic_output.get("summary"),
        "adjudications": chief_output.get("adjudications", []),
        "forecast_contracts": chief_output.get("forecast_contracts", []),
        "flaw_assessments": skeptic_output.get("flaw_assessments", []),
        "role_assessments": chief_output.get("role_assessments", []),
        "process_findings": process_findings,
        "indicator_request_keys": indicator_request_keys,
        "analysis_reports": _analysis_result_summary(analysis_reports),
        "analysis_manifest": analysis_manifest,
        "engineering_manifest": engineering_manifest,
        "metrics": metrics,
    }


def _write_process_report(
    *,
    storage: Storage,
    run_id: str,
    run_dir: Path,
    process_report: Dict[str, Any],
    mandate_key: str | None = None,
    truth_anchor: Dict[str, Any] | None = None,
) -> Dict[str, str]:
    report_json_path = run_dir / "process_report.json"
    report_md_path = run_dir / "process_report.md"
    write_json(report_json_path, process_report)
    write_text(report_md_path, render_process_report(process_report))
    storage.record_process_report(
        run_id=run_id,
        mandate_key=mandate_key,
        summary=process_report["summary"],
        findings=process_report.get("process_findings", []),
        metrics=process_report.get("metrics", {}),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        truth_anchor=truth_anchor,
    )
    storage.record_artifact(run_id=run_id, artifact_type="process_report_json", path=report_json_path, sha256=hash_file(report_json_path))
    storage.record_artifact(run_id=run_id, artifact_type="process_report_md", path=report_md_path, sha256=hash_file(report_md_path))
    if process_report.get("process_findings"):
        storage.record_event(
            run_id=run_id,
            event_type="process_report_written",
            severity="normal",
            title="Process research report written",
            body_markdown=process_report["summary"],
            payload={
                "publication_candidate_count": process_report["metrics"].get("publication_candidate_count", 0),
                "process_finding_count": process_report["metrics"].get("process_finding_count", 0),
            },
        )
    return {"process_report_json_path": str(report_json_path), "process_report_md_path": str(report_md_path)}


def _chief_input_summary(round1: Dict[str, Dict[str, Any]], round2: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    def summarize_round1(report: Dict[str, Any]) -> Dict[str, Any]:
        return {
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
                    "why_now": item.get("why_now"),
                    "confidence": item.get("confidence"),
                    "novelty": item.get("novelty"),
                    "urgency": item.get("urgency"),
                    "should_escalate_now": item.get("should_escalate_now"),
                    "venue_scope": item.get("venue_scope", []),
                    "expression_preferences": item.get("expression_preferences", []),
                }
                for item in report.get("candidate_hypotheses", [])[:4]
            ],
            "indicator_requests": [
                {
                    "title": item.get("title"),
                    "objective": item.get("objective"),
                    "label_namespace": item.get("label_namespace"),
                    "priority": item.get("priority"),
                }
                for item in report.get("indicator_requests", [])[:3]
            ],
        }

    def summarize_round2(report: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "replies": [
                {
                    "hypothesis_key": item.get("hypothesis_key"),
                    "stance": item.get("stance"),
                    "title": item.get("title"),
                    "confidence": item.get("confidence"),
                }
                for item in report.get("replies", [])[:6]
            ],
            "votes": [
                {
                    "hypothesis_key": item.get("hypothesis_key"),
                    "vote": item.get("vote"),
                    "confidence": item.get("confidence"),
                    "rationale": item.get("rationale"),
                }
                for item in report.get("votes", [])[:8]
            ],
        }

    return {
        "scout_round1": {role: summarize_round1(report) for role, report in round1.items()},
        "scout_round2": {role: summarize_round2(report) for role, report in round2.items()},
    }


def _role_packet_view(packet: Dict[str, Any], role_name: str) -> Dict[str, Any]:
    domain_pack = dict(packet.get("domain_pack") or {})
    base = _packet_base(packet)
    position_summary = _position_summary(packet)
    cross_context_signal_pack = _cross_context_signal_pack(packet)
    committee_view = {
        **base,
        "market_regime_pack": _market_regime_summary(packet),
        "flow_microstructure_pack": _flow_summary(packet),
        "indicator_pack": _indicator_summary(packet),
        "options_surface_pack": _options_summary(packet),
        "macro_pack": _macro_summary(packet),
        "alpha_lab_pack": _alpha_lab_summary(packet),
        "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=8),
        "position_awareness_pack": position_summary,
        "event_context_pack": _event_summary(packet),
        "indicator_request_pack": _indicator_request_summary(packet),
        "frontier_research_pack": _frontier_summary(packet),
        "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
        "context_summary_pack": packet.get("context_summary_pack", {}),
    }
    if role_name == "chief_strategist":
        return {
            **base,
            "market_regime_pack": _compact_json_value(_market_regime_summary(packet, bar_limit=6), depth=2, item_limit=6),
            "cross_context_signal_pack": _compact_json_value(cross_context_signal_pack, depth=2, item_limit=6),
            "indicator_pack": _compact_json_value(_indicator_summary(packet, limit=6), depth=2, item_limit=6),
            "alpha_lab_pack": _alpha_lab_summary(
                packet,
                focus_limit=3,
                attention_limit=4,
                candidate_limit=0,
                sleeve_limit=6,
                promotion_limit=2,
                compact_current_context=True,
                include_candidates=False,
            ),
            "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=6),
            "position_awareness_pack": _compact_json_value(position_summary, depth=2, item_limit=6),
            "event_context_pack": _event_summary(packet, limit=6),
            "indicator_request_pack": _indicator_request_summary(packet, limit=4),
            "frontier_research_pack": _frontier_summary(packet, limit=4),
            "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
            "context_summary_pack": _compact_json_value(packet.get("context_summary_pack", {}), depth=2, item_limit=6),
        }
    expert_focus = {
        "regime_scout": {
            "primary_focus": "slower_structure_and_regime",
            "cross_context_expectations": [
                "Integrate structural readings with flow, options, macro, and portfolio state.",
                "Leave behind monitoring plans or research programs when action is premature.",
            ],
        },
        "flow_scout": {
            "primary_focus": "microstructure_and_tactical_quality",
            "cross_context_expectations": [
                "Translate local flow into desk-level consequences rather than isolated tape commentary.",
                "Challenge structurally appealing theses that look tactically poor.",
            ],
        },
        "options_scout": {
            "primary_focus": "surface_convexity_and_expression_quality",
            "cross_context_expectations": [
                "Use options context to refine or challenge perp-first thinking.",
                "Highlight when options should change how other desks frame the thesis.",
            ],
        },
        "macro_scout": {
            "primary_focus": "macro_liquidity_and_event_path",
            "cross_context_expectations": [
                replace_domain_text("Link macro state to PRIMARY outcomes and to the other desks' hypotheses.", domain_pack),
                "Avoid generic macro narration detached from trade or monitoring consequences.",
            ],
        },
        "portfolio_scout": {
            "primary_focus": "live_exposure_and_expression_selection",
            "cross_context_expectations": [
                "Translate current exposure into decisions about adding, reducing, hedging, rolling, or waiting.",
                "Keep all research grounded in actual live desk state.",
            ],
        },
        "external_research_desk": {
            "primary_focus": "external_literature_and_market_intelligence",
            "cross_context_expectations": [
                "Use the web to challenge or sharpen internal readings rather than confirm them.",
                "Prefer primary, official, and academic sources over generic commentary.",
            ],
        },
        "research_editor": {
            "primary_focus": "synthesis_and_dialogue_control",
            "cross_context_expectations": [
                "Identify the strongest integrated explanatory frame and what still needs targeted follow-up.",
                "Stop repetition and preserve only the follow-up that is still earning its keep.",
            ],
        },
    }
    if role_name in expert_focus:
        alpha_limits = {
            "focus_limit": 2,
            "attention_limit": 3,
            "candidate_limit": 0,
            "sleeve_limit": 4,
            "promotion_limit": 2,
            "compact_current_context": True,
            "include_candidates": False,
        }
        expert_view: Dict[str, Any] = {
            **base,
            "alpha_lab_pack": _alpha_lab_summary(packet, **alpha_limits),
            "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=6),
            "position_awareness_pack": _compact_json_value(position_summary, depth=2, item_limit=6),
            "event_context_pack": _event_summary(packet, limit=6),
            "cross_context_signal_pack": _compact_json_value(cross_context_signal_pack, depth=2, item_limit=6),
            "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
            "role_focus": {
                "role": role_name,
                **expert_focus[role_name],
            },
        }
        if role_name == "regime_scout":
            return {
                **expert_view,
                "market_regime_pack": _market_regime_summary(packet, bar_limit=10),
                "indicator_pack": _compact_json_value(_indicator_summary(packet, limit=8), depth=2, item_limit=6),
            }
        if role_name == "flow_scout":
            return {
                **expert_view,
                "flow_microstructure_pack": _flow_summary(packet, bar_limit=10),
                "indicator_pack": _compact_json_value(_indicator_summary(packet, limit=6), depth=2, item_limit=6),
            }
        if role_name == "options_scout":
            return {
                **expert_view,
                "options_surface_pack": _compact_json_value(_options_summary(packet, expiry_limit=4), depth=2, item_limit=6),
                "market_regime_pack": _compact_json_value(_market_regime_summary(packet, bar_limit=4), depth=2, item_limit=5),
            }
        if role_name == "macro_scout":
            return {
                **expert_view,
                "macro_pack": _compact_json_value(_macro_summary(packet, insight_limit=8), depth=2, item_limit=6),
                "market_regime_pack": _compact_json_value(_market_regime_summary(packet, bar_limit=4), depth=2, item_limit=5),
            }
        if role_name == "portfolio_scout":
            return {
                **expert_view,
                "alpha_lab_pack": _alpha_lab_summary(
                    packet,
                    focus_limit=4,
                    attention_limit=6,
                    candidate_limit=0,
                    sleeve_limit=8,
                    promotion_limit=3,
                    compact_current_context=True,
                    include_candidates=False,
                ),
                "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=8),
                "market_regime_pack": _compact_json_value(_market_regime_summary(packet, bar_limit=6), depth=2, item_limit=6),
                "options_surface_pack": _compact_json_value(_options_summary(packet, expiry_limit=3), depth=2, item_limit=6),
            }
        if role_name == "external_research_desk":
            return {
                **expert_view,
                "market_regime_pack": _compact_json_value(_market_regime_summary(packet, bar_limit=5), depth=2, item_limit=5),
                "frontier_research_pack": _frontier_summary(packet, limit=4),
            }
        if role_name == "research_editor":
            return {
                **base,
                "cross_context_signal_pack": _compact_json_value(cross_context_signal_pack, depth=2, item_limit=6),
                "alpha_lab_pack": _alpha_lab_summary(
                    packet,
                    focus_limit=2,
                    attention_limit=3,
                    candidate_limit=0,
                    sleeve_limit=4,
                    promotion_limit=2,
                    compact_current_context=True,
                    include_candidates=False,
                    include_current_context=False,
                ),
                "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=6),
                "position_awareness_pack": _compact_json_value(position_summary, depth=2, item_limit=6),
                "event_context_pack": _event_summary(packet, limit=4),
                "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
                "context_summary_pack": _compact_json_value(packet.get("context_summary_pack", {}), depth=2, item_limit=6),
                "role_focus": {
                    "role": role_name,
                    **expert_focus[role_name],
                },
            }
        return {
            **expert_view,
        }
    if role_name == "memory_curator":
        return {
            **base,
            "market_regime_pack": {"latest_trade": packet.get("market_regime_pack", {}).get("latest_trade")},
            "cross_context_signal_pack": _compact_json_value(cross_context_signal_pack, depth=2, item_limit=6),
            "alpha_lab_pack": _alpha_lab_summary(
                packet,
                focus_limit=2,
                attention_limit=3,
                candidate_limit=0,
                sleeve_limit=5,
                promotion_limit=2,
                compact_current_context=True,
                include_candidates=False,
                include_current_context=False,
            ),
            "deployment_preview_pack": _compact_json_value(packet.get("deployment_preview_pack"), depth=2, item_limit=6),
            "position_awareness_pack": _compact_json_value(position_summary, depth=2, item_limit=6),
            "event_context_pack": _event_summary(packet, limit=6),
            "indicator_request_pack": _indicator_request_summary(packet, limit=4),
            "frontier_research_pack": _frontier_summary(packet),
            "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
            "context_summary_pack": _compact_json_value(packet.get("context_summary_pack", {}), depth=2, item_limit=6),
        }
    if role_name == "frontier_explorer":
        return {
            **committee_view,
            "frontier_research_pack": _frontier_summary(packet, limit=10),
            "truth_scorecard_pack": _compact_json_value(packet.get("truth_scorecard_pack"), depth=2, item_limit=6),
            "context_summary_pack": packet.get("context_summary_pack", {}),
        }
    return committee_view


def _enabled_scout_roles(program, role_prompt_paths: Dict[str, Path]) -> List[Tuple[str, Path]]:
    mapping = [
        ("regime_scout", "enable_regime_scout"),
        ("flow_scout", "enable_flow_scout"),
        ("options_scout", "enable_options_scout"),
        ("macro_scout", "enable_macro_scout"),
        ("portfolio_scout", "enable_portfolio_scout"),
        ("external_research_desk", "enable_external_research_desk"),
    ]
    enabled = []
    for role_name, flag in mapping:
        if bool(program.agent_roster.get(flag, True)):
            enabled.append((role_name, role_prompt_paths[role_name]))
    return enabled


def _record_trigger_events(storage: Storage, run_id: str, trigger_report: Dict[str, Any]) -> None:
    if trigger_report.get("classification") == "sleep":
        storage.record_event(
            run_id=run_id,
            event_type="sleep_window",
            severity="normal",
            title="No wake triggers",
            body_markdown="Supervisor found no high-priority market, position, macro, indicator, or docket events.",
            payload=trigger_report,
        )
        return
    domain_pack = dict(trigger_report.get("domain_pack") or {})
    reason_map = {
        "price_move": ("market move", "Price moved enough to wake the desk."),
        "options_iv_move": ("options IV move", "Front expiry ATM IV changed enough to wake the desk."),
        "options_surface_change": ("options surface changed", "Near-term options skew or surface state changed materially."),
        "macro_update": ("macro snapshot changed", "Macro snapshot changed and may alter PRIMARY trade quality."),
        "position_update": ("position state changed", "Observed Position Backend state changed."),
        "indicator_update": ("indicator state changed", "Indicator state or key level map changed."),
        "flow_regime_change": ("flow regime changed", "Spread/depth regime shifted enough to justify fresh review."),
        "hypothesis_review_due": ("hypothesis review due", "One or more active hypotheses reached their review time."),
        "docket_due": ("docket item due", "One or more docket items reached due time."),
        "active_hypotheses": ("active hypotheses persist", "Open research hypotheses remain live and justify continued monitoring."),
    }
    for event_type in trigger_report.get("event_types", []):
        title, body = reason_map.get(event_type, (event_type, event_type))
        storage.record_event(
            run_id=run_id,
            event_type=event_type,
            severity=trigger_report.get("severity", "normal"),
            title=replace_domain_text(title, domain_pack),
            body_markdown=replace_domain_text(body, domain_pack),
            payload=trigger_report,
        )


def _apply_scout_round(storage: Storage, run_id: str, round_name: str, reports: Dict[str, Dict[str, Any]]) -> None:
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
            )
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
            )


def _apply_follow_up_round(storage: Storage, run_id: str, round_name: str, reports: Dict[str, Dict[str, Any]]) -> None:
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
            )


def _store_indicator_requests(storage: Storage, run_id: str, chief_output: Dict[str, Any], program) -> List[str]:
    keys = []
    for request in chief_output.get("indicator_requests", []):
        try:
            normalized = normalize_indicator_request_payload(
                request=request,
                requester_role="chief_strategist",
                program=program,
            )
        except Exception as exc:
            storage.record_event(
                run_id=run_id,
                event_type="indicator_request_rejected",
                severity="elevated",
                title=f"Rejected indicator request: {request.get('title') or 'untitled'}",
                body_markdown=str(exc),
                payload={"request": request, "error": f"{type(exc).__name__}: {exc}"},
                case_key=None,
            )
            continue
        key = storage.create_indicator_request(
            run_id=run_id,
            requester_role="chief_strategist",
            title=normalized["title"],
            objective=normalized["objective"],
            hypothesis_key=normalized.get("hypothesis_key"),
            owner_role=normalized.get("owner_role"),
            ownership_mode=normalized.get("ownership_mode"),
            label_namespace=normalized["label_namespace"],
            target_repo=normalized["target_repo"],
            scope_markdown=normalized["scope_markdown"],
            data_sources=normalized.get("data_sources", []),
            proposed_formula=normalized.get("proposed_formula"),
            backfill_window=normalized.get("backfill_window"),
            validation_notes=normalized.get("validation_notes"),
            validation_contract=normalized.get("validation_contract", []),
            request_contract=normalized.get("request_contract", {}),
            priority=int(normalized.get("priority", 3)),
        )
        keys.append(key)
    return keys


def _record_generated_artifacts(storage: Storage, run_id: str, artifact_manifest: Dict[str, Any], case_key: str | None = None) -> None:
    dashboard_path = Path(artifact_manifest["dashboard_path"])
    storage.record_artifact(run_id=run_id, artifact_type="dashboard_html", path=dashboard_path, sha256=hash_file(dashboard_path), case_key=case_key)
    data_path = Path(artifact_manifest["dashboard_data_path"])
    storage.record_artifact(run_id=run_id, artifact_type="dashboard_data", path=data_path, sha256=hash_file(data_path), case_key=case_key)
    for idx, chart_path in enumerate(artifact_manifest.get("chart_paths", []), start=1):
        path = Path(chart_path)
        storage.record_artifact(run_id=run_id, artifact_type=f"chart_{idx}", path=path, sha256=hash_file(path), case_key=case_key)
    for proposal in artifact_manifest.get("proposal_artifacts", []):
        dossier_path = Path(proposal["dossier_path"])
        notebook_path = Path(proposal["notebook_path"])
        proposal_json_path = Path(proposal["proposal_json_path"])
        storage.record_artifact(
            run_id=run_id,
            artifact_type="proposal_dossier",
            path=dossier_path,
            sha256=hash_file(dossier_path),
            hypothesis_key=proposal.get("hypothesis_key"),
            proposal_rank=proposal.get("rank"),
            case_key=case_key,
        )
        storage.record_artifact(
            run_id=run_id,
            artifact_type="proposal_notebook",
            path=notebook_path,
            sha256=hash_file(notebook_path),
            hypothesis_key=proposal.get("hypothesis_key"),
            proposal_rank=proposal.get("rank"),
            case_key=case_key,
        )
        storage.record_artifact(
            run_id=run_id,
            artifact_type="proposal_json",
            path=proposal_json_path,
            sha256=hash_file(proposal_json_path),
            hypothesis_key=proposal.get("hypothesis_key"),
            proposal_rank=proposal.get("rank"),
            case_key=case_key,
        )


def _engineering_context(request: Dict[str, Any], packet: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "request_key": request.get("request_key"),
        "title": request.get("title"),
        "objective": request.get("objective"),
        "owner_role": request.get("owner_role"),
        "ownership_mode": request.get("ownership_mode"),
        "label_namespace": request.get("label_namespace"),
        "target_repo": request.get("target_repo"),
        "scope_markdown": request.get("scope_markdown"),
        "data_sources": request.get("data_sources") or json.loads(request.get("data_sources_json") or "[]"),
        "proposed_formula": request.get("proposed_formula"),
        "backfill_window": request.get("backfill_window"),
        "validation_notes": request.get("validation_notes"),
        "validation_contract": request.get("validation_contract") or json.loads(request.get("validation_contract_json") or "[]"),
        "priority": request.get("priority"),
        "approved_by": request.get("approved_by"),
        "approval_scope": request.get("approval_scope") or json.loads(request.get("approval_scope_json") or "{}"),
        "request_contract": request.get("request_contract") or json.loads(request.get("request_contract_json") or "{}"),
        "research_context": {
            "indicator_pack": _indicator_summary(packet, limit=16),
            "market_regime_pack": _market_regime_summary(packet, bar_limit=16),
            "macro_pack": _macro_summary(packet, insight_limit=10),
            "position_awareness_pack": _position_summary(packet),
            "event_context_pack": _event_summary(packet, limit=10),
        },
    }


def _failure_backoff_seconds(program, failure_count: int) -> int:
    base = int(program.supervisor.get("failure_backoff_sec", 180))
    step = max(1, int(program.supervisor.get("failure_backoff_multiplier", 2)))
    maximum = int(program.supervisor.get("failure_backoff_max_sec", 1800))
    backoff = base * (step ** max(0, failure_count - 1))
    return max(1, min(maximum, backoff))


class CycleInvalidated(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        reason: str,
        expected_state: dict[str, Any] | None = None,
        current_state: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.expected_state = expected_state
        self.current_state = current_state


def _write_failure_report(
    *,
    storage: Storage,
    run_id: str,
    run_dir: Path,
    stage: str,
    error: Exception,
    lease_root: Path | None = None,
) -> Dict[str, Any]:
    invalidated = isinstance(error, CycleInvalidated)
    report = {
        "run_id": run_id,
        "generated_at_utc": utc_timestamp(),
        "status": "invalidated" if invalidated else "failed",
        "stage": stage,
        "error_type": type(error).__name__,
        "error_message": str(error),
        "traceback": traceback.format_exc(),
    }
    if invalidated:
        report["reason"] = error.reason
        report["expected_state"] = error.expected_state
        report["current_state"] = error.current_state
    report_path = run_dir / "error_report.json"
    write_json(report_path, report)
    summary = f"{stage}: {type(error).__name__}: {error}"
    cancelled_job_keys = storage.cancel_run_research_jobs(run_id, f"cancelled because source run failed: {summary}")
    cancelled_job_leases: List[Dict[str, Any]] = []
    if lease_root is not None:
        for job_key in cancelled_job_keys:
            cancelled_job_leases.extend(
                cancel_process_leases(lease_root, owner_kind="research_job", owner_key=job_key)
            )
    if cancelled_job_keys:
        report["cancelled_research_jobs"] = cancelled_job_keys
    if cancelled_job_leases:
        report["cancelled_research_job_leases"] = cancelled_job_leases
    storage.record_run_failure(run_id, summary)
    storage.record_event(
        run_id=run_id,
        event_type="cycle_invalidated" if invalidated else "cycle_failed",
        severity="warning" if invalidated else "critical",
        title=f"Cycle invalidated during {stage}" if invalidated else f"Cycle failed during {stage}",
        body_markdown=summary,
        payload=report,
    )
    storage.record_artifact(run_id=run_id, artifact_type="error_report", path=report_path, sha256=hash_file(report_path))
    for pattern, artifact_type in [
        ('*_prompt.txt', 'failed_role_prompt_txt'),
        ('*.jsonl', 'failed_role_trace_jsonl'),
        ('*.stderr.txt', 'failed_role_stderr_txt'),
        ('*.trace_events.json', 'failed_role_trace_events_json'),
        ('*__*.json', 'failed_role_output_json'),
    ]:
        for artifact_path in sorted(run_dir.glob(pattern)):
            if artifact_path == report_path or not artifact_path.is_file():
                continue
            storage.record_artifact(
                run_id=run_id,
                artifact_type=artifact_type,
                path=artifact_path,
                sha256=hash_file(artifact_path),
            )
    return report


def _render_engineering_plan(engineer_output: Dict[str, Any]) -> str:
    lines = [
        f"# Quant Engineer Plan {engineer_output['request_key']}",
        "",
        f"- Decision: {engineer_output['decision']}",
        f"- Summary: {engineer_output['summary']}",
        f"- Approval scope: {engineer_output.get('approval_scope_summary', 'not provided')}",
        "",
        "## Indicator Spec",
        f"- Owner role: {engineer_output['indicator_spec']['owner_role']}",
        f"- Ownership mode: {engineer_output['indicator_spec']['ownership_mode']}",
        f"- Namespace: {engineer_output['indicator_spec']['label_namespace']}",
        f"- Feature label: {engineer_output['indicator_spec']['feature_label']}",
        f"- Target repo: {engineer_output['indicator_spec']['target_repo']}",
        f"- Cadence: {engineer_output['indicator_spec']['cadence']}",
        f"- Data sources: {', '.join(engineer_output['indicator_spec'].get('data_sources', []))}",
        f"- Backfill window: {engineer_output['indicator_spec']['backfill_window']}",
        "",
        "## Formula",
        engineer_output['indicator_spec']['formula_markdown'],
        "",
        "## Validation Contract",
    ]
    for item in engineer_output.get("validation_contract", []):
        lines.append(f"- {item}")
    lines.extend([
        "",
        "## Files To Touch",
    ])
    for item in engineer_output.get("files_to_touch", []):
        lines.append(f"- {item['path']}: {item['why']}")
    lines.extend(["", "## Implementation Plan"])
    for step in engineer_output.get("implementation_plan", []):
        lines.append(f"- {step}")
    lines.extend(["", "## Backfill Plan"])
    for step in engineer_output.get("backfill_plan", []):
        lines.append(f"- {step}")
    lines.extend(["", "## Validation Plan"])
    for step in engineer_output.get("validation_plan", []):
        lines.append(f"- {step}")
    lines.extend(["", "## Risk Checks"])
    for step in engineer_output.get("risk_checks", []):
        lines.append(f"- {step}")
    lines.extend(["", "## Operator Questions"])
    for step in engineer_output.get("operator_questions", []):
        lines.append(f"- {step}")
    lines.append("")
    return "\n".join(lines)



def _run_analysis_lane(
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
    forum_context: str,
    prompt_limits: Dict[str, int],
    web_roles: set[str],
    scout_round1: Dict[str, Dict[str, Any]],
    case_key: str | None = None,
    workspace_root: Path | None = None,
    mandate_program=None,
    mandate_key: str | None = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not bool(program.analysis.get("enabled", True)):
        return [], {"enabled": False, "requests": []}
    if not bool(program.analysis.get("auto_run", True)):
        return [], {"enabled": True, "auto_run": False, "requests": []}

    requests = collect_analysis_requests(
        scout_round1,
        max_requests=int(
            program.analysis.get(
                "max_requests_per_case",
                program.analysis.get("max_requests_per_cycle", 0),
            )
        ),
    )
    if not requests:
        return [], {"enabled": True, "requests": []}

    analysis_root = ensure_dir((workspace_root or run_dir) / str(program.analysis.get("workspace_subdir", "analysis")))
    source_policy = _source_policy(policy)
    data_access = _analysis_data_access(data_sources)
    # Precompute memory context on the owning thread; Storage wraps a single SQLite
    # connection and must not be touched from analysis worker threads.
    memory_digest = storage.render_memory_digest(
        storage.load_memory_snapshot(
            max_hypotheses=12,
            max_posts=24,
            max_notes=16,
            max_docket=12,
        )
    )
    memory_digest_path = analysis_root / "memory_digest.md"
    write_text(memory_digest_path, memory_digest)
    reports: List[Dict[str, Any]] = []
    manifest: Dict[str, Any] = {
        "enabled": True,
        "requests": [],
    }

    def job(request: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]], Path, Path, Path]:
        request_key = request["request_key"]
        workspace_dir = prepare_analysis_workspace(
            analysis_root=analysis_root,
            request=request,
            packet_view=_role_packet_view(packet, "analysis_worker"),
            forum_context=forum_context,
            source_policy=source_policy,
            data_access=data_access,
        )
        artifact_access = _prompt_artifact_access(
            run_dir=run_dir,
            packet_path=run_dir / "research_packet.json",
            forum_context_path=workspace_dir / "forum_context.md",
            memory_digest_path=memory_digest_path,
            workspace_dir=workspace_dir,
            extra_artifacts={
                "analysis_request_json": workspace_dir / "analysis_request.json",
                "research_packet_view_json": workspace_dir / "research_packet_view.json",
                "source_policy_json": workspace_dir / "source_policy.json",
                "data_access_json": workspace_dir / "data_access.json",
            },
        )
        task_program_bundle = prepare_task_program_bundle(
            run_dir=run_dir,
            program=program,
            mandate_program_path=(mandate_program.path if mandate_program is not None else None),
        )
        output, meta = run_agent_role(
            program=program,
            repo_root=workspace_dir,
            role_name="analysis_worker",
            artifact_stem=f"analysis__{request_key}",
            system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
            role_prompt_path=role_prompt_paths["analysis_worker"],
            research_program_path=_constitution_prompt_path(program),
            role_program_paths=(program.role_program_map().get("analysis_worker", ()) if callable(getattr(program, "role_program_map", None)) else ()),
            task_program_paths=tuple(task_program_bundle["task_program_paths"]),
            schema_path=schema_paths["analysis"],
            model=_role_model(policy, "analysis_worker"),
            fallback_models=_role_fallback_models(policy, "analysis_worker"),
            reasoning_effort=_role_reasoning_effort(policy, "analysis_worker"),
            approval_policy=_role_approval_policy(policy, "analysis_worker"),
            sandbox_mode=_role_sandbox_mode(policy, "analysis_worker"),
            web_search_enabled="analysis_worker" in web_roles,
            js_repl_node_path=policy.get("js_repl_node_path"),
            run_dir=run_dir,
            context_sections=[
                ("MANDATE JSON", mandate_program.request_payload() if mandate_program is not None else {"mandate_key": mandate_key}),
                ("PHASE JSON", {"round": "analysis", "role": "analysis_worker", "mission": "Perform bounded read-only research computation and return only the requested findings."}),
                ("OPERATOR DIRECTIVE", directive_text),
                ("SOURCE POLICY JSON", source_policy),
                ("ANALYSIS REQUEST JSON", request),
                ("ANALYSIS WORKSPACE JSON", {"workspace_dir": str(workspace_dir), "writable_scope": str(workspace_dir), "workspace_files": ["README.md", "analysis_request.json", "research_packet_view.json", "forum_context.md", "source_policy.json", "data_access.json"]}),
                ("ARTIFACT ACCESS JSON", artifact_access),
                ("RESEARCH PACKET JSON", _role_packet_view(packet, "analysis_worker")),
                ("FORUM CONTEXT MARKDOWN", forum_context),
                ("MEMORY DIGEST MARKDOWN", memory_digest),
            ],
            prompt_limits=prompt_limits,
            timeout_sec=_role_timeout_sec(policy, "analysis_worker", mandate_program),
            lease_root=program.resolve_path((getattr(program, "runtime", {}) or {}).get("process_lease_dir", "var/confinia/process_leases")),
            process_owner={"kind": "run", "key": run_id},
        )
        verified_artifacts = verify_created_artifacts(output, workspace_dir)
        report_md_path = workspace_dir / "report.md"
        write_text(report_md_path, render_analysis_report(output, verified_artifacts))
        workspace_manifest = build_workspace_manifest(workspace_dir)
        workspace_manifest_path = workspace_dir / "workspace_manifest.json"
        write_json(workspace_manifest_path, workspace_manifest)
        return output, meta, verified_artifacts, workspace_dir, report_md_path, workspace_manifest_path

    max_parallel = max(1, int(program.analysis.get("max_parallel_requests", 1)))
    with ThreadPoolExecutor(max_workers=max_parallel) as pool:
        future_requests = {pool.submit(job, request): request for request in requests}
        for future in as_completed(future_requests):
            request = future_requests[future]
            try:
                output, meta, verified_artifacts, workspace_dir, report_md_path, workspace_manifest_path = future.result()
            except Exception as exc:
                storage.record_event(
                    run_id=run_id,
                    event_type="analysis_failed",
                    severity="elevated",
                    title=f"Analysis failed: {request['title']}",
                    body_markdown=str(exc),
                    payload={
                        "request_key": request["request_key"],
                        "requested_by_roles": request.get("requested_by_roles", []),
                    },
                    case_key=case_key,
                )
                manifest["requests"].append({"request": request, "error": str(exc)})
                continue
            report_json_path = Path(meta["artifacts"]["output_path"])
            enriched = {**output, "created_artifacts": verified_artifacts, "requested_by_roles": request.get("requested_by_roles", [])}
            reports.append(enriched)
            workspace_manifest_sha256 = hash_file(workspace_manifest_path)
            storage.record_analysis_report(
                run_id=run_id,
                mandate_key=mandate_key,
                request_key=output["request_key"],
                request_title=output["request_title"],
                hypothesis_key=output.get("hypothesis_key"),
                status=output["status"],
                summary=output["summary"],
                methodology=output.get("methodology", []),
                key_findings=output.get("key_findings", []),
                follow_up_questions=output.get("follow_up_questions", []),
                cited_sources=output.get("cited_sources", []),
                created_artifacts=verified_artifacts,
                report_json_path=report_json_path,
                report_md_path=report_md_path,
                workspace_dir=workspace_dir,
                case_key=case_key,
            )
            storage.record_artifact(run_id=run_id, artifact_type="analysis_report_json", path=report_json_path, sha256=hash_file(report_json_path), hypothesis_key=output.get("hypothesis_key"), case_key=case_key)
            storage.record_artifact(run_id=run_id, artifact_type="analysis_report_md", path=report_md_path, sha256=hash_file(report_md_path), hypothesis_key=output.get("hypothesis_key"), case_key=case_key)
            for artifact in verified_artifacts:
                storage.record_artifact(
                    run_id=run_id,
                    artifact_type=f"analysis_{artifact['artifact_kind']}",
                    path=Path(artifact["path"]),
                    sha256=artifact["sha256"],
                    hypothesis_key=output.get("hypothesis_key"),
                    case_key=case_key,
                )
            _record_role_execution(
                storage=storage,
                run_id=run_id,
                role_name="analysis_worker",
                metadata=meta,
                hypothesis_key=output.get("hypothesis_key"),
                workspace_dir=workspace_dir,
                workspace_manifest_path=workspace_manifest_path,
                workspace_manifest_sha256=workspace_manifest_sha256,
                case_key=case_key,
            )
            findings = output.get("key_findings", [])
            body_lines = [output["summary"], "", "Key findings:"]
            for item in findings:
                body_lines.append(f"- {item}")
            storage.add_forum_post(
                run_id=run_id,
                round_name="analysis",
                role="analysis_worker",
                post_type="analysis_report",
                hypothesis_key=output.get("hypothesis_key"),
                title=output["request_title"],
                body_markdown="\n".join(body_lines),
                confidence=None,
                novelty=None,
                urgency=float(request.get("priority", 1)),
                cited_sources=output.get("cited_sources", []),
                questions=output.get("follow_up_questions", []),
                case_key=case_key,
            )
            storage.record_event(
                run_id=run_id,
                event_type="analysis_completed",
                severity="normal",
                title=f"Analysis completed: {output['request_title']}",
                body_markdown=output["summary"],
                payload={
                    "request_key": output["request_key"],
                    "status": output["status"],
                    "requested_by_roles": request.get("requested_by_roles", []),
                    "artifact_count": len(verified_artifacts),
                },
                case_key=case_key,
            )
            manifest["requests"].append(
                {
                    "request": request,
                    "report": enriched,
                    "meta": meta,
                    "workspace_dir": str(workspace_dir),
                    "report_json_path": str(report_json_path),
                    "report_md_path": str(report_md_path),
                }
            )
    return reports, manifest


def _run_quant_engineer_if_needed(
    *,
    storage: Storage,
    repo: Path,
    program,
    policy: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    schema_paths: Dict[str, Path],
    run_dir: Path,
    packet: Dict[str, Any],
    directive_text: str,
    prompt_limits: Dict[str, int],
    web_roles: set[str],
    mandate_program=None,
    mandate_key: str | None = None,
) -> Dict[str, Any] | None:
    if not bool(program.quant_engineering.get("enabled", True)):
        return None
    if not bool(program.quant_engineering.get("auto_run_approved", True)):
        return None
    approved = storage.list_indicator_requests(statuses=["approved"], limit=1)
    if not approved:
        return None
    request = approved[0]
    engineering_memory_digest = storage.render_memory_digest(
        storage.load_memory_snapshot(max_hypotheses=12, max_posts=24, max_notes=16, max_docket=12)
    )
    request_snapshot_path = run_dir / "engineering" / f"{request['request_key']}_request_snapshot.json"
    engineering_memory_path = run_dir / "engineering" / "desk_memory_digest.md"
    write_text(engineering_memory_path, engineering_memory_digest)
    write_json(request_snapshot_path, _engineering_context(request, packet))
    engineering_artifact_access = _prompt_artifact_access(
        run_dir=run_dir,
        packet_path=run_dir / "research_packet.json",
        memory_digest_path=engineering_memory_path,
        extra_artifacts={"approved_indicator_request_json": request_snapshot_path},
    )
    engineer_output, engineer_meta = run_agent_role(
        program=program,
        repo_root=repo,
        role_name="quant_engineer",
        artifact_stem=f"qe__{request['request_key'][:24]}",
        system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
        role_prompt_path=role_prompt_paths["quant_engineer"],
        research_program_path=_constitution_prompt_path(program),
        task_program_paths=tuple(
            prepare_task_program_bundle(
                run_dir=run_dir,
                program=program,
                mandate_program_path=(mandate_program.path if mandate_program is not None else None),
            )["task_program_paths"]
        ),
        schema_path=schema_paths["engineer"],
        model=_role_model(policy, "quant_engineer"),
        fallback_models=_role_fallback_models(policy, "quant_engineer"),
        reasoning_effort=_role_reasoning_effort(policy, "quant_engineer"),
        approval_policy=_role_approval_policy(policy, "quant_engineer"),
        sandbox_mode=_role_sandbox_mode(policy, "quant_engineer"),
        web_search_enabled="quant_engineer" in web_roles,
        js_repl_node_path=policy.get("js_repl_node_path"),
        run_dir=run_dir,
        context_sections=[
            ("MANDATE JSON", mandate_program.request_payload() if mandate_program is not None else {"mandate_key": mandate_key}),
            ("PHASE JSON", {"round": "engineering", "role": "quant_engineer", "mission": "Turn an approved indicator request into a scoped implementation/backfill/validation plan without inventing code changes."}),
            ("OPERATOR DIRECTIVE", directive_text),
            ("SOURCE POLICY JSON", _source_policy(policy)),
            ("ARTIFACT ACCESS JSON", engineering_artifact_access),
            ("INDICATOR REQUEST JSON", _engineering_context(request, packet)),
            ("RESEARCH PACKET JSON", _role_packet_view(packet, "quant_engineer")),
            ("FORUM CONTEXT MARKDOWN", engineering_memory_digest),
        ],
        prompt_limits=prompt_limits,
        timeout_sec=_role_timeout_sec(policy, "quant_engineer", mandate_program),
        lease_root=program.resolve_path((getattr(program, "runtime", {}) or {}).get("process_lease_dir", "var/confinia/process_leases")),
        process_owner={"kind": "run", "key": run_dir.name},
    )
    engineering_dir = ensure_dir(run_dir / "engineering" / request["request_key"])
    plan_json_path = engineering_dir / "plan.json"
    plan_md_path = engineering_dir / "plan.md"
    if engineer_output.get("decision") == "plan":
        validate_engineering_plan(
            engineer_output=engineer_output,
            request_row=request,
            program=program,
        )
    write_json(plan_json_path, engineer_output)
    write_json(engineering_dir / "plan_meta.json", engineer_meta)
    _record_role_execution(
        storage=storage,
        run_id=run_dir.name,
        role_name="quant_engineer",
        metadata=engineer_meta,
    )
    write_text(plan_md_path, _render_engineering_plan(engineer_output))
    decision = str(engineer_output.get("decision", "defer")).strip()
    if decision == "plan":
        storage.mark_indicator_request_planned(request_key=request["request_key"], plan_run_id=run_dir.name)
    elif decision == "reject":
        storage.update_indicator_request_status(
            request_key=request["request_key"],
            status="rejected",
            plan_run_id=run_dir.name,
        )
    else:
        storage.update_indicator_request_status(
            request_key=request["request_key"],
            status="deferred",
            plan_run_id=run_dir.name,
        )
    storage.record_artifact(run_id=run_dir.name, artifact_type="indicator_plan_json", path=plan_json_path, sha256=hash_file(plan_json_path))
    storage.record_artifact(run_id=run_dir.name, artifact_type="indicator_plan_md", path=plan_md_path, sha256=hash_file(plan_md_path))
    storage.record_event(
        run_id=run_dir.name,
        event_type="indicator_plan_created" if decision == "plan" else "indicator_plan_reviewed",
        severity="normal",
        title=f"Indicator {decision} for {request['request_key']}",
        body_markdown=engineer_output.get("summary", ""),
        payload={"request_key": request["request_key"], "decision": engineer_output.get("decision")},
    )
    return {
        "request_key": request["request_key"],
        "plan_json_path": str(plan_json_path),
        "plan_md_path": str(plan_md_path),
        "engineer_meta": engineer_meta,
    }


def _preflight_failure_text(report: Dict[str, Any]) -> str:
    lines = ["preflight failed"]
    for issue in list(report.get("issues") or []):
        lines.append(f"- {issue}")
    return "\n".join(lines)


def preflight(program_path: Path, data_sources_path: Path) -> None:
    program = load_program(program_path)
    data_sources = load_data_sources(data_sources_path)
    issues: List[str] = []
    notes: List[str] = []
    policy: Dict[str, Any] | None = None
    try:
        policy = _load_policy(program.resolve_path(program.prompting["policy_path"]))
    except Exception as exc:  # noqa: BLE001
        issues.append(f"policy:{exc}")
    runtime_state = runtime_health(program)
    for row in runtime_state.get("profiles", []) or []:
        if row.get("ok") or not row.get("required"):
            continue
        issues.append(f"agent_runtime:{row.get('profile_name')}:{row.get('issue') or 'unhealthy'}")
    for path in program.prompt_paths():
        if not path.exists():
            issues.append(f"prompt_path_missing:{path}")
    try:
        storage = Storage(state_db_path(program))
        storage.close()
    except Exception as exc:  # noqa: BLE001
        issues.append(f"state_db:{exc}")
    market_symbol = str(data_sources.market_core.get("symbol") or program.data["symbol"]).strip() or program.data["symbol"]
    indicator_symbol = str(data_sources.market_indicator.get("symbol") or market_symbol).strip() or market_symbol
    market_state: Dict[str, Any] = {}
    with ExitStack() as stack:
        market_conn = source_connection("market_core", data_sources.market_core)
        indicator_conn = source_connection("market_indicator", data_sources.market_indicator)
        if market_conn is not None:
            market_conn = stack.enter_context(market_conn)
        if indicator_conn is not None:
            indicator_conn = stack.enter_context(indicator_conn)
        try:
            market_state = load_market_state(
                data_sources=data_sources,
                market_conn=market_conn,
                indicator_conn=indicator_conn,
                symbol=market_symbol,
                now_ms=int(time.time() * 1000),
            )
        except Exception as exc:  # noqa: BLE001
            issues.append(f"market_core:{exc}")
        try:
            load_indicator_snapshot(
                data_sources=data_sources,
                indicator_conn=indicator_conn,
                symbol=indicator_symbol,
                exchange=market_state.get("exchange"),
            )
        except Exception as exc:  # noqa: BLE001
            issues.append(f"market_indicator:{exc}")
    macro_ready = False
    macro_issue = None
    if data_sources.macro.get("enabled", True):
        try:
            with ExitStack() as stack:
                conn = source_connection("macro", data_sources.macro)
                if conn is not None:
                    conn = stack.enter_context(conn)
                macro_state = load_macro_snapshot(data_sources=data_sources, macro_conn=conn, now_ms=int(time.time() * 1000))
            macro_issue = _validate_source_state(
                "macro",
                macro_state,
                required=bool(data_sources.macro.get("required", False)),
            )
            macro_ready = macro_issue is None
            if macro_issue is not None:
                if bool(data_sources.macro.get("required", False)):
                    issues.append(f"macro:{macro_issue}")
                else:
                    notes.append(f"macro:{macro_issue}")
        except Exception as exc:
            macro_issue = str(exc)
            if data_sources.macro.get("required", False):
                issues.append(f"macro:{macro_issue}")
            else:
                notes.append(f"macro:{macro_issue}")
    options_ready = False
    options_issue = None
    if data_sources.options.get("enabled", True):
        try:
            with ExitStack() as stack:
                conn = source_connection("options", data_sources.options)
                if conn is not None:
                    conn = stack.enter_context(conn)
                options_state = load_options_snapshot(data_sources=data_sources, options_conn=conn, now_ms=int(time.time() * 1000))
            options_issue = _validate_source_state(
                "options",
                options_state,
                required=bool(data_sources.options.get("required", False)),
            )
            options_ready = options_issue is None
            if options_issue is not None:
                if bool(data_sources.options.get("required", False)):
                    issues.append(f"options:{options_issue}")
                else:
                    notes.append(f"options:{options_issue}")
        except Exception as exc:
            options_issue = str(exc)
            if data_sources.options.get("required", False):
                issues.append(f"options:{options_issue}")
            else:
                notes.append(f"options:{options_issue}")
    position_awareness = fetch_position_awareness(data_sources, program)
    required_issues = list(position_awareness["aggregate"].get("required_issues") or [])
    if required_issues:
        issues.append(f"position_required:{', '.join(required_issues)}")
    if program.positions.get("require_all_enabled_sources", False) and not position_awareness["aggregate"]["observation_ready"]:
        issues.append("position_observation_required_but_not_ready")
    if program.positions.get("require_decision_safe", False) and not position_awareness["aggregate"].get("decision_safe", False):
        issues.append(
            "position_decision_safe_required_but_incomplete:"
            f"{position_awareness['aggregate'].get('completeness_state')}"
        )
    report = {
        "status": "ok" if not issues else "issues",
        "issues": issues,
        "notes": notes,
        "model": None if policy is None else policy.get("default_model"),
        "reasoning_effort": None if policy is None else policy.get("default_reasoning_effort"),
        "artifact_root": str(artifact_root(program)),
        "market_symbol": market_symbol,
        "indicator_symbol": indicator_symbol,
        "position_ready": position_awareness["aggregate"]["observation_ready"],
        "position_decision_safe": position_awareness["aggregate"].get("decision_safe"),
        "position_completeness_state": position_awareness["aggregate"].get("completeness_state"),
        "macro_ready": macro_ready,
        "macro_issue": macro_issue,
        "options_ready": options_ready,
        "options_issue": options_issue,
        "position_execution_ready": position_awareness["aggregate"]["execution_ready"],
        "position_issues": position_awareness["aggregate"]["issues"],
        "runtime_health": runtime_state,
    }
    if issues:
        raise RuntimeError(_preflight_failure_text(report))
    print(json.dumps(report, indent=2))


def cycle(
    program_path: Path,
    data_sources_path: Path,
    directive_override: str | None,
    run_id_prefix: str,
    force: bool = False,
    progress_hook=None,
    mandate_program=None,
    mandate_key: str | None = None,
) -> Path:
    from .desk import cycle as desk_cycle

    return desk_cycle(
        program_path,
        data_sources_path,
        directive_override,
        run_id_prefix,
        force=force,
        progress_hook=progress_hook,
        mandate_program=mandate_program,
        mandate_key=mandate_key,
    )


def daemon(
    program_path: Path,
    data_sources_path: Path,
    directive_override: str | None,
    run_id_prefix: str,
    max_cycles: int | None = None,
    force: bool = False,
    max_runtime_seconds: int | None = None,
) -> None:
    from .desk import daemon as desk_daemon

    return desk_daemon(
        program_path,
        data_sources_path,
        directive_override,
        run_id_prefix,
        max_cycles=max_cycles,
        force=force,
        max_runtime_seconds=max_runtime_seconds,
    )
