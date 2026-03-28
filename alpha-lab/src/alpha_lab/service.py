from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import time
from pathlib import Path
import shutil
import threading
from typing import Any

from .config import AlphaLabConfig
from .features import build_policy_input_set
from .lab_engine import (
    build_attention,
    build_candidates,
    build_manifest,
    build_sleeves,
    build_trials,
    lab_metrics_snapshot,
    lab_snapshot,
    published_lab_snapshot,
)
from .candidate_engine import (
    build_live_registry,
    derive_event_observations,
    evaluations_to_rows,
    events_to_rows,
    score_candidate_families,
    simulate_policies,
)
from .store import AlphaLabStore
from .util import append_jsonl, atomic_write_json, configure_logging, ensure_dir, load_json, utc_timestamp
from .lab_research import build_research_result
from .sequence_model import save_sequence_model, train_sequence_model_from_frame


@dataclass(frozen=True)
class RuntimePaths:
    state_db: Path
    latest_lab_json: Path
    latest_sleeves_json: Path
    latest_research_json: Path
    latest_metrics_json: Path
    health_json: Path
    control_plane_root: Path
    mirror_latest_lab_json: Path
    mirror_latest_sleeves_json: Path
    mirror_latest_research_json: Path
    mirror_latest_metrics_json: Path
    mirror_health_json: Path
    log_path: Path
    artifacts_dir: Path
    study_archive_root: Path


def runtime_paths(config: AlphaLabConfig) -> RuntimePaths:
    runtime_root = config.resolve_path(str(config.runtime["runtime_root"]))
    state_root = ensure_dir(runtime_root / "state")
    published_root = ensure_dir(runtime_root / "published")
    artifacts_root = ensure_dir(runtime_root / "artifacts")
    control_plane_root = ensure_dir(config.root / "var" / "control_plane")
    study_archive_root = ensure_dir(config.resolve_path(config.study["archive_root"]))
    return RuntimePaths(
        state_db=state_root / "alpha_lab.sqlite",
        latest_lab_json=published_root / "latest_lab.json",
        latest_sleeves_json=published_root / "latest_sleeves.json",
        latest_research_json=published_root / "latest_research.json",
        latest_metrics_json=published_root / "latest_metrics.json",
        health_json=config.resolve_path(config.output["health_path"]),
        control_plane_root=control_plane_root,
        mirror_latest_lab_json=control_plane_root / "latest_lab.json",
        mirror_latest_sleeves_json=control_plane_root / "latest_sleeves.json",
        mirror_latest_research_json=control_plane_root / "latest_research.json",
        mirror_latest_metrics_json=control_plane_root / "latest_metrics.json",
        mirror_health_json=control_plane_root / "hl_alpha_lab_health.json",
        log_path=runtime_root / "logs" / "alpha_lab.log",
        artifacts_dir=artifacts_root,
        study_archive_root=study_archive_root,
    )


def _health_payload(
    *,
    config: AlphaLabConfig,
    latest_payload: dict[str, Any] | None,
    metrics: dict[str, Any],
    issues: list[str],
    include_staleness: bool = True,
) -> dict[str, Any]:
    combined_issues = list(issues)
    max_snapshot_age_ms = int(config.output.get("max_snapshot_age_ms", 900_000))
    if include_staleness and latest_payload is not None and latest_payload.get("as_of_ms") is not None and max_snapshot_age_ms > 0:
        age_ms = max(0, int(datetime.now(timezone.utc).timestamp() * 1000) - int(latest_payload["as_of_ms"]))
        if age_ms > max_snapshot_age_ms:
            combined_issues.append(f"lab_stale:{age_ms}>{max_snapshot_age_ms}")
    combined_issues = list(dict.fromkeys(str(item).strip() for item in combined_issues if str(item).strip()))
    status = "ok" if not combined_issues else "degraded"
    return {
        "component": "alpha_lab",
        "status": status,
        "issues": combined_issues,
        "updated_at_utc": utc_timestamp(),
        "validation_state": None if latest_payload is None else latest_payload.get("validation_state"),
        "actionability": None if latest_payload is None else latest_payload.get("actionability"),
        "latest_as_of_utc": None if latest_payload is None else latest_payload.get("as_of_utc"),
        "latest_as_of_ms": None if latest_payload is None else latest_payload.get("as_of_ms"),
        "lab_run_key": None if latest_payload is None else latest_payload.get("lab_run_key"),
        "poll_sec": int(config.polling.get("poll_sec", 300)),
        "metrics": metrics,
    }


def _write_health(paths: RuntimePaths, payload: dict[str, Any]) -> None:
    atomic_write_json(paths.health_json, payload)
    atomic_write_json(paths.mirror_health_json, payload)


def _load_latest_metrics(paths: RuntimePaths) -> dict[str, Any]:
    if not paths.latest_metrics_json.exists():
        return {}
    payload = load_json(paths.latest_metrics_json)
    return payload if isinstance(payload, dict) else {}


def _mode_class(mode: str) -> str:
    normalized = str(mode or "live").strip().lower()
    if normalized == "daemon":
        return "daemon"
    if normalized.startswith("backfill"):
        return "backfill"
    return normalized


def _allowed_modes(config: AlphaLabConfig, key: str, default: list[str]) -> set[str]:
    raw = config.output.get(key)
    values = default if raw is None else raw
    if isinstance(values, str):
        values = [values]
    return {str(item).strip().lower() for item in values if str(item).strip()}


def _should_persist_raw(config: AlphaLabConfig, *, mode: str, artifact: str) -> bool:
    key = f"persist_raw_{artifact}_modes"
    defaults = ["backfill", "live"]
    return _mode_class(mode) in _allowed_modes(config, key, defaults)


def _prune_artifacts(config: AlphaLabConfig, paths: RuntimePaths) -> None:
    retain_raw = config.output.get("retain_artifact_runs")
    if retain_raw is None:
        return
    retain_runs = max(1, int(retain_raw))
    artifact_dirs = sorted(
        (path for path in paths.artifacts_dir.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    for stale_dir in artifact_dirs[retain_runs:]:
        shutil.rmtree(stale_dir, ignore_errors=True)


def _write_failure_health(
    *,
    config: AlphaLabConfig,
    paths: RuntimePaths,
    error: Exception,
    logger,
) -> None:
    latest_payload = load_latest_lab(paths)
    metrics = _load_latest_metrics(paths)
    error_name = type(error).__name__
    error_message = " ".join(str(error).strip().split())[:240]
    issues = [f"daemon_iteration_failed:{error_name}"]
    if error_message:
        issues.append(f"last_error:{error_message}")
    health = _health_payload(
        config=config,
        latest_payload=latest_payload,
        metrics=metrics,
        issues=issues,
    )
    health["last_error_type"] = error_name
    health["last_error_message"] = error_message
    _write_health(paths, health)
    logger.exception("alpha lab daemon iteration failed")


def _write_control_plane_payloads(
    paths: RuntimePaths,
    *,
    published_payload: dict[str, Any],
    latest_research_payload: dict[str, Any],
    sleeves_payload: dict[str, Any],
    metrics_payload: dict[str, Any],
    health_payload: dict[str, Any],
) -> None:
    atomic_write_json(paths.latest_lab_json, published_payload)
    atomic_write_json(paths.latest_sleeves_json, sleeves_payload)
    atomic_write_json(paths.latest_research_json, latest_research_payload)
    atomic_write_json(paths.latest_metrics_json, metrics_payload)
    atomic_write_json(paths.health_json, health_payload)
    atomic_write_json(paths.mirror_latest_lab_json, published_payload)
    atomic_write_json(paths.mirror_latest_sleeves_json, sleeves_payload)
    atomic_write_json(paths.mirror_latest_research_json, latest_research_payload)
    atomic_write_json(paths.mirror_latest_metrics_json, metrics_payload)
    atomic_write_json(paths.mirror_health_json, health_payload)


def _ensure_sequence_model_artifact(
    config: AlphaLabConfig,
    *,
    as_of_ms: int | None,
    logger,
) -> dict[str, Any] | None:
    sequence_cfg = dict(config.sequence_model)
    if not bool(sequence_cfg.get("enabled", False)):
        return None
    model_path = config.resolve_path(str(sequence_cfg["model_path"]))
    if model_path.exists():
        return None
    disabled_sequence_raw = deepcopy(config.raw)
    disabled_sequence_raw["sequence_model"] = {**sequence_cfg, "enabled": False}
    bootstrap_config = AlphaLabConfig(root=config.root, raw=disabled_sequence_raw)
    logger.info("bootstrapping initial sequence model artifact at %s", model_path)
    inputs = build_policy_input_set(config=bootstrap_config, as_of_ms=as_of_ms)
    import pandas as pd

    frame = pd.DataFrame(inputs.feature_rows)
    artifact = train_sequence_model_from_frame(frame, sequence_cfg, as_of_ms=inputs.as_of_ms)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    save_sequence_model(model_path, artifact)
    return {
        "model_path": str(model_path),
        "model_signature": artifact.get("model_signature"),
        "model_id": artifact.get("model_id"),
        "training": dict(artifact.get("training") or {}),
        "as_of_ms": inputs.as_of_ms,
    }


def _sleeves_payload(lab_payload: dict[str, Any]) -> dict[str, Any]:
    sleeves = list(lab_payload.get("sleeves") or [])
    attention = list(lab_payload.get("attention") or [])[:16]
    summary = dict(lab_payload.get("summary") or {})
    return {
        "generated_at_utc": utc_timestamp(),
        "as_of_ms": lab_payload.get("as_of_ms"),
        "as_of_utc": lab_payload.get("as_of_utc"),
        "lab_run_key": lab_payload.get("lab_run_key"),
        "validation_state": lab_payload.get("validation_state"),
        "payload_contract": {
            "mode": "compact_sleeve_snapshot",
            "counts_are_totals": True,
            "row_limits": {"sleeves": len(sleeves), "attention": 16},
            "included_counts": {"sleeves": len(sleeves), "attention": len(attention)},
            "total_counts": {
                "sleeves": int(summary.get("sleeve_count") or len(sleeves)),
                "promoted_sleeves": int(summary.get("promoted_sleeve_count") or 0),
                "challenger_sleeves": int(summary.get("challenger_sleeve_count") or 0),
                "attention": int(summary.get("attention_count") or len(attention)),
            },
        },
        "sleeves": sleeves,
        "attention": attention,
    }


def _study_archive_path(root: Path, kind: str, *, timestamp_utc: str) -> Path:
    month = str(timestamp_utc or utc_timestamp())[:7]
    return ensure_dir(root / kind) / f"{month}.jsonl"


def _compact_sleeve_row(row: dict[str, Any]) -> dict[str, Any]:
    monitoring = dict(row.get("monitoring_contract") or {})
    return {
        "sleeve_id": row.get("sleeve_id"),
        "candidate_id": row.get("candidate_id"),
        "promotion_state": row.get("promotion_state"),
        "indicator_type": (row.get("active_expression") or {}).get("indicator_type"),
        "timeframe": (row.get("active_expression") or {}).get("timeframe"),
        "approach_side": (row.get("active_expression") or {}).get("approach_side"),
        "predicate_summary": (row.get("active_expression") or {}).get("predicate_summary"),
        "recommended_side": (row.get("deployment_program") or {}).get("recommended_side"),
        "base_weight": (row.get("risk_envelope") or {}).get("base_weight"),
        "max_weight": (row.get("risk_envelope") or {}).get("max_weight"),
        "judge_prior_score": monitoring.get("judge_prior_score") or (row.get("risk_envelope") or {}).get("judge_prior_score"),
        "historical_reward_mean": monitoring.get("historical_reward_mean") or (row.get("risk_envelope") or {}).get("historical_reward_mean"),
        "controller_score": monitoring.get("controller_score") or (row.get("risk_envelope") or {}).get("controller_score"),
    }


def _compact_attention_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "attention_key": row.get("attention_key"),
        "candidate_id": row.get("candidate_id"),
        "sleeve_id": row.get("sleeve_id"),
        "promotion_state": row.get("promotion_state"),
        "trigger_state": row.get("trigger_state"),
        "significance_band": row.get("significance_band"),
        "recommended_side": row.get("recommended_side"),
        "predicate_summary": row.get("predicate_summary"),
        "operative_label": row.get("operative_label"),
        "proximity_bps": row.get("proximity_bps"),
    }


def _compact_candidate_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidate_id": row.get("candidate_id") or row.get("candidate_key"),
        "family_id": row.get("family_id") or row.get("family_stream_id"),
        "indicator_type": row.get("indicator_type"),
        "timeframe": row.get("timeframe"),
        "approach_side": row.get("approach_side"),
        "predicate_summary": row.get("predicate_summary"),
        "status": row.get("status"),
        "event_count": row.get("event_count"),
        "expectancy_bps": row.get("expectancy_bps"),
        "recent_expectancy_bps": row.get("recent_expectancy_bps"),
        "significance_score": row.get("significance_score"),
        "controller_score": row.get("controller_score"),
        "judge_prior_score": row.get("judge_prior_score"),
    }


def _sleeve_transitions(*, sleeves: list[dict[str, Any]], prior_states: dict[str, str]) -> list[dict[str, Any]]:
    transitions: list[dict[str, Any]] = []
    for row in sleeves:
        candidate_id = str(row.get("candidate_id") or "").strip()
        current_state = str(row.get("promotion_state") or "").strip()
        previous_state = str(prior_states.get(candidate_id) or "").strip()
        if not candidate_id or current_state == previous_state:
            continue
        transitions.append(
            {
                "candidate_id": candidate_id,
                "sleeve_id": row.get("sleeve_id"),
                "previous_state": previous_state or None,
                "current_state": current_state,
                "indicator_type": (row.get("active_expression") or {}).get("indicator_type"),
                "timeframe": (row.get("active_expression") or {}).get("timeframe"),
                "approach_side": (row.get("active_expression") or {}).get("approach_side"),
                "predicate_summary": (row.get("active_expression") or {}).get("predicate_summary"),
            }
        )
    return transitions


def _write_study_archive(
    *,
    config: AlphaLabConfig,
    paths: RuntimePaths,
    lab_payload: dict[str, Any],
    latest_research: dict[str, Any],
    prior_states: dict[str, str],
    mode: str,
) -> None:
    if not bool(config.study.get("enabled", True)):
        return
    generated_at_utc = str(lab_payload.get("generated_at_utc") or utc_timestamp())
    sleeves = list(lab_payload.get("sleeves") or [])
    promoted_sleeves = [row for row in sleeves if str(row.get("promotion_state") or "") == "promoted"]
    challenger_sleeves = [row for row in sleeves if str(row.get("promotion_state") or "") == "challenger"]
    study_cfg = config.study
    transitions = _sleeve_transitions(sleeves=sleeves, prior_states=prior_states)
    run_record = {
        "record_type": "alpha_lab_run_v1",
        "recorded_at_utc": utc_timestamp(),
        "generated_at_utc": generated_at_utc,
        "lab_run_key": lab_payload.get("lab_run_key"),
        "mode": mode,
        "as_of_ms": lab_payload.get("as_of_ms"),
        "as_of_utc": lab_payload.get("as_of_utc"),
        "validation_state": lab_payload.get("validation_state"),
        "actionability": lab_payload.get("actionability"),
        "manifest": {
            "manifest_id": (lab_payload.get("manifest") or {}).get("manifest_id"),
            "hashes": dict((lab_payload.get("manifest") or {}).get("hashes") or {}),
            "coverage": dict((lab_payload.get("manifest") or {}).get("coverage") or {}),
            "freshness": dict((lab_payload.get("manifest") or {}).get("freshness") or {}),
            "integrity_status": (lab_payload.get("manifest") or {}).get("integrity_status"),
        },
        "summary": dict(lab_payload.get("summary") or {}),
        "issues": list(lab_payload.get("issues") or []),
        "evaluation_contract": dict(lab_payload.get("evaluation_contract") or {}),
        "runtime_durations_ms": dict(((lab_payload.get("summary") or {}).get("runtime_durations_ms") or {})),
        "top_promoted_sleeves": [_compact_sleeve_row(row) for row in promoted_sleeves[: max(1, int(study_cfg["top_promoted_sleeves"]))]],
        "top_challenger_sleeves": [_compact_sleeve_row(row) for row in challenger_sleeves[: max(1, int(study_cfg["top_challenger_sleeves"]))]],
        "top_attention": [_compact_attention_row(row) for row in list(lab_payload.get("attention") or [])[: max(1, int(study_cfg["top_attention_rows"]))]],
        "rejected_candidates": [_compact_candidate_row(row) for row in list(lab_payload.get("rejected_candidates") or [])[: max(1, int(study_cfg["top_rejected_candidates"]))]],
        "sleeve_transitions": transitions,
    }
    research_record = {
        "record_type": "alpha_lab_research_v1",
        "recorded_at_utc": utc_timestamp(),
        "generated_at_utc": str(latest_research.get("generated_at_utc") or generated_at_utc),
        "research_key": latest_research.get("research_key"),
        "request": dict(latest_research.get("request") or {}),
        "summary": latest_research.get("summary"),
        "research_charter": dict(latest_research.get("research_charter") or {}),
        "program_boundary": dict(latest_research.get("program_boundary") or {}),
        "loop_discipline": dict(latest_research.get("loop_discipline") or {}),
        "scoreboard": dict(latest_research.get("scoreboard") or {}),
        "promotions": [_compact_candidate_row(row) for row in list(latest_research.get("promotions") or [])],
        "retirement_updates": [_compact_candidate_row(row) for row in list(latest_research.get("retirement_updates") or [])],
        "rejected_candidates": [_compact_candidate_row(row) for row in list(latest_research.get("rejected_candidates") or [])],
        "ablations": [_compact_candidate_row(row) for row in list(latest_research.get("ablations") or [])[: max(1, int(study_cfg["top_ablation_rows"]))]],
    }
    append_jsonl(_study_archive_path(paths.study_archive_root, "lab_runs", timestamp_utc=generated_at_utc), run_record)
    append_jsonl(_study_archive_path(paths.study_archive_root, "research_runs", timestamp_utc=generated_at_utc), research_record)
    for row in transitions:
        append_jsonl(
            _study_archive_path(paths.study_archive_root, "sleeve_transitions", timestamp_utc=generated_at_utc),
            {
                "record_type": "alpha_lab_sleeve_transition_v1",
                "recorded_at_utc": utc_timestamp(),
                "lab_run_key": lab_payload.get("lab_run_key"),
                "as_of_ms": lab_payload.get("as_of_ms"),
                "as_of_utc": lab_payload.get("as_of_utc"),
                **row,
            },
        )


def run_once(config: AlphaLabConfig, *, as_of_ms: int | None = None, mode: str = "live") -> dict[str, Any]:
    paths = runtime_paths(config)
    logger = configure_logging(paths.log_path)
    runtime = config.runtime
    store = AlphaLabStore(
        paths.state_db,
        busy_timeout_ms=int(runtime["sqlite_busy_timeout_ms"]),
        journal_mode=str(runtime["sqlite_journal_mode"]),
        synchronous=str(runtime["sqlite_synchronous"]),
        auto_vacuum=str(runtime["sqlite_auto_vacuum"]),
    )
    try:
        run_started = time.time()
        runtime_durations_ms: dict[str, int] = {}

        stage_started = time.time()
        sequence_bootstrap = _ensure_sequence_model_artifact(config, as_of_ms=as_of_ms, logger=logger)
        runtime_durations_ms["ensure_sequence_model_artifact"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        inputs = build_policy_input_set(config=config, as_of_ms=as_of_ms)
        runtime_durations_ms["build_policy_input_set"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        events = derive_event_observations(inputs)
        runtime_durations_ms["derive_event_observations"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        evaluations = simulate_policies(inputs, config, events=events)
        runtime_durations_ms["simulate_policies"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        controller = store.load_search_controller(
            max_candidate_rows=int(config.search_controller["judge_max_candidate_rows"])
        )
        runtime_durations_ms["load_search_controller_pre"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        family_summary = score_candidate_families(evaluations, config, controller=controller)
        runtime_durations_ms["score_candidate_families"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        live_registry = build_live_registry(inputs=inputs, family_summary=family_summary, config=config)
        runtime_durations_ms["build_live_registry"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        manifest = build_manifest(inputs, config)
        candidates = build_candidates(family_summary, config=config)
        trials = build_trials(candidates=candidates, family_summary=family_summary, manifest=manifest)
        sleeves = build_sleeves(candidates=candidates, family_summary=family_summary, config=config)
        attention = build_attention(live_registry, candidates=candidates, sleeves=sleeves)
        prior_states = store.load_current_sleeve_states([str(row.candidate_id) for row in sleeves])
        runtime_durations_ms["build_lab_objects"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        lab_payload = lab_snapshot(
            config=config,
            inputs=inputs,
            manifest=manifest,
            family_summary=family_summary,
            candidates=candidates,
            trials=trials,
            sleeves=sleeves,
            attention=attention,
            discovery_ledger=[],
            latest_research=None,
            runtime_durations_ms=runtime_durations_ms,
        )
        if sequence_bootstrap is not None:
            lab_payload["sequence_model_bootstrap"] = sequence_bootstrap
        runtime_durations_ms["lab_snapshot"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        latest_research = build_research_result(
            config=config,
            store=store,
            request_payload={
                "title": "Continuous alpha lab research",
                "objective": "Continuously surface event-conditioned strategy sleeves that deserve promotion, retirement, or closer supervision.",
                "request_key": "continuous_alpha_lab_research",
                "experiment_spec": {"as_of_ms": inputs.as_of_ms},
            },
            family_summary=family_summary,
            live_registry=live_registry,
            as_of_ms=inputs.as_of_ms,
            as_of_utc=inputs.as_of_utc,
            output_path=paths.latest_research_json,
        )
        runtime_durations_ms["build_research_result"] = int((time.time() - stage_started) * 1000)
        lab_payload["latest_research"] = {
            "research_key": latest_research.get("research_key"),
            "summary": latest_research.get("summary"),
            "generated_at_utc": latest_research.get("generated_at_utc"),
            "research_charter": latest_research.get("research_charter"),
            "program_boundary": latest_research.get("program_boundary"),
            "loop_discipline": latest_research.get("loop_discipline"),
            "promotions": list(latest_research.get("promotions") or [])[:6],
            "retirement_updates": list(latest_research.get("retirement_updates") or [])[:6],
        }
        run_key = str(lab_payload["lab_run_key"])
        stage_started = time.time()
        discovery_summary = store.record_lab_run(
            run_key=run_key,
            mode=mode,
            lab_payload=lab_payload,
            latest_json_path=None,
            crowding_threshold=int(config.evaluation["search_budget_trial_threshold"]),
        )
        runtime_durations_ms["record_lab_run"] = int((time.time() - stage_started) * 1000)

        stage_started = time.time()
        history_counts = store.history_counts()
        prune_buffer_runs = max(0, int(config.output["prune_buffer_runs"]))
        should_prune = (
            int(history_counts["lab_runs"]) > int(config.output["retain_state_runs"]) + prune_buffer_runs
            or int(history_counts["research_runs"]) > int(config.output["retain_research_runs"]) + prune_buffer_runs
        )
        prune_summary = {"skipped": True}
        if should_prune:
            prune_summary = store.prune_history(
                retain_lab_runs=int(config.output["retain_state_runs"]),
                retain_research_runs=int(config.output["retain_research_runs"]),
                incremental_vacuum_pages=int(runtime["sqlite_incremental_vacuum_pages"]),
            )
        runtime_durations_ms["prune_history"] = int((time.time() - stage_started) * 1000)
        runtime_durations_ms["record_and_prune_store"] = (
            int(runtime_durations_ms["record_lab_run"]) + int(runtime_durations_ms["prune_history"])
        )

        runtime_durations_ms["load_search_controller_post"] = 0
        lab_payload["summary"]["discovery"] = dict(discovery_summary)
        lab_payload.pop("discovery_ledger", None)
        lab_payload["summary"]["search_controller"] = dict(
            ((controller.get("judge_prior") or {}).get("summary") or {})
        )
        search_diagnostics = dict(lab_payload["summary"].get("search_diagnostics") or {})
        search_diagnostics["search_controller"] = {
            **dict(search_diagnostics.get("search_controller") or {}),
            **dict(lab_payload["summary"]["search_controller"]),
        }
        lab_payload["summary"]["search_diagnostics"] = search_diagnostics
        lab_payload["summary"]["store_maintenance"] = {
            "history_counts": history_counts,
            "prune_summary": prune_summary,
            "prune_buffer_runs": prune_buffer_runs,
        }
        lab_payload["summary"]["runtime_durations_ms"] = dict(runtime_durations_ms)
        artifact_dir = ensure_dir(paths.artifacts_dir / f"{inputs.as_of_ms}_{run_key}")
        lab_artifact = artifact_dir / "latest_lab.json"
        sleeves_artifact = artifact_dir / "latest_sleeves.json"
        metrics_artifact = artifact_dir / "latest_metrics.json"
        events_artifact = artifact_dir / "event_observations.json"
        eval_artifact = artifact_dir / "policy_evaluations.json"
        stage_started = time.time()
        store.update_lab_run_summary(run_key, lab_payload["summary"], latest_json_path=str(lab_artifact))
        published_payload = published_lab_snapshot(lab_payload, config)
        metrics = lab_metrics_snapshot(lab_payload)
        atomic_write_json(lab_artifact, lab_payload)
        atomic_write_json(sleeves_artifact, _sleeves_payload(lab_payload))
        atomic_write_json(metrics_artifact, metrics)
        _write_study_archive(
            config=config,
            paths=paths,
            lab_payload=lab_payload,
            latest_research=latest_research,
            prior_states=prior_states,
            mode=mode,
        )
        if _should_persist_raw(config, mode=mode, artifact="events"):
            atomic_write_json(events_artifact, {"generated_at_utc": utc_timestamp(), "events": events_to_rows(events)})
        if _should_persist_raw(config, mode=mode, artifact="evaluations"):
            atomic_write_json(eval_artifact, {"generated_at_utc": utc_timestamp(), "evaluations": evaluations_to_rows(evaluations)})
        health = _health_payload(config=config, latest_payload=published_payload, metrics=metrics, issues=list(inputs.issues))
        _write_control_plane_payloads(
            paths,
            published_payload=published_payload,
            latest_research_payload=latest_research,
            sleeves_payload=_sleeves_payload(published_payload),
            metrics_payload=metrics,
            health_payload=health,
        )
        _prune_artifacts(config, paths)
        runtime_durations_ms["publish_and_artifacts"] = int((time.time() - stage_started) * 1000)
        runtime_durations_ms["run_once_total"] = int((time.time() - run_started) * 1000)
        lab_payload["summary"]["runtime_durations_ms"] = dict(runtime_durations_ms)
        logger.info(
            "alpha lab run complete as_of=%s trials=%s sleeves=%s promoted=%s attention=%s validation=%s durations_ms=%s",
            inputs.as_of_utc,
            len(trials),
            len(sleeves),
            len([row for row in sleeves if row.promotion_state == "promoted"]),
            len(attention),
            lab_payload.get("validation_state"),
            runtime_durations_ms,
        )
        return published_payload
    finally:
        store.close()


def backfill_eval(config: AlphaLabConfig, *, hours: int) -> dict[str, Any]:
    as_of_ms = int(datetime.now(timezone.utc).timestamp() * 1000) - (max(1, int(hours)) * 3_600_000)
    return run_once(config, as_of_ms=as_of_ms, mode=f"backfill_{int(hours)}h")


def daemon(config: AlphaLabConfig, *, max_runtime_seconds: int | None = None) -> None:
    paths = runtime_paths(config)
    logger = configure_logging(paths.log_path)
    bootstrap_health = _health_payload(
        config=config,
        latest_payload=load_latest_lab(paths),
        metrics=_load_latest_metrics(paths),
        issues=[],
        include_staleness=False,
    )
    bootstrap_health["state"] = "bootstrapping"
    _write_health(paths, bootstrap_health)
    logger.info("alpha lab daemon bootstrapping root=%s runtime=%s", config.root, paths.state_db.parent)
    deadline = None if max_runtime_seconds is None else (time.time() + max_runtime_seconds)
    poll_sec = max(1, int(config.polling.get("poll_sec", 300)))
    heartbeat_sec = max(5, min(30, max(1, poll_sec // 10)))
    while deadline is None or time.time() < deadline:
        started = time.time()
        started_at_utc = utc_timestamp()
        result: dict[str, Any] = {}

        def target() -> None:
            try:
                result["payload"] = run_once(config, mode="daemon")
            except BaseException as exc:  # noqa: BLE001
                result["exc"] = exc

        worker = threading.Thread(target=target, name="alpha-lab-daemon-cycle", daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                running_health = _health_payload(
                    config=config,
                    latest_payload=load_latest_lab(paths),
                    metrics=_load_latest_metrics(paths),
                    issues=[],
                    include_staleness=False,
                )
                running_health["state"] = "running"
                running_health["last_cycle_started_at_utc"] = started_at_utc
                _write_health(paths, running_health)
                worker.join(timeout=float(heartbeat_sec))
            worker.join()
            if "exc" in result:
                raise result["exc"]
        except Exception as exc:  # noqa: BLE001
            _write_failure_health(config=config, paths=paths, error=exc, logger=logger)
        sleep_sec = max(1, poll_sec - int(time.time() - started))
        time.sleep(sleep_sec)


def load_latest_lab(paths: RuntimePaths) -> dict[str, Any] | None:
    if not paths.latest_lab_json.exists():
        return None
    payload = load_json(paths.latest_lab_json)
    return payload if isinstance(payload, dict) else None
