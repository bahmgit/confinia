from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .config import AlphaLabConfig, canonical_trigger_state
from .contracts import (
    DataManifest,
    DiscoveryLedgerEntry,
    PolicyEvaluation,
    PolicyInputSet,
    StrategyCandidate,
    Sleeve,
    TrialPackage,
)
from .util import canonical_json, sha256_file, sha256_text, stable_key, utc_timestamp


_EXECUTION_SEMANTICS_VERSION = "event-conditioned.bar-event.v1"
_EVALUATION_PLAN_ID = "event-conditioned.det-replay.v1"
_MECHANISM = "event_conditioned_policy"
_PROGRAM_CONTRACT_VERSION = "alpha_lab.program_contract.v1"
_DEPLOYMENT_PROGRAM_VERSION = "alpha_lab.deployment_program.v1"
_SUPERVISION_PROGRAM_VERSION = "alpha_lab.supervision_program.v1"


def _mechanism(config: AlphaLabConfig) -> str:
    del config
    return _MECHANISM


def _execution_semantics_version(config: AlphaLabConfig) -> str:
    del config
    return _EXECUTION_SEMANTICS_VERSION


def _evaluation_plan_id(config: AlphaLabConfig) -> str:
    del config
    return _EVALUATION_PLAN_ID


def _content_hash_rows(rows: Sequence[Any]) -> str:
    return sha256_text(canonical_json([asdict(row) if hasattr(row, "__dataclass_fields__") else row for row in rows]))


def _content_hash_mapping(value: dict[str, Any]) -> str:
    return sha256_text(canonical_json(value))


def _state_dependencies_from_fields(fields: Sequence[str]) -> dict[str, Any]:
    required = {"market_events", "event_registry", "feature_tape"}
    optional = {"options_state", "macro_state"}
    for field in fields:
        normalized = str(field).strip().lower()
        if not normalized:
            continue
        if normalized.startswith("macro_"):
            required.add("macro_state")
            optional.discard("macro_state")
        elif normalized.startswith("near_") or "options" in normalized or "skew" in normalized or "rr_" in normalized:
            required.add("options_state")
            optional.discard("options_state")
    return {
        "required": sorted(required),
        "optional": sorted(optional),
    }


def _field_families(fields: Sequence[str]) -> dict[str, bool]:
    normalized = [str(field).strip().lower() for field in fields if str(field).strip()]
    return {
        "uses_macro": any(field.startswith("macro_") for field in normalized),
        "uses_options": any(field.startswith("near_") or "options" in field or "skew" in field or "rr_" in field for field in normalized),
        "uses_vol": any("vol" in field for field in normalized),
        "uses_flow": any("flow" in field or "imbalance" in field or "queue_" in field or "depth_" in field for field in normalized),
    }


def _domain_labels(config: AlphaLabConfig) -> dict[str, str]:
    domain = dict(config.domain or {})
    asset_label = str(domain.get("asset_label") or config.data.get("symbol") or "PRIMARY").strip() or "PRIMARY"
    asset_code = str(domain.get("asset_code") or asset_label).strip().upper() or "PRIMARY"
    return {
        "asset_label": asset_label,
        "asset_code": asset_code,
        "asset_scope": str(domain.get("asset_scope") or "primary_asset").strip() or "primary_asset",
        "perp_label": str(domain.get("perp_label") or "primary_perp").strip() or "primary_perp",
        "options_label": str(domain.get("options_label") or "primary_options").strip() or "primary_options",
        "put_structure_label": str(domain.get("put_structure_label") or "primary_put_structure").strip() or "primary_put_structure",
        "call_structure_label": str(domain.get("call_structure_label") or "primary_call_structure").strip() or "primary_call_structure",
    }


def _instrument_expression(row: dict[str, Any], predicate_fields: Sequence[str], config: AlphaLabConfig) -> dict[str, Any]:
    domain = _domain_labels(config)
    families = _field_families(predicate_fields)
    side = str(row.get("side") or "").strip().lower()
    stop_distance_pct = float(row.get("stop_distance_pct") or 0.0)
    tail_10_bps = float(row.get("tail_10_bps") or 0.0)
    high_tail_risk = tail_10_bps <= -20.0 or stop_distance_pct >= 3.0
    hedge_overlay = "none"
    optional_instruments = [domain["perp_label"]]
    if side == "long" and (families["uses_options"] or families["uses_macro"] or high_tail_risk):
        hedge_overlay = "protective_put_or_put_spread"
        optional_instruments.append(domain["put_structure_label"])
    elif side == "short" and (families["uses_options"] or families["uses_macro"] or high_tail_risk):
        hedge_overlay = "protective_call_or_call_spread"
        optional_instruments.append(domain["call_structure_label"])
    if families["uses_vol"] or high_tail_risk:
        expression_style = "vol_scaled_conditional"
        delta_mode = "reduced_delta"
    else:
        expression_style = "directional_conditional"
        delta_mode = "full_delta"
    return {
        "asset_scope": domain["asset_scope"],
        "primary_instrument": domain["perp_label"],
        "optional_instruments": optional_instruments,
        "expression_style": expression_style,
        "delta_mode": delta_mode,
        "hedge_overlay": hedge_overlay,
        "options_context_required": families["uses_options"],
        "macro_context_required": families["uses_macro"],
    }


def _program_signature(payload: dict[str, Any]) -> str:
    return sha256_text(canonical_json(payload))


def _rule_side(row: dict[str, Any]) -> str:
    explicit = str(row.get("side") or "").strip().lower()
    if explicit in {"long", "short"}:
        return explicit
    return "long" if str(row.get("approach_side") or "").strip().lower() == "from_above" else "short"


def _strategy_program(row: dict[str, Any], predicate_fields: Sequence[str], config: AlphaLabConfig) -> dict[str, Any]:
    domain = _domain_labels(config)
    return {
        "program_type": "event_conditioned_rule_v1",
        "mechanism": _mechanism(config),
        "anchor": {
            "event": "event_trigger",
            "touch_kind": "first_touch",
            "indicator_type": row.get("indicator_type"),
            "timeframe": row.get("timeframe"),
            "approach_side": row.get("approach_side"),
        },
        "predicate_program": dict(row.get("predicate") or {}),
        "predicate_fields": list(predicate_fields),
        "instrument_scope": {
            "asset_scope": domain["asset_scope"],
            "primary_instrument": domain["perp_label"],
            "optional_instruments": [domain["put_structure_label"], domain["call_structure_label"]],
        },
        "expression_program": {
            "entry_mode": "conditional_entry",
            "side": _rule_side(row),
            "stop_distance_pct": row.get("stop_distance_pct"),
            "holding_hours": row.get("holding_hours"),
        },
    }


def _execution_program(predicate_fields: Sequence[str]) -> dict[str, Any]:
    return {
        "program_type": "deterministic_replay_executor_v1",
        "runtime": "deterministic_replay",
        "fidelity": "bar_event_replay",
        "bar_ms": 60_000,
        "entry_timing": "post_touch_next_bar",
        "required_state": _state_dependencies_from_fields(predicate_fields),
        "required_predicate_fields": list(predicate_fields),
    }


def _verification_program(config: AlphaLabConfig) -> dict[str, Any]:
    return {
        "program_type": "candidate_verifier_v1",
        "truth_arbiter": "deterministic_replay",
        "promotion_policy": {
            "min_events_per_family": int(config.policy["min_events_per_family"]),
            "min_expectancy_bps": float(config.policy["min_expectancy_bps"]),
            "challenger_min_events": int(config.evaluation["challenger_min_events"]),
            "promoted_min_events": int(config.evaluation["promoted_min_events"]),
            "challenger_significance_threshold": float(config.evaluation["challenger_significance_threshold"]),
            "promoted_significance_threshold": float(config.evaluation["promoted_significance_threshold"]),
        },
        "stability_policy": {
            "recent_weight": float(config.evaluation["recent_weight"]),
            "drift_penalty_ratio": float(config.evaluation["drift_penalty_ratio"]),
            "min_events_per_predicate": int(config.predicate_search["min_events_per_predicate"]),
            "min_support_ratio": float(config.predicate_search["min_support_ratio"]),
            "min_edge_lift_bps": float(config.predicate_search["min_edge_lift_bps"]),
            "min_pairwise_lift_bps": float(config.predicate_search["min_pairwise_lift_bps"]),
            "search_budget_trial_threshold": int(config.evaluation["search_budget_trial_threshold"]),
        },
    }


def _deployment_program(
    *,
    candidate: StrategyCandidate,
    promotion_state: str,
    base_weight: float,
    max_weight: float,
) -> dict[str, Any]:
    instrument_expression = dict(candidate.instrument_expression or {})
    allowed_actions = ["monitor"]
    if promotion_state in {"shadow", "challenger", "promoted"}:
        allowed_actions.append("reweight")
    if promotion_state in {"challenger", "promoted"}:
        allowed_actions.append("trim_inventory")
    if promotion_state == "promoted":
        allowed_actions.append("sponsor_add")
    if str(instrument_expression.get("hedge_overlay") or "none") != "none":
        allowed_actions.append("overlay_hedge")
    return {
        "program_type": _DEPLOYMENT_PROGRAM_VERSION,
        "candidate_program_bundle_signature": ((candidate.program_contract.get("signatures") or {}).get("bundle")),
        "promotion_state": promotion_state,
        "recommended_side": candidate.expression.get("side"),
        "weight_policy": {
            "base_weight": round(float(base_weight), 6),
            "max_weight": round(float(max_weight), 6),
        },
        "allowed_actions": allowed_actions,
        "review_triggers": ["promotion_change", "drift_change", "proximity_change", "regime_change"],
        "instrument_program": {
            key: instrument_expression.get(key)
            for key in ("primary_instrument", "expression_style", "delta_mode", "hedge_overlay")
            if instrument_expression.get(key) is not None
        },
    }


def _time_range(inputs: PolicyInputSet) -> dict[str, int | None]:
    starts: list[int] = []
    ends: list[int] = []
    if inputs.event_bars:
        starts.append(min(int(row.bucket_ms) for row in inputs.event_bars))
        ends.append(max(int(row.bucket_ms) for row in inputs.event_bars))
    if inputs.feature_rows:
        feature_times = [
            int(row.get("timestamp_ms") or 0)
            for row in inputs.feature_rows
            if int(row.get("timestamp_ms") or 0) > 0
        ]
        if feature_times:
            starts.append(min(feature_times))
            ends.append(max(feature_times))
    return {
        "start_ms": min(starts) if starts else None,
        "end_ms": max(ends) if ends else None,
    }


def _config_hash(config: AlphaLabConfig) -> str:
    basis = {
        "data": config.data,
        "event_bars": config.event_bars,
        "features": config.features,
        "policy": config.policy,
        "evaluation": config.evaluation,
        "search_controller": config.search_controller,
        "experiment": config.experiment,
    }
    import json

    return sha256_text(json.dumps(basis, sort_keys=True, default=str))


def _code_hash() -> str:
    files = [
        Path(__file__).resolve(),
        Path(__file__).resolve().parent / "candidate_engine.py",
        Path(__file__).resolve().parent / "features.py",
        Path(__file__).resolve().parent / "contracts.py",
        Path(__file__).resolve().parent / "sequence_model.py",
    ]
    return sha256_text("|".join(sha256_file(path) for path in files))


def build_manifest(inputs: PolicyInputSet, config: AlphaLabConfig) -> DataManifest:
    time_range = _time_range(inputs)
    content_hashes = {
        "event_bars_hash": _content_hash_rows(inputs.event_bars),
        "touched_levels_hash": _content_hash_rows(inputs.touched_levels),
        "active_levels_hash": _content_hash_rows(inputs.active_levels),
        "feature_rows_hash": _content_hash_rows(inputs.feature_rows),
        "current_feature_snapshot_hash": _content_hash_mapping(inputs.current_feature_snapshot),
        "data_quality_snapshot_hash": _content_hash_mapping(inputs.data_quality_snapshot),
    }
    sequence_model_signature = str(inputs.data_quality_snapshot.get("sequence_model_signature") or "").strip()
    if sequence_model_signature:
        content_hashes["sequence_model_signature"] = sequence_model_signature
    sources = {
        "exchange": str(config.data.get("exchange", "position_backend")),
        "symbol": str(config.data.get("symbol", "PRIMARY-USD")),
        "domain": _domain_labels(config),
        "event_basis": "touched_levels_and_trade_bars",
        "feature_basis": "indicator_feature_state_plus_options_macro_context",
        "sequence_model_enabled": bool(inputs.data_quality_snapshot.get("sequence_model_enabled")),
        "sequence_model_model_id": inputs.data_quality_snapshot.get("sequence_model_model_id"),
        "content_hashes": content_hashes,
    }
    coverage = {
        "event_bar_count": len(inputs.event_bars),
        "touched_level_count": len(inputs.touched_levels),
        "active_level_count": len(inputs.active_levels),
        "feature_row_count": len(inputs.feature_rows),
    }
    freshness = {
        "as_of_ms": inputs.as_of_ms,
        "issue_count": len(inputs.issues),
        "data_confidence_score": inputs.data_quality_snapshot.get("data_confidence_score"),
    }
    hashes = {
        "config_hash": _config_hash(config),
        "input_shape_hash": sha256_text(
            f"{inputs.as_of_ms}|{coverage['event_bar_count']}|{coverage['touched_level_count']}|"
            f"{coverage['active_level_count']}|{coverage['feature_row_count']}"
        ),
        "code_hash": _code_hash(),
        **content_hashes,
        "source_snapshot_hash": sha256_text(canonical_json(content_hashes)),
    }
    manifest_id = stable_key("manifest", inputs.as_of_ms, hashes["config_hash"], hashes["input_shape_hash"])
    return DataManifest(
        manifest_id=manifest_id,
        as_of_ms=inputs.as_of_ms,
        as_of_utc=inputs.as_of_utc,
        time_range=time_range,
        sources=sources,
        hashes=hashes,
        coverage=coverage,
        freshness=freshness,
        integrity_status="ok" if not inputs.issues else "degraded",
    )


def candidate_from_family(row: dict[str, Any], *, config: AlphaLabConfig) -> StrategyCandidate:
    family_id = str(row.get("family_stream_id") or row.get("family_key") or "")
    candidate_id = str(row.get("candidate_key") or row.get("family_key") or stable_key("candidate", _MECHANISM, family_id))
    predicate_fields = [str(field) for field in list(row.get("predicate_fields") or []) if str(field).strip()]
    side = _rule_side(row)
    expression = {
        "mechanism": _mechanism(config),
        "entry_source": "event_trigger",
        "entry_mode": "conditional_entry",
        "indicator_type": row.get("indicator_type"),
        "timeframe": row.get("timeframe"),
        "approach_side": row.get("approach_side"),
        "side": side,
        "stop_distance_pct": row.get("stop_distance_pct"),
        "holding_hours": row.get("holding_hours"),
        "predicate": dict(row.get("predicate") or {}),
        "predicate_summary": row.get("predicate_summary"),
        "predicate_fields": predicate_fields,
    }
    instrument_expression = _instrument_expression(row, predicate_fields, config)
    strategy_program = _strategy_program(row, predicate_fields, config)
    execution_program = _execution_program(predicate_fields)
    verifier_program = _verification_program(config)
    signatures = {
        "planner_program": _program_signature(strategy_program),
        "executor_program": _program_signature(execution_program),
        "verifier_program": _program_signature(verifier_program),
    }
    program_contract = {
        "version": _PROGRAM_CONTRACT_VERSION,
        "planner_output": strategy_program,
        "executor_input": execution_program,
        "verifier_input": verifier_program,
        "signatures": {
            **signatures,
            "bundle": _program_signature(
                {
                    "planner_output": strategy_program,
                    "executor_input": execution_program,
                    "verifier_input": verifier_program,
                }
            ),
        },
    }
    return StrategyCandidate(
        candidate_id=candidate_id,
        family_id=family_id,
        parent_id=None,
        generator="continuous_alpha_lab",
        mechanism=_MECHANISM,
        expression=expression,
        instrument_expression=instrument_expression,
        state_dependencies=_state_dependencies_from_fields(predicate_fields),
        execution_assumptions={
            "fidelity": "bar_event_replay",
            "bar_ms": 60_000,
            "entry_timing": "post_touch_next_bar",
        },
        program_contract=program_contract,
        search_context={
            "candidate_key": row.get("candidate_key"),
            "family_stream_id": row.get("family_stream_id"),
            "status": row.get("status"),
            "significance_score": row.get("significance_score"),
            "event_count": row.get("event_count"),
            "expectancy_bps": row.get("expectancy_bps"),
            "recent_expectancy_bps": row.get("recent_expectancy_bps"),
            "tail_10_bps": row.get("tail_10_bps"),
            "win_rate": row.get("win_rate"),
            "recent_win_rate": row.get("recent_win_rate"),
            "drift_status": row.get("drift_status"),
            "predicate_summary": row.get("predicate_summary"),
            "predicate_clause_count": row.get("predicate_clause_count"),
            "predicate_fields": predicate_fields,
            "support_ratio": row.get("support_ratio"),
            "edge_lift_bps": row.get("edge_lift_bps"),
            "recent_lift_bps": row.get("recent_lift_bps"),
            "search_depth": row.get("search_depth"),
            "search_pressure_score": row.get("search_pressure_score"),
            "search_iteration": row.get("search_iteration"),
            "search_parent_candidate_key": row.get("search_parent_candidate_key"),
            "search_node_key": row.get("search_node_key"),
            "historical_reward_mean": row.get("historical_reward_mean"),
            "historical_visit_count": row.get("historical_visit_count"),
            "best_historical_reward": row.get("best_historical_reward"),
            "judge_prior_score": row.get("judge_prior_score"),
            "judge_depth_score": row.get("judge_depth_score"),
            "judge_field_score": row.get("judge_field_score"),
            "judge_clause_score": row.get("judge_clause_score"),
            "exploration_bonus": row.get("exploration_bonus"),
            "controller_score": row.get("controller_score"),
            "instrument_expression": instrument_expression,
            "planner_program_signature": signatures["planner_program"],
            "executor_program_signature": signatures["executor_program"],
            "verifier_program_signature": signatures["verifier_program"],
            "program_bundle_signature": (program_contract.get("signatures") or {}).get("bundle"),
        },
    )


def build_candidates(family_summary: dict[str, Any], *, config: AlphaLabConfig) -> list[StrategyCandidate]:
    return [candidate_from_family(row, config=config) for row in family_summary.get("candidate_families", []) or []]


def build_trials(
    *,
    candidates: Sequence[StrategyCandidate],
    family_summary: dict[str, Any],
    manifest: DataManifest,
) -> list[TrialPackage]:
    by_family = {
        str(row.get("candidate_key") or row.get("family_key") or ""): row
        for row in family_summary.get("candidate_families", []) or []
        if str(row.get("candidate_key") or row.get("family_key") or "").strip()
    }
    created_at = utc_timestamp()
    out: list[TrialPackage] = []
    for candidate in candidates:
        family_row = by_family.get(candidate.candidate_id)
        if family_row is None:
            continue
        trial_id = stable_key("trial", candidate.candidate_id, manifest.manifest_id, _EVALUATION_PLAN_ID)
        out.append(
            TrialPackage(
                trial_id=trial_id,
                candidate_id=candidate.candidate_id,
                manifest_id=manifest.manifest_id,
                evaluation_plan_id=_EVALUATION_PLAN_ID,
                execution_semantics_version=_EXECUTION_SEMANTICS_VERSION,
                config_hash=manifest.hashes["config_hash"],
                code_hash=manifest.hashes["code_hash"],
                seed=f"{manifest.as_of_ms}",
                created_at=created_at,
                verification_contract={
                    "verification_mode": "deterministic_backtest_verifier",
                    "program_bundle_signature": ((candidate.program_contract.get("signatures") or {}).get("bundle")),
                    "planner_program_signature": ((candidate.program_contract.get("signatures") or {}).get("planner_program")),
                    "executor_program_signature": ((candidate.program_contract.get("signatures") or {}).get("executor_program")),
                    "verifier_program_signature": ((candidate.program_contract.get("signatures") or {}).get("verifier_program")),
                    "verifier_input": dict(candidate.program_contract.get("verifier_input") or {}),
                },
                score_summary={
                    "status": family_row.get("status"),
                    "event_count": family_row.get("event_count"),
                    "expectancy_bps": family_row.get("expectancy_bps"),
                    "recent_expectancy_bps": family_row.get("recent_expectancy_bps"),
                    "win_rate": family_row.get("win_rate"),
                    "tail_10_bps": family_row.get("tail_10_bps"),
                    "significance_score": family_row.get("significance_score"),
                    "drift_status": family_row.get("drift_status"),
                    "predicate_summary": family_row.get("predicate_summary"),
                    "edge_lift_bps": family_row.get("edge_lift_bps"),
                    "judge_prior_score": family_row.get("judge_prior_score"),
                    "controller_score": family_row.get("controller_score"),
                },
            )
        )
    return out


def _promotion_state(row: dict[str, Any], config: AlphaLabConfig) -> str:
    min_events = max(1, int(config.policy["min_events_per_family"]))
    challenger_events = max(min_events, int(config.evaluation["challenger_min_events"]))
    promoted_events = max(challenger_events * 2, int(config.evaluation["promoted_min_events"]))
    challenger_score = float(config.evaluation["challenger_significance_threshold"])
    promoted_score = float(config.evaluation["promoted_significance_threshold"])
    event_count = int(row.get("event_count") or 0)
    significance = float(row.get("significance_score") or 0.0)
    expectancy = float(row.get("expectancy_bps") or 0.0)
    recent_expectancy = float(row.get("recent_expectancy_bps") or 0.0)
    drift_status = str(row.get("drift_status") or "stable")
    status = str(row.get("status") or "ignore")
    if drift_status == "broken" or (event_count >= challenger_events and recent_expectancy < 0.0):
        return "retired"
    if (
        status == "ready"
        and event_count >= promoted_events
        and significance >= promoted_score
        and expectancy > 0.0
        and recent_expectancy > 0.0
        and drift_status == "stable"
    ):
        return "promoted"
    if status == "ready" and event_count >= challenger_events and significance >= challenger_score and expectancy > 0.0:
        return "challenger"
    if status in {"ready", "monitor"} and expectancy > 0.0:
        return "shadow"
    return "research"


def build_sleeves(
    *,
    candidates: Sequence[StrategyCandidate],
    family_summary: dict[str, Any],
    config: AlphaLabConfig,
) -> list[Sleeve]:
    by_family = {
        str(row.get("candidate_key") or row.get("family_key") or ""): row
        for row in family_summary.get("candidate_families", []) or []
        if str(row.get("candidate_key") or row.get("family_key") or "").strip()
    }
    out: list[Sleeve] = []
    for candidate in candidates:
        family_row = by_family.get(candidate.candidate_id)
        if family_row is None:
            continue
        promotion_state = _promotion_state(family_row, config)
        sleeve_id = stable_key("sleeve", candidate.candidate_id)
        judge_prior_score = float(family_row.get("judge_prior_score") or 0.0)
        historical_reward_mean = float(family_row.get("historical_reward_mean") or 0.0)
        controller_score = float(family_row.get("controller_score") or 0.0)
        base_weight = 1.0 if promotion_state == "promoted" else (0.65 if promotion_state == "challenger" else 0.35)
        max_weight = 1.0 if promotion_state == "promoted" else (0.75 if promotion_state == "challenger" else 0.35)
        weight_bias = max(0.75, min(1.2, 1.0 + (0.08 * judge_prior_score) + (0.06 * historical_reward_mean)))
        out.append(
            Sleeve(
                sleeve_id=sleeve_id,
                candidate_id=candidate.candidate_id,
                promotion_state=promotion_state,
                mechanism=_MECHANISM,
                active_expression=candidate.expression,
                risk_envelope={
                    "tail_10_bps": family_row.get("tail_10_bps"),
                    "stop_distance_pct": family_row.get("stop_distance_pct"),
                    "holding_hours": family_row.get("holding_hours"),
                    "drift_status": family_row.get("drift_status"),
                    "predicate_clause_count": family_row.get("predicate_clause_count"),
                    "support_ratio": family_row.get("support_ratio"),
                    "base_weight": round(base_weight * weight_bias, 6),
                    "max_weight": round(max_weight * weight_bias, 6),
                    "hedge_bias": candidate.instrument_expression.get("hedge_overlay"),
                    "judge_prior_score": judge_prior_score,
                    "historical_reward_mean": historical_reward_mean,
                    "controller_score": controller_score,
                },
                instrument_expression=candidate.instrument_expression,
                deployment_program=_deployment_program(
                    candidate=candidate,
                    promotion_state=promotion_state,
                    base_weight=base_weight * weight_bias,
                    max_weight=max_weight * weight_bias,
                ),
                verification_program=dict(candidate.program_contract.get("verifier_input") or {}),
                monitoring_contract={
                    "significance_score": family_row.get("significance_score"),
                    "recent_expectancy_bps": family_row.get("recent_expectancy_bps"),
                    "drift_status": family_row.get("drift_status"),
                    "predicate_summary": family_row.get("predicate_summary"),
                    "edge_lift_bps": family_row.get("edge_lift_bps"),
                    "judge_prior_score": judge_prior_score,
                    "historical_reward_mean": historical_reward_mean,
                    "historical_visit_count": family_row.get("historical_visit_count"),
                    "controller_score": controller_score,
                    "review_triggers": ["proximity_change", "drift_change", "promotion_change"],
                },
            )
        )
    return out


def build_attention(
    live_registry: Sequence[dict[str, Any]],
    *,
    candidates: Sequence[StrategyCandidate],
    sleeves: Sequence[Sleeve],
) -> list[dict[str, Any]]:
    candidate_lookup = {candidate.candidate_id: candidate for candidate in candidates}
    candidate_to_sleeve = {sleeve.candidate_id: sleeve for sleeve in sleeves}
    rows: list[dict[str, Any]] = []
    for item in live_registry:
        candidate_id = str(item.get("candidate_key") or "").strip()
        if not candidate_id:
            continue
        candidate = candidate_lookup.get(candidate_id)
        if candidate is None:
            continue
        sleeve = candidate_to_sleeve.get(candidate.candidate_id)
        promotion_state = None if sleeve is None else sleeve.promotion_state
        rows.append(
            {
                "attention_key": stable_key("attention", item.get("registry_key"), candidate.candidate_id),
                "registry_key": item.get("registry_key"),
                "candidate_id": candidate.candidate_id,
                "sleeve_id": None if sleeve is None else sleeve.sleeve_id,
                "promotion_state": promotion_state,
                "level_id": item.get("level_id"),
                "indicator_type": item.get("indicator_type"),
                "timeframe": item.get("timeframe"),
                "price": item.get("price"),
                "approach_side": item.get("approach_side"),
                "recommended_side": item.get("recommended_side"),
                "trigger_state": item.get("trigger_state"),
                "significance_band": item.get("significance_band"),
                "significance_score": item.get("significance_score"),
                "proximity_bps": item.get("proximity_bps"),
                "signed_distance_bps": item.get("signed_distance_bps"),
                "predicate_summary": item.get("predicate_summary"),
                "operative_label": item.get("operative_label"),
                "judge_prior_score": item.get("judge_prior_score"),
                "historical_reward_mean": item.get("historical_reward_mean"),
                "historical_visit_count": item.get("historical_visit_count"),
                "controller_score": item.get("controller_score"),
                "rationale": item.get("rationale"),
            }
        )
    rows.sort(
        key=lambda row: (
            {"promoted": 0, "challenger": 1, "shadow": 2, "research": 3, "retired": 4}.get(str(row.get("promotion_state")), 5),
            {"trigger": 0, "trigger": 0, "setup": 1, "setup": 1, "monitor": 2}.get(str(row.get("trigger_state")), 3),
            abs(float(row.get("proximity_bps") or 0.0)),
            -float(row.get("significance_score") or 0.0),
            -float(row.get("controller_score") or 0.0),
        )
    )
    return rows


def _candidate_payload(candidate: StrategyCandidate) -> dict[str, Any]:
    payload = asdict(candidate)
    search_context = dict(payload.get("search_context") or {})
    expression = dict(payload.get("expression") or {})
    instrument_expression = dict(payload.get("instrument_expression") or {})
    program_contract = dict(payload.get("program_contract") or {})
    return {
        **search_context,
        **payload,
        "indicator_type": expression.get("indicator_type"),
        "timeframe": expression.get("timeframe"),
        "approach_side": expression.get("approach_side"),
        "stop_distance_pct": expression.get("stop_distance_pct"),
        "holding_hours": expression.get("holding_hours"),
        "predicate": expression.get("predicate"),
        "predicate_summary": expression.get("predicate_summary"),
        "predicate_fields": expression.get("predicate_fields") or search_context.get("predicate_fields") or [],
        "instrument_expression": instrument_expression,
        "program_contract": program_contract,
        "program_signatures": dict(program_contract.get("signatures") or {}),
    }


def summarize_discovery_ledger(entries: Sequence[Any]) -> dict[str, Any]:
    if not entries:
        return {
            "family_count": 0,
            "trial_count": 0,
            "promotion_count": 0,
            "demotion_count": 0,
            "crowded_family_count": 0,
        }
    return {
        "family_count": len(entries),
        "trial_count": sum(int(getattr(row, "trial_count", (row or {}).get("trial_count", 0))) for row in entries),
        "promotion_count": sum(int(getattr(row, "promotion_count", (row or {}).get("promotion_count", 0))) for row in entries),
        "demotion_count": sum(int(getattr(row, "demotion_count", (row or {}).get("demotion_count", 0))) for row in entries),
        "crowded_family_count": sum(
            1
            for row in entries
            if str(
                (
                    getattr(row, "search_budget_state", None)
                    or (row or {}).get("search_budget_state", {})
                ).get("status")
                or ""
            )
            == "crowded"
        ),
    }


def _compact_payload_contract(
    *,
    mode: str,
    row_limits: dict[str, int],
    included_counts: dict[str, int],
    total_counts: dict[str, int],
) -> dict[str, Any]:
    return {
        "mode": mode,
        "counts_are_totals": True,
        "row_limits": row_limits,
        "included_counts": included_counts,
        "total_counts": total_counts,
    }


def lab_snapshot(
    *,
    config: AlphaLabConfig,
    inputs: PolicyInputSet,
    manifest: DataManifest,
    family_summary: dict[str, Any],
    candidates: Sequence[StrategyCandidate],
    trials: Sequence[TrialPackage],
    sleeves: Sequence[Sleeve],
    attention: Sequence[dict[str, Any]],
    discovery_ledger: Sequence[DiscoveryLedgerEntry],
    latest_research: dict[str, Any] | None = None,
    runtime_durations_ms: dict[str, int] | None = None,
) -> dict[str, Any]:
    sleeve_rows = [asdict(row) for row in sleeves]
    candidate_rows = [_candidate_payload(row) for row in candidates]
    trial_rows = [asdict(row) for row in trials]
    ledger_rows = [asdict(row) for row in discovery_ledger]
    promoted = [row for row in sleeve_rows if row.get("promotion_state") == "promoted"]
    challengers = [row for row in sleeve_rows if row.get("promotion_state") == "challenger"]
    focus = [row for row in attention if canonical_trigger_state(row.get("trigger_state")) in {"trigger", "setup"}]
    validation_state = "deployment_ready" if promoted else ("challenger_ready" if challengers else "calibrating")
    return {
        "generated_at_utc": utc_timestamp(),
        "lab_run_key": stable_key("lab_run", manifest.manifest_id, len(trials), len(attention)),
        "as_of_ms": inputs.as_of_ms,
        "as_of_utc": inputs.as_of_utc,
        "evidence_mode": "deterministic_alpha_lab",
        "actionability": "validated_sleeve_supervision",
        "validation_state": validation_state,
        "manifest": asdict(manifest),
        "evaluation_contract": {
            "mechanism": _mechanism(config),
            "evaluation_plan_id": _evaluation_plan_id(config),
            "execution_semantics_version": _execution_semantics_version(config),
            "program_boundary": {
                "planner": "typed_event_rule_program",
                "executor": "deterministic_replay_executor",
                "verifier": "promotion_and_drift_verifier",
                "deployment": _SUPERVISION_PROGRAM_VERSION,
            },
            "stop_distances_pct": [float(value) for value in config.policy["stop_distances_pct"]],
            "holding_hours": [int(value) for value in config.policy["holding_hours"]],
            "predicate_search": {
                "max_numeric_fields": int(config.predicate_search["max_numeric_fields"]),
                "max_pairwise_numeric_fields": int(config.predicate_search["max_pairwise_numeric_fields"]),
                "max_categorical_fields": int(config.predicate_search["max_categorical_fields"]),
                "max_clause_depth": int(config.predicate_search["max_clause_depth"]),
                "beam_width": int(config.predicate_search["beam_width"]),
                "max_expansions_per_depth": int(config.predicate_search["max_expansions_per_depth"]),
                "min_events_per_predicate": int(config.predicate_search["min_events_per_predicate"]),
                "min_support_ratio": float(config.predicate_search["min_support_ratio"]),
                "min_edge_lift_bps": float(config.predicate_search["min_edge_lift_bps"]),
                "min_pairwise_lift_bps": float(config.predicate_search["min_pairwise_lift_bps"]),
            },
            "search_controller": {
                "progressive_widening_base_children": int(config.search_controller["progressive_widening_base_children"]),
                "progressive_widening_growth": float(config.search_controller["progressive_widening_growth"]),
                "max_children_per_parent": int(config.search_controller["max_children_per_parent"]),
                "crowded_child_scale": float(config.search_controller["crowded_child_scale"]),
                "crowded_expansion_scale": float(config.search_controller["crowded_expansion_scale"]),
                "crowded_support_ratio_bump": float(config.search_controller["crowded_support_ratio_bump"]),
                "crowded_min_lift_bps_bump": float(config.search_controller["crowded_min_lift_bps_bump"]),
                "crowded_seed_penalty": float(config.search_controller["crowded_seed_penalty"]),
                "family_prior_weight": float(config.search_controller["family_prior_weight"]),
                "judge_weight": float(config.search_controller["judge_weight"]),
                "history_weight": float(config.search_controller["history_weight"]),
                "exploration_weight": float(config.search_controller["exploration_weight"]),
            },
        },
        "current_price": inputs.current_price,
        "issues": list(dict.fromkeys(inputs.issues)),
        "data_quality_snapshot": inputs.data_quality_snapshot,
        "current_context": inputs.current_feature_snapshot,
        "summary": {
            "validation_state": validation_state,
            "evaluated_event_count": family_summary.get("evaluated_event_count", 0),
            "evaluation_count": family_summary.get("evaluation_count", 0),
            "candidate_count": len(candidate_rows),
            "ready_candidate_count": family_summary.get("ready_family_count", 0),
            "trial_count": len(trial_rows),
            "sleeve_count": len(sleeve_rows),
            "promoted_sleeve_count": len(promoted),
            "challenger_sleeve_count": len(challengers),
            "attention_count": len(attention),
            "focus_count": len(focus),
            "rejected_candidate_count": len(family_summary.get("rejected_candidates", []) or []),
            "discovery": summarize_discovery_ledger(discovery_ledger),
            "search_diagnostics": family_summary.get("search_diagnostics") or {},
            "runtime_durations_ms": dict(runtime_durations_ms or {}),
        },
        "candidates": candidate_rows,
        "trials": trial_rows,
        "sleeves": sleeve_rows,
        "attention": list(attention),
        "focus": focus[: min(8, len(focus))],
        "rejected_candidates": list(family_summary.get("rejected_candidates") or [])[:12],
        "latest_research": latest_research,
        "discovery_ledger": ledger_rows,
    }


def lab_metrics_snapshot(lab_payload: dict[str, Any]) -> dict[str, Any]:
    summary = dict(lab_payload.get("summary") or {})
    sleeves = list(lab_payload.get("sleeves") or [])
    attention = list(lab_payload.get("attention") or [])
    promoted_sleeves = [row for row in sleeves if row.get("promotion_state") == "promoted"][:12]
    challenger_sleeves = [row for row in sleeves if row.get("promotion_state") == "challenger"][:12]
    compact_contract = _compact_payload_contract(
        mode="compact_metrics_snapshot",
        row_limits={"promoted_sleeves": 12, "challenger_sleeves": 12, "attention": 12},
        included_counts={
            "promoted_sleeves": len(promoted_sleeves),
            "challenger_sleeves": len(challenger_sleeves),
            "attention": min(12, len(attention)),
        },
        total_counts={
            "promoted_sleeves": int(summary.get("promoted_sleeve_count") or 0),
            "challenger_sleeves": int(summary.get("challenger_sleeve_count") or 0),
            "attention": int(summary.get("attention_count") or 0),
        },
    )
    return {
        "generated_at_utc": utc_timestamp(),
        "lab_run_key": lab_payload.get("lab_run_key"),
        "as_of_ms": lab_payload.get("as_of_ms"),
        "as_of_utc": lab_payload.get("as_of_utc"),
        "validation_state": lab_payload.get("validation_state"),
        "current_price": lab_payload.get("current_price"),
        "summary": summary,
        "payload_contract": compact_contract,
        "promoted_sleeves": promoted_sleeves,
        "challenger_sleeves": challenger_sleeves,
        "attention": attention[:12],
    }


def published_lab_snapshot(lab_payload: dict[str, Any], config: AlphaLabConfig) -> dict[str, Any]:
    output_cfg = config.output
    max_candidates = max(1, int(output_cfg.get("publish_max_candidates", 48)))
    max_attention = max(1, int(output_cfg.get("publish_max_attention", 24)))
    max_focus = max(1, int(output_cfg.get("publish_max_focus", 12)))
    max_sleeves = max(1, int(output_cfg.get("publish_max_sleeves", 64)))
    candidates = list(lab_payload.get("candidates") or [])[:max_candidates]
    rejected_candidates = list(lab_payload.get("rejected_candidates") or [])[: min(16, max_candidates)]
    attention = list(lab_payload.get("attention") or [])[:max_attention]
    focus = list(lab_payload.get("focus") or [])[:max_focus]
    sleeves = list(lab_payload.get("sleeves") or [])[:max_sleeves]
    summary = dict(lab_payload.get("summary") or {})
    published = {
        "generated_at_utc": lab_payload.get("generated_at_utc"),
        "lab_run_key": lab_payload.get("lab_run_key"),
        "as_of_ms": lab_payload.get("as_of_ms"),
        "as_of_utc": lab_payload.get("as_of_utc"),
        "evidence_mode": lab_payload.get("evidence_mode"),
        "actionability": lab_payload.get("actionability"),
        "validation_state": lab_payload.get("validation_state"),
        "manifest": lab_payload.get("manifest"),
        "evaluation_contract": lab_payload.get("evaluation_contract"),
        "current_price": lab_payload.get("current_price"),
        "issues": list(lab_payload.get("issues") or []),
        "data_quality_snapshot": lab_payload.get("data_quality_snapshot"),
        "current_context": lab_payload.get("current_context"),
        "summary": summary,
        "payload_contract": _compact_payload_contract(
            mode="compact_lab_snapshot",
            row_limits={
                "candidates": max_candidates,
                "rejected_candidates": min(16, max_candidates),
                "attention": max_attention,
                "focus": max_focus,
                "sleeves": max_sleeves,
            },
            included_counts={
                "candidates": len(candidates),
                "rejected_candidates": len(rejected_candidates),
                "attention": len(attention),
                "focus": len(focus),
                "sleeves": len(sleeves),
            },
            total_counts={
                "candidates": int(summary.get("candidate_count") or 0),
                "rejected_candidates": int(summary.get("rejected_candidate_count") or 0),
                "attention": int(summary.get("attention_count") or 0),
                "focus": int(summary.get("focus_count") or 0),
                "sleeves": int(summary.get("sleeve_count") or 0),
                "promoted_sleeves": int(summary.get("promoted_sleeve_count") or 0),
                "challenger_sleeves": int(summary.get("challenger_sleeve_count") or 0),
            },
        ),
        "latest_research": lab_payload.get("latest_research"),
        "candidates": candidates,
        "rejected_candidates": rejected_candidates,
        "attention": attention,
        "focus": focus,
        "sleeves": sleeves,
    }
    return published
