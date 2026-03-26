from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Sequence


UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _parse_utc(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, UTC_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _float(value: Any, *, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, *, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _compact_binary_metrics(metrics: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "scorable_count": int(metrics.get("scorable_count") or 0),
        "correct_count": int(metrics.get("correct_count") or 0),
        "incorrect_count": int(metrics.get("incorrect_count") or 0),
        "accuracy": metrics.get("accuracy"),
        "avg_confidence": metrics.get("avg_confidence"),
        "calibration_gap": metrics.get("calibration_gap"),
        "brier_score": metrics.get("brier_score"),
    }


def _compact_calibration(calibration: Mapping[str, Any]) -> Dict[str, Any]:
    bucket_rows: List[Dict[str, Any]] = []
    for row in sorted(
        list(calibration.get("confidence_buckets") or []),
        key=lambda item: (
            -(abs(_float((item or {}).get("calibration_gap")))),
            -_int((item or {}).get("scorable_count")),
            str((item or {}).get("confidence_bucket") or ""),
        ),
    )[:3]:
        payload = dict(row)
        bucket_rows.append(
            {
                "confidence_bucket": payload.get("confidence_bucket"),
                "scorable_count": int(payload.get("scorable_count") or 0),
                "accuracy": payload.get("accuracy"),
                "avg_confidence": payload.get("avg_confidence"),
                "calibration_gap": payload.get("calibration_gap"),
                "brier_score": payload.get("brier_score"),
            }
        )
    decomposition = dict(calibration.get("brier_decomposition") or {})
    return {
        "scorable_count": int(calibration.get("scorable_count") or 0),
        "base_rate": calibration.get("base_rate"),
        "expected_calibration_error": calibration.get("expected_calibration_error"),
        "max_calibration_gap": calibration.get("max_calibration_gap"),
        "brier_decomposition": {
            "reliability": decomposition.get("reliability"),
            "resolution": decomposition.get("resolution"),
            "uncertainty": decomposition.get("uncertainty"),
            "observed_brier": decomposition.get("observed_brier"),
        },
        "miscalibrated_buckets": bucket_rows,
    }


def _weakest_groups(rows: Sequence[Mapping[str, Any]] | None, *, label_key: str, limit: int = 4) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for row in rows or []:
        payload = dict(row)
        scorable_count = int(payload.get("scorable_count") or 0)
        accuracy = payload.get("accuracy")
        accuracy_sort = float(accuracy) if accuracy is not None else 2.0
        items.append(
            {
                label_key: payload.get(label_key),
                "resolved_count": int(payload.get("resolved_count") or 0),
                "scorable_count": scorable_count,
                "accuracy": accuracy,
                "avg_confidence": payload.get("avg_confidence"),
                "calibration_gap": payload.get("calibration_gap"),
                "brier_score": payload.get("brier_score"),
                "_sort_key": (0 if scorable_count else 1, accuracy_sort, -int(payload.get("resolved_count") or 0)),
            }
        )
    ordered = sorted(items, key=lambda item: item["_sort_key"])
    for item in ordered:
        item.pop("_sort_key", None)
    return ordered[:limit]


def compact_truth_scorecard(scorecard: Mapping[str, Any] | None, *, recent_limit: int = 6) -> Dict[str, Any]:
    payload = dict(scorecard or {})
    recent_settlements: List[Dict[str, Any]] = []
    for row in list(payload.get("recent_settlements") or [])[:recent_limit]:
        item = dict(row)
        recent_settlements.append(
            {
                "contract_key": item.get("contract_key"),
                "owner_role": item.get("owner_role"),
                "contract_kind": item.get("contract_kind"),
                "settlement_outcome": item.get("settlement_outcome"),
                "confidence": item.get("confidence"),
                "trigger_classification": item.get("trigger_classification"),
                "regime_label": item.get("regime_label"),
                "settled_at_utc": item.get("settled_at_utc"),
            }
        )
    skeptic_rescue = dict(payload.get("skeptic_rescue") or {})
    drift = dict(payload.get("drift") or {})
    return {
        "generated_at_utc": payload.get("generated_at_utc"),
        "contract_count": int(payload.get("contract_count") or 0),
        "open_count": int(payload.get("open_count") or 0),
        "resolved_count": int(payload.get("resolved_count") or 0),
        "overall": _compact_binary_metrics(dict(payload.get("overall") or {})),
        "calibration": _compact_calibration(dict(payload.get("calibration") or {})),
        "chief_accuracy": _compact_binary_metrics(dict(payload.get("chief_accuracy") or {})),
        "abstention_precision": _compact_binary_metrics(dict(payload.get("abstention_precision") or {})),
        "skeptic_rescue": {
            "blocking_flaw_count": int(skeptic_rescue.get("blocking_flaw_count") or 0),
            "resolved_count": int(skeptic_rescue.get("resolved_count") or 0),
            "rescue_count": int(skeptic_rescue.get("rescue_count") or 0),
            "rescue_rate": skeptic_rescue.get("rescue_rate"),
        },
        "drift": {
            "window_days": int(drift.get("window_days") or 0),
            "accuracy_delta": drift.get("accuracy_delta"),
            "recent": _compact_binary_metrics(dict(drift.get("recent") or {})),
            "prior": _compact_binary_metrics(dict(drift.get("prior") or {})),
        },
        "watchlist": {
            "weak_regimes": _weakest_groups(payload.get("by_regime"), label_key="regime_label"),
            "weak_triggers": _weakest_groups(payload.get("by_trigger_classification"), label_key="trigger_classification"),
            "weak_roles": _weakest_groups(payload.get("by_role"), label_key="owner_role"),
            "weak_runtime_profiles": _weakest_groups(payload.get("by_runtime_profile"), label_key="runtime_profile"),
            "weak_policy_hashes": _weakest_groups(payload.get("by_policy_hash"), label_key="policy_hash"),
        },
        "recent_settlements": recent_settlements,
    }


def build_case_truth_routing_context(
    case: Mapping[str, Any],
    *,
    trigger_report: Mapping[str, Any] | None,
    truth_scorecard: Mapping[str, Any] | None,
    linked_open_contract_count: int = 0,
    review_only: bool = False,
) -> Dict[str, Any]:
    scorecard = dict(truth_scorecard or {})
    overall = dict(scorecard.get("overall") or {})
    chief = dict(scorecard.get("chief_accuracy") or {})
    abstention = dict(scorecard.get("abstention_precision") or {})
    trigger_report = dict(trigger_report or {})

    case_kind = str(case.get("case_kind") or "").strip()
    source_events = {str(item).strip() for item in list(case.get("source_event_types") or []) if str(item).strip()}
    priority = _int(case.get("priority"), default=1)
    priority_norm = _clamp01(priority / 5.0)
    urgency = _clamp01(_float(case.get("urgency"), default=0.0))
    novelty = _clamp01(_float(case.get("novelty"), default=0.0))
    confidence = _clamp01(_float(case.get("confidence"), default=0.5))
    uncertainty = _clamp01(1.0 - confidence)

    kind_impact = {
        "cross_context_research": 1.0,
        "event_review": 0.9,
        "market_regime": 0.82,
        "macro_regime": 0.82,
        "hypothesis_followup": 0.74,
        "review_queue": 0.52,
    }.get(case_kind, 0.68)
    event_boost = 0.0
    if {"price_move", "flow_regime_change", "event_trigger", "event_setup"} & source_events:
        event_boost += 0.12
    if {"options_iv_move", "options_surface_change"} & source_events:
        event_boost += 0.08
    if "macro_update" in source_events:
        event_boost += 0.08
    materiality = 0.95 if trigger_report.get("material_wake") else (0.55 if trigger_report.get("classification") == "review" else 0.72)
    chief_accuracy = chief.get("accuracy")
    abstention_precision = abstention.get("accuracy")
    overall_accuracy = overall.get("accuracy")
    chief_truth_penalty = 0.0 if chief_accuracy is None else _clamp01((0.62 - float(chief_accuracy)) / 0.22)
    abstention_penalty = 0.0 if abstention_precision is None else _clamp01((0.60 - float(abstention_precision)) / 0.25)
    overall_penalty = 0.0 if overall_accuracy is None else _clamp01((0.62 - float(overall_accuracy)) / 0.22)
    open_count = int(scorecard.get("open_count") or 0)
    desk_overload = _clamp01(max(0, open_count - 12) / 16.0)
    settlement_pressure = _clamp01((linked_open_contract_count / 3.0) + (desk_overload * 0.4))
    impact_score = _clamp01((0.46 * priority_norm) + (0.32 * urgency) + (0.22 * kind_impact) + event_boost)
    uncertainty_score = _clamp01((0.56 * uncertainty) + (0.22 * novelty) + (0.12 * chief_truth_penalty) + (0.10 * overall_penalty))
    evidence_gain_score = _clamp01((0.40 * settlement_pressure) + (0.28 * abstention_penalty) + (0.18 * chief_truth_penalty) + (0.14 * materiality))
    external_case_bonus = 0.0
    if case_kind in {"cross_context_research", "macro_regime", "options_surface"}:
        external_case_bonus += 0.14
    if {"macro_update", "options_surface_change", "options_iv_move"} & source_events:
        external_case_bonus += 0.12
    external_research_value = _clamp01((0.36 * impact_score) + (0.34 * uncertainty_score) + (0.22 * evidence_gain_score) + external_case_bonus)
    overload_penalty = desk_overload * (0.28 if priority_norm < 0.8 else 0.12)
    review_penalty = 0.14 if review_only else 0.0
    voi_score = _clamp01((0.44 * impact_score) + (0.31 * uncertainty_score) + (0.25 * evidence_gain_score) - overload_penalty - review_penalty)

    reasons: List[str] = []
    if priority >= 4:
        reasons.append(f"priority={priority}")
    if urgency >= 0.65:
        reasons.append(f"urgency={round(urgency, 2)}")
    if uncertainty >= 0.45:
        reasons.append(f"uncertainty={round(uncertainty, 2)}")
    if linked_open_contract_count:
        reasons.append(f"linked_open_contracts={linked_open_contract_count}")
    if desk_overload >= 0.25:
        reasons.append(f"desk_open_contracts={open_count}")
    if chief_truth_penalty >= 0.2 and chief_accuracy is not None:
        reasons.append(f"chief_accuracy={chief_accuracy}")
    if abstention_penalty >= 0.2 and abstention_precision is not None:
        reasons.append(f"abstention_precision={abstention_precision}")
    if trigger_report.get("material_wake"):
        reasons.append("material_wake")
    elif trigger_report.get("classification"):
        reasons.append(f"classification={trigger_report.get('classification')}")

    return {
        "case_kind": case_kind,
        "priority_norm": round(priority_norm, 4),
        "uncertainty_score": round(uncertainty_score, 4),
        "impact_score": round(impact_score, 4),
        "evidence_gain_score": round(evidence_gain_score, 4),
        "settlement_pressure": round(settlement_pressure, 4),
        "external_research_value": round(external_research_value, 4),
        "desk_overload": round(desk_overload, 4),
        "voi_score": round(voi_score, 4),
        "linked_open_contract_count": int(linked_open_contract_count),
        "reason_trace": reasons,
    }


def _recentness_score(timestamp: Any, *, half_life_hours: float = 72.0) -> float:
    parsed = _parse_utc(timestamp)
    if parsed is None:
        return 0.0
    age_hours = max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds() / 3600.0)
    return _clamp01(1.0 - min(age_hours / max(1.0, half_life_hours), 1.0))


def _event_order_score(row: Mapping[str, Any]) -> float:
    severity = str(row.get("severity") or "").strip().lower()
    severity_score = {"critical": 1.0, "elevated": 0.82, "normal": 0.58}.get(severity, 0.35)
    event_type = str(row.get("event_type") or "").strip().lower()
    event_type_score = {
        "analysis_completed": 0.98,
        "research_job_completed": 0.92,
        "forecast_contract_settled": 0.9,
        "material_cycle_completed": 0.84,
        "flow_regime_change": 0.8,
        "macro_update": 0.76,
        "price_move": 0.72,
    }.get(event_type, 0.45)
    return (0.45 * severity_score) + (0.35 * event_type_score) + (0.20 * _recentness_score(row.get("created_at_utc"), half_life_hours=96.0))


def _hypothesis_order_score(row: Mapping[str, Any]) -> float:
    status = str(row.get("status") or "").strip().lower()
    status_score = {"proposal": 1.0, "open": 0.88, "watch": 0.72}.get(status, 0.45)
    confidence = _clamp01(_float(row.get("confidence"), default=0.0))
    urgency = _clamp01(_float(row.get("urgency"), default=0.0))
    novelty = _clamp01(_float(row.get("novelty"), default=0.0))
    return (0.34 * status_score) + (0.30 * urgency) + (0.22 * confidence) + (0.14 * novelty)


def _research_job_order_score(row: Mapping[str, Any]) -> float:
    status = str(row.get("status") or "").strip().lower()
    status_score = {"completed": 1.0, "running": 0.82, "queued": 0.66}.get(status, 0.38)
    priority = _clamp01(_float(row.get("priority"), default=0.0) / 5.0)
    report_bonus = 0.18 if any(row.get(field) for field in ("summary", "report_json_path", "report_md_path")) else 0.0
    return (0.46 * status_score) + (0.24 * priority) + (0.18 * _recentness_score(row.get("updated_at_utc") or row.get("created_at_utc"))) + report_bonus


def _prompt_row_identifier(row: Mapping[str, Any]) -> str | None:
    for field in ("hypothesis_key", "job_key", "request_key", "event_type", "title", "case_key"):
        value = str(row.get(field) or "").strip()
        if value:
            return value
    return None


def rank_prompt_rows(rows: Sequence[Mapping[str, Any]], *, kind: str) -> List[Dict[str, Any]]:
    items = [dict(row) for row in rows]
    if kind == "linked_hypotheses":
        score_fn = _hypothesis_order_score
    elif kind == "recent_case_events":
        score_fn = _event_order_score
    elif kind == "research_jobs":
        score_fn = _research_job_order_score
    else:
        return items
    return sorted(
        items,
        key=lambda row: (
            -score_fn(row),
            str(row.get("updated_at_utc") or row.get("created_at_utc") or ""),
            str(_prompt_row_identifier(row) or ""),
        ),
    )


def prompt_compaction_receipt(
    *,
    kind: str,
    total_count: int,
    kept_rows: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    ordering_basis = {
        "linked_hypotheses": ["status", "urgency", "confidence", "novelty"],
        "recent_case_events": ["severity", "event_type", "recency"],
        "research_jobs": ["status", "priority", "recency", "artifact_presence"],
    }.get(kind, ["position"])
    identifiers = [item for item in (_prompt_row_identifier(row) for row in kept_rows) if item]
    return {
        "section": kind,
        "total_count": int(total_count),
        "kept_count": int(len(kept_rows)),
        "omitted_count": max(0, int(total_count) - int(len(kept_rows))),
        "ordering_basis": ordering_basis,
        "kept_identifiers": identifiers[:6],
    }
