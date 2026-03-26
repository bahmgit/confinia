from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .domain_profile import domain_asset_code, packet_domain_pack


def _alpha_lab_context(packet: Dict[str, Any]) -> Dict[str, Any]:
    alpha_lab = (packet.get("alpha_lab_pack") or {}) if isinstance(packet, dict) else {}
    current_context = alpha_lab.get("current_context")
    return current_context if isinstance(current_context, dict) else {}


def _float_value(payload: Dict[str, Any], key: str) -> float | None:
    candidate = payload.get(key)
    try:
        if candidate not in (None, ""):
            return float(candidate)
    except (TypeError, ValueError):
        return None
    return None


def _deployment_policy(packet: Dict[str, Any]) -> Dict[str, Any]:
    policy = (packet.get("deployment_policy_pack") or {}) if isinstance(packet, dict) else {}
    if not isinstance(policy, dict) or not policy:
        raise RuntimeError("packet missing deployment_policy_pack")
    return policy


def _deployment_book(packet: Dict[str, Any]) -> Dict[str, Any]:
    payload = (packet.get("deployment_book_pack") or {}) if isinstance(packet, dict) else {}
    return payload if isinstance(payload, dict) else {}


def _status_set(policy: Dict[str, Any], key: str) -> set[str]:
    return {
        str(item).strip().lower()
        for item in list(policy.get(key) or [])
        if str(item).strip()
    }


def _book_status_factor(policy: Dict[str, Any], status: str | None) -> float:
    mapping = dict(policy.get("book_status_factors") or {})
    return float(mapping.get(str(status or "").strip().lower(), 1.0))


def _active_book_stage(rows: Sequence[Dict[str, Any]]) -> str | None:
    statuses = {str(row.get("deployment_status") or "").strip().lower() for row in rows}
    if "active" in statuses:
        return "active"
    if "paper_risk" in statuses:
        return "paper_risk"
    if "shadow_active" in statuses:
        return "shadow_active"
    return None


def _near_term_expiry(packet: Dict[str, Any]) -> Dict[str, Any]:
    options_pack = (packet.get("options_surface_pack") or {}) if isinstance(packet, dict) else {}
    expiries = list(options_pack.get("expiries") or [])
    return expiries[0] if expiries else {}


def _existing_net_delta(packet: Dict[str, Any]) -> float:
    positions_pack = (packet.get("position_awareness_pack") or {}) if isinstance(packet, dict) else {}
    position_backend = (positions_pack.get("position_backend") or {}) if isinstance(positions_pack, dict) else {}
    for candidate in (
        ((position_backend.get("exposure") or {}).get("netDelta")),
        ((position_backend.get("summary") or {}).get("net_delta")),
        ((positions_pack.get("aggregate") or {}).get("net_delta")),
    ):
        try:
            if candidate not in (None, ""):
                return float(candidate)
        except (TypeError, ValueError):
            continue
    return 0.0


def _position_size_active(value: Any) -> bool:
    if value in (None, "", False):
        return False
    try:
        return abs(float(value)) > 1e-12
    except (TypeError, ValueError):
        return str(value).strip() not in {"", "0", "0.0", "-0", "-0.0"}


def _primary_inventory_proven(packet: Dict[str, Any]) -> bool:
    asset_code = domain_asset_code(packet_domain_pack(packet))
    positions_pack = (packet.get("position_awareness_pack") or {}) if isinstance(packet, dict) else {}
    position_backend = (positions_pack.get("position_backend") or {}) if isinstance(positions_pack, dict) else {}
    summary = (position_backend.get("summary") or {}) if isinstance(position_backend, dict) else {}
    if summary.get("primary_inventory_proven") is not None:
        return bool(summary.get("primary_inventory_proven"))
    position = (position_backend.get("position") or {}) if isinstance(position_backend, dict) else {}
    asset_summary_position = summary.get("primary_position") or {}
    if isinstance(asset_summary_position, dict) and _position_size_active(asset_summary_position.get("size")):
        return True
    if str(position.get("coin") or "").strip().upper() == str(asset_code or "PRIMARY").upper() and _position_size_active(position.get("size")):
        return True
    return False


def _score_attention(row: Dict[str, Any], *, policy: Dict[str, Any]) -> float:
    promotion_state = str(row.get("promotion_state") or "research")
    trigger_state = str(row.get("trigger_state") or "monitor")
    significance_band = str(row.get("significance_band") or "monitor")
    state_factor = float((policy.get("attention_state_factors") or {}).get(promotion_state, 0.0))
    trigger_factor = float((policy.get("trigger_factors") or {}).get(trigger_state, 0.0))
    band_factor = float((policy.get("significance_band_factors") or {}).get(significance_band, 0.0))
    significance = max(0.0, float(row.get("significance_score") or 0.0))
    return state_factor * trigger_factor * band_factor * significance


def _classify_regime(packet: Dict[str, Any], *, policy: Dict[str, Any]) -> Dict[str, Any]:
    context = _alpha_lab_context(packet)
    flow = _float_value(context, "flow_context_score") or 0.0
    vol = _float_value(context, "vol_stress_score") or 0.0
    options = _float_value(context, "options_context_score") or 0.0
    macro = _float_value(context, "macro_context_score") or 0.0
    base_values = {
        "flow": flow,
        "vol": vol,
        "options": options,
        "macro": macro,
    }
    blended_values = dict(base_values)
    sequence_cfg = dict(policy.get("sequence_state_blend") or {})
    sequence_confidence = _float_value(context, "seq_model_confidence_score") or 0.0
    if bool(sequence_cfg.get("enabled", True)) and sequence_confidence >= float(sequence_cfg.get("minimum_confidence", 0.35)):
        flow_weight = float(sequence_cfg.get("flow_weight", 0.25))
        vol_weight = float(sequence_cfg.get("vol_weight", 0.25))
        options_weight = float(sequence_cfg.get("options_weight", 0.25))
        macro_weight = float(sequence_cfg.get("macro_weight", 0.20))
        range_weight = float(sequence_cfg.get("range_stress_weight", 0.20))
        blended_values["flow"] = ((1.0 - flow_weight) * flow) + (
            flow_weight * (_float_value(context, "seq_future_flow_context_score") or flow)
        )
        blended_values["vol"] = ((1.0 - vol_weight) * vol) + (
            vol_weight * (_float_value(context, "seq_future_vol_stress_score") or vol)
        )
        blended_values["options"] = ((1.0 - options_weight) * options) + (
            options_weight * (_float_value(context, "seq_future_options_context_score") or options)
        )
        blended_values["macro"] = ((1.0 - macro_weight) * macro) + (
            macro_weight * (_float_value(context, "seq_future_macro_context_score") or macro)
        )
        blended_values["vol"] = blended_values["vol"] + (
            range_weight * (_float_value(context, "seq_future_range_context_score") or 0.0)
        )
    flow = blended_values["flow"]
    vol = blended_values["vol"]
    options = blended_values["options"]
    macro = blended_values["macro"]
    thresholds = dict(policy.get("regime_thresholds") or {})
    if vol >= float(thresholds["stressed_vol"]) or macro <= float(thresholds["stressed_macro"]):
        name = "stressed"
    elif (
        flow >= float(thresholds["supportive_flow"])
        and macro >= float(thresholds["supportive_macro"])
        and vol <= float(thresholds["supportive_max_vol"])
    ):
        name = "supportive"
    elif options >= float(thresholds["fragile_options"]) or macro < float(thresholds["fragile_macro"]):
        name = "fragile"
    else:
        name = "neutral"
    return {
        "name": name,
        "flow_context_score": flow,
        "vol_stress_score": vol,
        "options_context_score": options,
        "macro_context_score": macro,
        "base_context": base_values,
        "sequence_state_blended": blended_values != base_values,
        "sequence_model_confidence_score": sequence_confidence,
    }


def _regime_alignment(*, regime: Dict[str, Any], row: Dict[str, Any], sleeve: Dict[str, Any] | None, policy: Dict[str, Any]) -> float:
    recommended_side = str(row.get("recommended_side") or "").strip().lower()
    promotion_state = str(row.get("promotion_state") or "").strip().lower()
    regime_name = str(regime.get("name") or "neutral")
    instrument_expression = dict((sleeve or {}).get("instrument_expression") or {})
    risk_envelope = dict((sleeve or {}).get("risk_envelope") or {})
    drift_status = str((sleeve or {}).get("monitoring_contract", {}).get("drift_status") or risk_envelope.get("drift_status") or "").strip().lower()
    alignment = dict(policy.get("alignment") or {})
    factor = 1.0
    if promotion_state == "promoted":
        factor *= float(alignment["promotion_promoted"])
    elif promotion_state == "challenger":
        factor *= float(alignment["promotion_challenger"])
    else:
        factor *= float(alignment["promotion_other"])
    if drift_status == "degrading":
        factor *= float(alignment["drift_degrading"])
    elif drift_status == "broken":
        factor *= float(alignment["drift_broken"])
    if regime_name == "stressed":
        factor *= float(alignment["stressed_short"] if recommended_side == "short" else alignment["stressed_long"])
    elif regime_name == "supportive":
        factor *= float(alignment["supportive_long"] if recommended_side == "long" else alignment["supportive_other"])
    elif regime_name == "fragile":
        factor *= float(alignment["fragile"])
    if str(instrument_expression.get("delta_mode") or "") == "reduced_delta" and regime_name in {"stressed", "fragile"}:
        factor *= float(alignment["reduced_delta_regime_bonus"])
    if str(instrument_expression.get("hedge_overlay") or "") != "none" and regime_name in {"stressed", "fragile"}:
        factor *= float(alignment["hedged_regime_bonus"])
    return max(0.0, factor)


def _judge_alignment(*, sleeve: Dict[str, Any] | None, policy: Dict[str, Any]) -> float:
    monitoring = dict((sleeve or {}).get("monitoring_contract") or {})
    risk_envelope = dict((sleeve or {}).get("risk_envelope") or {})
    judge_prior = float(monitoring.get("judge_prior_score") or risk_envelope.get("judge_prior_score") or 0.0)
    history_mean = float(monitoring.get("historical_reward_mean") or risk_envelope.get("historical_reward_mean") or 0.0)
    controller_score = float(monitoring.get("controller_score") or risk_envelope.get("controller_score") or 0.0)
    judge_cfg = dict(policy.get("judge_alignment") or {})
    factor = 1.0 + (float(judge_cfg["judge_prior_weight"]) * max(-1.0, min(1.0, judge_prior)))
    factor *= 1.0 + (float(judge_cfg["history_weight"]) * max(-1.0, min(1.0, history_mean)))
    factor *= 1.0 + (float(judge_cfg["controller_weight"]) * max(-1.0, min(1.0, controller_score)))
    return max(float(judge_cfg["minimum"]), min(float(judge_cfg["maximum"]), factor))


def _allowed_actions(
    *,
    gate: Dict[str, Any],
    row: Dict[str, Any],
    sleeve: Dict[str, Any] | None,
    regime: Dict[str, Any],
) -> List[str]:
    actions: List[str] = ["monitor"]
    promotion_state = str(row.get("promotion_state") or "").strip().lower()
    if promotion_state in {"promoted", "challenger"}:
        actions.append("reweight")
    if bool(gate.get("inventory_management_allowed")):
        actions.append("trim_inventory")
    if bool(gate.get("directional_routing_allowed")) and promotion_state == "promoted":
        actions.append("sponsor_add")
    instrument_expression = dict((sleeve or {}).get("instrument_expression") or {})
    if (
        str(instrument_expression.get("hedge_overlay") or "none") != "none"
        and str(regime.get("name") or "") in {"stressed", "fragile"}
    ):
        actions.append("overlay_hedge")
    return list(dict.fromkeys(actions))


def _supervisory_program(
    *,
    gate: Dict[str, Any],
    regime: Dict[str, Any],
    row: Dict[str, Any],
    sleeve: Dict[str, Any] | None,
    weight: float,
    target_delta_weight: float,
) -> Dict[str, Any]:
    sleeve_program = dict((sleeve or {}).get("deployment_program") or {})
    instrument_expression = dict((sleeve or {}).get("instrument_expression") or {})
    allowed_actions = _allowed_actions(gate=gate, row=row, sleeve=sleeve, regime=regime)
    return {
        "program_type": "desk_supervisory_program.v1",
        "candidate_program_bundle_signature": sleeve_program.get("candidate_program_bundle_signature"),
        "deployment_mode": "validated_sleeve_supervision",
        "regime": regime.get("name"),
        "allowed_actions": allowed_actions,
        "weight_target": round(float(weight), 6),
        "target_delta_weight": round(float(target_delta_weight), 6),
        "hedge_overlay": instrument_expression.get("hedge_overlay"),
        "review_triggers": list(
            dict.fromkeys(
                list(sleeve_program.get("review_triggers") or [])
                + list((gate.get("blocking_reasons") or [])[:4])
                + ["regime_change", "proximity_change"]
            )
        ),
    }


def _portfolio_program(
    *,
    deployment_mode: str,
    deployment_stage: str | None,
    regime: Dict[str, Any],
    active_sleeves: Sequence[Dict[str, Any]],
    gross_target: float,
    net_target: float,
    hedge_directive: str,
) -> Dict[str, Any]:
    return {
        "program_type": "portfolio_supervision_program.v1",
        "deployment_mode": deployment_mode,
        "deployment_stage": deployment_stage,
        "regime": regime.get("name"),
        "gross_target": round(float(gross_target), 6),
        "net_target": round(float(net_target), 6),
        "hedge_directive": hedge_directive,
        "active_sleeves": [
            {
                "sleeve_id": row.get("sleeve_id"),
                "weight": row.get("weight"),
                "target_delta_weight": row.get("target_delta_weight"),
                "allowed_actions": list(((row.get("supervisory_program") or {}).get("allowed_actions") or [])),
            }
            for row in active_sleeves
        ],
    }


def build_live_deployment_preview(packet: Dict[str, Any]) -> Dict[str, Any]:
    policy = _deployment_policy(packet)
    book_pack = _deployment_book(packet)
    alpha_lab = (packet.get("alpha_lab_pack") or {}) if isinstance(packet, dict) else {}
    gate = ((packet.get("freshness_and_lineage") or {}).get("primary_decision_gate") or {}) if isinstance(packet, dict) else {}
    positions = ((packet.get("position_awareness_pack") or {}).get("aggregate") or {}) if isinstance(packet, dict) else {}
    macro_pack = (packet.get("macro_pack") or {}) if isinstance(packet, dict) else {}
    macro_db = (macro_pack.get("macro_db") or {}) if isinstance(macro_pack, dict) else {}
    near_term_expiry = _near_term_expiry(packet)
    skew = near_term_expiry.get("put_minus_call_iv")
    atm_iv = near_term_expiry.get("atm_iv_avg")
    existing_net_delta = _existing_net_delta(packet)
    primary_inventory_proven = _primary_inventory_proven(packet)
    regime = _classify_regime(packet, policy=policy)
    attention_rows = list(alpha_lab.get("attention") or [])
    sleeves = list(alpha_lab.get("sleeves") or [])
    book_entries = list(book_pack.get("entries") or [])
    book_lookup = {
        str(row.get("sleeve_id") or "").strip(): row
        for row in book_entries
        if str(row.get("sleeve_id") or "").strip()
    }
    approval_required = bool(policy.get("approval_required_for_active", True))
    book_watch_statuses = _status_set(policy, "book_watch_statuses")
    book_active_statuses = _status_set(policy, "book_active_statuses")
    book_blocked_statuses = _status_set(policy, "book_blocked_statuses")
    sleeve_lookup = {str(row.get("sleeve_id") or ""): row for row in sleeves if str(row.get("sleeve_id") or "").strip()}
    weighted_rows: List[Dict[str, Any]] = []
    for row in attention_rows:
        score = _score_attention(row, policy=policy)
        if score <= 0.0:
            continue
        recommended_side = str(row.get("recommended_side") or "").strip().lower()
        if recommended_side == "long":
            bias = 1.0
        elif recommended_side == "short":
            bias = -1.0
        else:
            bias = 0.0
        weighted_rows.append(
            {
                "attention_key": row.get("attention_key"),
                "sleeve_id": row.get("sleeve_id"),
                "candidate_id": row.get("candidate_id"),
                "promotion_state": row.get("promotion_state"),
                "recommended_side": row.get("recommended_side"),
                "trigger_state": row.get("trigger_state"),
                "significance_band": row.get("significance_band"),
                "significance_score": row.get("significance_score"),
                "proximity_bps": row.get("proximity_bps"),
                "score": score,
                "bias": bias,
                "rationale": row.get("rationale"),
                "sleeve": sleeve_lookup.get(str(row.get("sleeve_id") or "")),
                "deployment_book": book_lookup.get(str(row.get("sleeve_id") or "")),
                "predicate_summary": row.get("predicate_summary"),
                "operative_label": row.get("operative_label"),
            }
        )
    weighted_rows.sort(key=lambda item: (-float(item["score"]), abs(float(item.get("proximity_bps") or 0.0))))
    deployable_rows = [
        row
        for row in weighted_rows
        if str(row.get("promotion_state") or "").strip().lower() in {"promoted", "challenger"}
    ]
    approved_watch_rows = [
        row
        for row in weighted_rows
        if str(((row.get("deployment_book") or {}).get("status") or "")).strip().lower() in book_watch_statuses
    ]
    eligible_rows = []
    for row in deployable_rows:
        book_status = str(((row.get("deployment_book") or {}).get("status") or "")).strip().lower()
        if book_status in book_blocked_statuses:
            continue
        if approval_required and book_status not in book_active_statuses:
            continue
        eligible_rows.append(row)
    scored_rows: List[Dict[str, Any]] = []
    for row in eligible_rows:
        sleeve = row.get("sleeve") if isinstance(row.get("sleeve"), dict) else {}
        deployment_book = row.get("deployment_book") if isinstance(row.get("deployment_book"), dict) else {}
        book_status = str(deployment_book.get("status") or "").strip().lower()
        risk_envelope = dict((sleeve or {}).get("risk_envelope") or {})
        base_weight = float(risk_envelope.get("base_weight") or 1.0)
        max_weight = float(risk_envelope.get("max_weight") or 1.0)
        alignment = _regime_alignment(regime=regime, row=row, sleeve=sleeve, policy=policy)
        judge_alignment = _judge_alignment(sleeve=sleeve, policy=policy)
        allocation_score = float(row["score"]) * base_weight * alignment * judge_alignment * _book_status_factor(policy, book_status)
        scored_rows.append(
            {
                **row,
                "allocation_score": allocation_score,
                "regime_alignment": alignment,
                "judge_alignment": judge_alignment,
                "base_weight": base_weight,
                "max_weight": max_weight,
                "deployment_status": book_status or None,
                "approval_class": deployment_book.get("approval_class"),
                "approved_by": deployment_book.get("approved_by"),
                "approved_at_utc": deployment_book.get("approved_at_utc"),
                "weight_envelope": dict(deployment_book.get("weight_envelope") or {}),
                "activation_policy": dict(deployment_book.get("activation_policy") or {}),
            }
        )
    scored_rows.sort(key=lambda item: (-float(item.get("allocation_score") or 0.0), abs(float(item.get("proximity_bps") or 0.0))))
    total_score = sum(float(row["allocation_score"]) for row in scored_rows)
    active_sleeves: List[Dict[str, Any]] = []
    gross_target = 0.0
    net_target = 0.0
    for row in scored_rows[: int(policy["max_active_sleeves"])]:
        raw_weight = 0.0 if total_score <= 0.0 else float(row["allocation_score"]) / total_score
        weight = min(float(row.get("max_weight") or 1.0), raw_weight)
        gross_target += abs(weight)
        net_target += weight * float(row.get("bias") or 0.0)
        sleeve = row.get("sleeve") if isinstance(row.get("sleeve"), dict) else {}
        instrument_expression = dict((sleeve or {}).get("instrument_expression") or {})
        active_sleeves.append(
            {
                "sleeve_id": row.get("sleeve_id"),
                "candidate_id": row.get("candidate_id"),
                "promotion_state": row.get("promotion_state"),
                "weight": round(weight, 6),
                "target_delta_weight": round(weight * float(row.get("bias") or 0.0), 6),
                "recommended_side": row.get("recommended_side"),
                "trigger_state": row.get("trigger_state"),
                "proximity_bps": row.get("proximity_bps"),
                "predicate_summary": row.get("predicate_summary"),
                "operative_label": row.get("operative_label"),
                "allocation_score": round(float(row.get("allocation_score") or 0.0), 6),
                "regime_alignment": round(float(row.get("regime_alignment") or 0.0), 6),
                "judge_alignment": round(float(row.get("judge_alignment") or 0.0), 6),
                "judge_prior_score": (sleeve or {}).get("monitoring_contract", {}).get("judge_prior_score"),
                "historical_reward_mean": (sleeve or {}).get("monitoring_contract", {}).get("historical_reward_mean"),
                "controller_score": (sleeve or {}).get("monitoring_contract", {}).get("controller_score"),
                "instrument_expression": instrument_expression,
                "deployment_program": (sleeve or {}).get("deployment_program"),
                "deployment_status": row.get("deployment_status"),
                "approval_class": row.get("approval_class"),
                "approved_by": row.get("approved_by"),
                "approved_at_utc": row.get("approved_at_utc"),
                "weight_envelope": row.get("weight_envelope"),
                "activation_policy": row.get("activation_policy"),
                "rationale": row.get("rationale"),
            }
        )
        active_sleeves[-1]["supervisory_program"] = _supervisory_program(
            gate=gate,
            regime=regime,
            row=row,
            sleeve=sleeve,
            weight=weight,
            target_delta_weight=weight * float(row.get("bias") or 0.0),
        )
    monitoring_watchlist: List[Dict[str, Any]] = []
    watch_source_rows = approved_watch_rows if approved_watch_rows else weighted_rows
    for row in watch_source_rows[: int(policy["max_watchlist_rows"])]:
        deployment_book = row.get("deployment_book") if isinstance(row.get("deployment_book"), dict) else {}
        monitoring_watchlist.append(
            {
                "attention_key": row.get("attention_key"),
                "candidate_id": row.get("candidate_id"),
                "sleeve_id": row.get("sleeve_id"),
                "promotion_state": row.get("promotion_state"),
                "recommended_side": row.get("recommended_side"),
                "trigger_state": row.get("trigger_state"),
                "significance_band": row.get("significance_band"),
                "proximity_bps": row.get("proximity_bps"),
                "predicate_summary": row.get("predicate_summary"),
                "operative_label": row.get("operative_label"),
                "allocation_score": round(float(row.get("allocation_score") or row.get("score") or 0.0), 6),
                "judge_alignment": round(float(row.get("judge_alignment") or 1.0), 6),
                "judge_prior_score": ((row.get("sleeve") or {}).get("monitoring_contract") or {}).get("judge_prior_score"),
                "historical_reward_mean": ((row.get("sleeve") or {}).get("monitoring_contract") or {}).get("historical_reward_mean"),
                "controller_score": ((row.get("sleeve") or {}).get("monitoring_contract") or {}).get("controller_score"),
                "deployment_status": deployment_book.get("status"),
                "approval_class": deployment_book.get("approval_class"),
                "rationale": row.get("rationale"),
            }
        )
    directional_bias_score = sum(float(row.get("allocation_score") or 0.0) * float(row["bias"]) for row in scored_rows)
    context_flags: List[str] = []
    if abs(existing_net_delta) > 0.0:
        context_flags.append("live_inventory_present")
    if skew not in (None, ""):
        try:
            if abs(float(skew)) >= float(policy["defensive_skew_abs_threshold"]):
                context_flags.append("defensive_options_skew")
        except (TypeError, ValueError):
            pass
    if str(macro_db.get("regime_status") or "").strip().lower() in {"stressed", "risk_off", "fragile"}:
        context_flags.append("macro_caution")
    active_stage = _active_book_stage(active_sleeves)
    book_status_counts: Dict[str, int] = {}
    for row in book_entries:
        status = str(row.get("status") or "unknown").strip().lower()
        book_status_counts[status] = book_status_counts.get(status, 0) + 1
    if not deployable_rows:
        deployment_mode = "monitor_only" if weighted_rows else "no_active_sleeves"
    elif approval_required and not book_entries:
        deployment_mode = "approval_pending"
        context_flags.append("deployment_book_required")
    elif approval_required and not active_sleeves:
        deployment_mode = "approved_watchlist_only" if approved_watch_rows else "approval_pending"
        if not approved_watch_rows:
            context_flags.append("deployment_book_required")
    elif gate.get("directional_routing_allowed"):
        deployment_mode = "validated_sleeve_deployment"
    elif gate.get("inventory_management_allowed"):
        deployment_mode = "inventory_management_only"
    else:
        deployment_mode = "blocked"
    for row in active_sleeves:
        program = row.get("supervisory_program")
        if isinstance(program, dict):
            program["deployment_mode"] = deployment_mode
    hedge_directive = (
        "prefer_optional_overlay"
        if any(
            str((row.get("instrument_expression") or {}).get("hedge_overlay") or "") != "none"
            for row in active_sleeves
        )
        else "none"
    )
    return {
        "status": "ok" if alpha_lab.get("status") == "ok" else "degraded",
        "deployment_mode": deployment_mode,
        "lab_run_key": alpha_lab.get("lab_run_key"),
        "validation_state": alpha_lab.get("validation_state"),
        "regime": regime,
        "active_sleeves": active_sleeves,
        "monitoring_watchlist": monitoring_watchlist,
        "inventory_targets": {
            "directional_bias_score": round(directional_bias_score, 6),
            "decision_safe": positions.get("decision_safe"),
            "existing_net_delta": existing_net_delta,
            "primary_inventory_proven": primary_inventory_proven,
            "gross_target": round(gross_target, 6),
            "net_target": round(net_target, 6),
            "fresh_add_allowed": bool(gate.get("directional_routing_allowed")),
            "management_only": (
                not bool(gate.get("directional_routing_allowed"))
                and bool(gate.get("inventory_management_allowed"))
                and primary_inventory_proven
            ),
        },
        "portfolio_blueprint": {
            "regime": regime.get("name"),
            "active_sleeve_count": len(active_sleeves),
            "gross_target": round(gross_target, 6),
            "net_target": round(net_target, 6),
            "concentration_limit": round(max((float(row.get("weight") or 0.0) for row in active_sleeves), default=0.0), 6),
            "hedge_directive": hedge_directive,
            "deployment_stage": active_stage,
        },
        "portfolio_program": _portfolio_program(
            deployment_mode=deployment_mode,
            deployment_stage=active_stage,
            regime=regime,
            active_sleeves=active_sleeves,
            gross_target=gross_target,
            net_target=net_target,
            hedge_directive=hedge_directive,
        ),
        "deployment_ladder": {
            "approval_required_for_active": approval_required,
            "book_entry_count": len(book_entries),
            "book_status_counts": book_status_counts,
            "book_watch_count": len(approved_watch_rows),
            "book_active_count": len(
                [
                    row
                    for row in book_entries
                    if str(row.get("status") or "").strip().lower() in book_active_statuses
                ]
            ),
            "active_stage": active_stage,
            "next_operator_action": (
                "approve_sleeves_for_shadow"
                if deployable_rows and approval_required and not book_entries
                else "advance_approved_sleeves_to_shadow"
                if approval_required and book_entries and not active_sleeves
                else "monitor_shadow_book"
                if active_stage == "shadow_active"
                else "monitor_paper_risk_book"
                if active_stage == "paper_risk"
                else "monitor_active_book"
                if active_stage == "active"
                else "continue_research"
            ),
        },
        "execution_posture": {
            "read_only": True,
            "supervisory_only": True,
            "approval_required_for_active": approval_required,
            "fresh_directional_sponsorship_allowed": bool(gate.get("fresh_directional_sponsorship_allowed")),
            "primary_inventory_proven": primary_inventory_proven,
            "hedge_friendly": "defensive_options_skew" in context_flags,
            "macro_caution": "macro_caution" in context_flags,
            "near_term_skew": skew,
            "near_term_atm_iv": atm_iv,
        },
        "review_triggers": {
            "blocking_reasons": list(gate.get("blocking_reasons") or []),
            "top_attention_keys": [row.get("attention_key") for row in weighted_rows[:5]],
            "context_flags": context_flags,
        },
    }
