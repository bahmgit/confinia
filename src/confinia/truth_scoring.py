from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from .db import connect_read_only
from .proposal_eval import _fetch_candles
from .truth_contracts import normalize_settlement_rules, settlement_rule_summary
from .truth_intelligence import compact_truth_scorecard
from .util import stable_key, utc_timestamp, write_json


UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.strptime(value, UTC_FORMAT).replace(tzinfo=timezone.utc)


def _utc_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime(UTC_FORMAT)


def _as_of_datetime(as_of_utc: str | None = None) -> datetime:
    if as_of_utc:
        parsed = _parse_utc(as_of_utc)
        if parsed is not None:
            return parsed
    return datetime.now(timezone.utc)


def _rule_deadline_utc(contract: Mapping[str, Any], rule: Mapping[str, Any]) -> str | None:
    if rule.get("deadline_utc"):
        return str(rule["deadline_utc"])
    if rule.get("horizon_hours") is not None:
        created = _parse_utc(str(contract.get("created_at_utc") or ""))
        if created is None:
            return None
        return _utc_text(created + timedelta(hours=int(rule["horizon_hours"])))
    return str(contract.get("settlement_deadline_utc") or "") or None


def _contract_deadline_utc(contract: Mapping[str, Any], rules: Sequence[Mapping[str, Any]]) -> str | None:
    deadlines = [_parse_utc(_rule_deadline_utc(contract, rule)) for rule in rules]
    deadlines = [item for item in deadlines if item is not None]
    contract_deadline = _parse_utc(str(contract.get("settlement_deadline_utc") or ""))
    if contract_deadline is not None:
        deadlines.append(contract_deadline)
    if not deadlines:
        return None
    return _utc_text(max(deadlines))


def _deadline_passed(deadline_utc: str | None, as_of: datetime) -> bool:
    deadline = _parse_utc(deadline_utc)
    if deadline is None:
        return False
    return as_of >= deadline


def _binary_metrics(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    scorable = [row for row in rows if str(row.get("settlement_outcome") or "") in {"correct", "incorrect"}]
    if not scorable:
        return {
            "scorable_count": 0,
            "correct_count": 0,
            "incorrect_count": 0,
            "accuracy": None,
            "avg_confidence": None,
            "calibration_gap": None,
            "brier_score": None,
        }
    correct_count = sum(1 for row in scorable if str(row.get("settlement_outcome") or "") == "correct")
    confidences = [float(row.get("confidence") or 0.0) for row in scorable]
    outcomes = [1.0 if str(row.get("settlement_outcome") or "") == "correct" else 0.0 for row in scorable]
    accuracy = correct_count / len(scorable)
    avg_confidence = sum(confidences) / len(confidences)
    brier_score = sum((outcome - confidence) ** 2 for outcome, confidence in zip(outcomes, confidences)) / len(scorable)
    return {
        "scorable_count": len(scorable),
        "correct_count": correct_count,
        "incorrect_count": len(scorable) - correct_count,
        "accuracy": round(accuracy, 4),
        "avg_confidence": round(avg_confidence, 4),
        "calibration_gap": round(accuracy - avg_confidence, 4),
        "brier_score": round(brier_score, 4),
    }


def _confidence_bucket_label(value: Any) -> str:
    try:
        confidence = max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        confidence = 0.0
    bucket_index = min(9, int(confidence * 10.0)) if confidence < 1.0 else 9
    lower = bucket_index / 10.0
    upper = 1.0 if bucket_index == 9 else (bucket_index + 1) / 10.0
    return f"{lower:.1f}-{upper:.1f}"


def _calibration_scorecard(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    scorable = [row for row in rows if str(row.get("settlement_outcome") or "") in {"correct", "incorrect"}]
    if not scorable:
        return {
            "scorable_count": 0,
            "base_rate": None,
            "expected_calibration_error": None,
            "max_calibration_gap": None,
            "confidence_buckets": [],
            "brier_decomposition": {
                "reliability": None,
                "resolution": None,
                "uncertainty": None,
                "recomposed_brier": None,
                "observed_brier": None,
                "decomposition_gap": None,
            },
        }
    bucket_map: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    outcomes: List[float] = []
    for row in scorable:
        bucket_map[_confidence_bucket_label(row.get("confidence"))].append(row)
        outcomes.append(1.0 if str(row.get("settlement_outcome") or "") == "correct" else 0.0)
    total = len(scorable)
    base_rate = sum(outcomes) / total
    reliability = 0.0
    resolution = 0.0
    expected_calibration_error = 0.0
    max_gap = 0.0
    confidence_buckets: List[Dict[str, Any]] = []
    for label, group in sorted(bucket_map.items()):
        metrics = _binary_metrics(group)
        scorable_count = int(metrics.get("scorable_count") or 0)
        if scorable_count <= 0:
            continue
        accuracy = float(metrics.get("accuracy") or 0.0)
        avg_confidence = float(metrics.get("avg_confidence") or 0.0)
        gap = accuracy - avg_confidence
        weight = scorable_count / total
        reliability += weight * (gap ** 2)
        resolution += weight * ((accuracy - base_rate) ** 2)
        expected_calibration_error += weight * abs(gap)
        max_gap = max(max_gap, abs(gap))
        confidence_buckets.append(
            {
                "confidence_bucket": label,
                "scorable_count": scorable_count,
                "correct_count": int(metrics.get("correct_count") or 0),
                "incorrect_count": int(metrics.get("incorrect_count") or 0),
                "accuracy": metrics.get("accuracy"),
                "avg_confidence": metrics.get("avg_confidence"),
                "calibration_gap": metrics.get("calibration_gap"),
                "brier_score": metrics.get("brier_score"),
            }
        )
    uncertainty = base_rate * (1.0 - base_rate)
    recomposed_brier = reliability - resolution + uncertainty
    observed_brier = _binary_metrics(scorable).get("brier_score")
    decomposition_gap = None
    if observed_brier is not None:
        decomposition_gap = round(recomposed_brier - float(observed_brier), 4)
    return {
        "scorable_count": total,
        "base_rate": round(base_rate, 4),
        "expected_calibration_error": round(expected_calibration_error, 4),
        "max_calibration_gap": round(max_gap, 4),
        "confidence_buckets": confidence_buckets,
        "brier_decomposition": {
            "reliability": round(reliability, 4),
            "resolution": round(resolution, 4),
            "uncertainty": round(uncertainty, 4),
            "recomposed_brier": round(recomposed_brier, 4),
            "observed_brier": observed_brier,
            "decomposition_gap": decomposition_gap,
        },
    }


def _row_summary(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "contract_key": row.get("contract_key"),
        "run_id": row.get("run_id"),
        "owner_role": row.get("owner_role"),
        "contract_kind": row.get("contract_kind"),
        "question": row.get("question"),
        "prediction": row.get("prediction"),
        "confidence": row.get("confidence"),
        "status": row.get("status"),
        "settlement_outcome": row.get("settlement_outcome"),
        "settled_at_utc": row.get("settled_at_utc"),
        "trigger_classification": row.get("trigger_classification"),
        "regime_label": row.get("regime_label"),
        "decision_gate_mode": row.get("decision_gate_mode"),
        "runtime_profile": row.get("runtime_profile"),
        "model": row.get("model"),
        "reasoning_effort": row.get("reasoning_effort"),
        "prompt_bundle_hash": row.get("prompt_bundle_hash"),
        "policy_hash": row.get("policy_hash"),
        "program_hash": row.get("program_hash"),
        "settlement_notes": row.get("settlement_notes"),
    }


def _aggregate_group(rows: Sequence[Mapping[str, Any]], *, label_key: str, label_value: str) -> Dict[str, Any]:
    return {
        label_key: label_value,
        "resolved_count": sum(1 for row in rows if str(row.get("status") or "") != "open"),
        **_binary_metrics(rows),
    }


def _aggregate_groups(groups: Mapping[str, Sequence[Mapping[str, Any]]], *, label_key: str) -> List[Dict[str, Any]]:
    return [_aggregate_group(group, label_key=label_key, label_value=label) for label, group in sorted(groups.items())]


def _scope_subject_ref(contract: Mapping[str, Any], rule: Mapping[str, Any]) -> str | None:
    explicit = str(rule.get("subject_ref") or "").strip()
    if explicit:
        return explicit
    scope = str(rule.get("subject_scope") or "")
    if scope == "run":
        return str(contract.get("run_id") or "") or None
    if scope == "case":
        return str(contract.get("case_key") or "") or None
    if scope == "hypothesis":
        return str(contract.get("hypothesis_key") or "") or None
    return None


def _build_scope_clause(
    *,
    rule: Mapping[str, Any],
    contract: Mapping[str, Any],
    run_field: str,
    case_field: str,
    hypothesis_field: str,
) -> tuple[str, List[Any]]:
    scope = str(rule.get("subject_scope") or "")
    ref = _scope_subject_ref(contract, rule)
    if scope == "run":
        return f"{run_field} = ?", [ref or str(contract.get('run_id') or "")]
    if scope == "case":
        return f"{case_field} = ?", [ref or str(contract.get('case_key') or "")]
    if scope == "hypothesis":
        return f"{hypothesis_field} = ?", [ref or str(contract.get('hypothesis_key') or "")]
    raise ValueError(f"unsupported subject_scope: {scope}")


def _evaluate_count_rule(*, count: int, operator: str, threshold: float, deadline_passed: bool) -> str:
    if operator == "count_gte":
        if count >= threshold:
            return "passed"
        return "failed" if deadline_passed else "open"
    if operator == "count_lte":
        if count > threshold:
            return "failed"
        return "passed" if deadline_passed else "open"
    raise ValueError(f"unsupported count operator: {operator}")


def _proposal_rows(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], deadline_utc: str | None) -> List[Dict[str, Any]]:
    clause, params = _build_scope_clause(
        rule=rule,
        contract=contract,
        run_field="p.run_id",
        case_field="p.case_key",
        hypothesis_field="p.hypothesis_key",
    )
    sql = f"""
        select p.*, o.horizon_hours as outcome_horizon_hours, o.status as outcome_status, o.signed_return_bps,
               o.hit, o.outcome_label, o.updated_at_utc as outcome_updated_at_utc, o.created_at_utc as outcome_created_at_utc
        from proposal_ledger p
        left join proposal_outcomes o on o.proposal_key = p.proposal_key
        where {clause}
    """
    if deadline_utc:
        sql += " and p.created_at_utc <= ?"
        params.append(deadline_utc)
    if rule.get("min_confidence") is not None:
        sql += " and p.confidence >= ?"
        params.append(float(rule["min_confidence"]))
    rows = storage._execute(sql, params).fetchall()
    payloads = [dict(row) for row in rows]
    horizon_hours = rule.get("horizon_hours")
    if horizon_hours is not None:
        payloads = [row for row in payloads if row.get("outcome_horizon_hours") in (None, int(horizon_hours)) or row.get("outcome_status") is None]
    return payloads


def _evaluate_proposal_outcome_rule(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], as_of: datetime) -> Dict[str, Any]:
    deadline_utc = _rule_deadline_utc(contract, rule)
    deadline_reached = _deadline_passed(deadline_utc, as_of)
    rows = _proposal_rows(storage, contract=contract, rule=rule, deadline_utc=deadline_utc)
    settled_rows = [row for row in rows if str(row.get("outcome_status") or "") == "settled"]
    operator = str(rule.get("operator") or "")
    threshold = float(rule.get("threshold") or 0.0)
    passed = False
    if operator == "signed_return_gte":
        passed = any((row.get("signed_return_bps") is not None and float(row["signed_return_bps"]) >= threshold) for row in settled_rows)
    elif operator == "signed_return_lte":
        passed = any((row.get("signed_return_bps") is not None and float(row["signed_return_bps"]) <= threshold) for row in settled_rows)
    elif operator == "hit_is_true":
        passed = any(bool(row.get("hit")) for row in settled_rows)
    elif operator == "hit_is_false":
        passed = any(row.get("hit") is False or row.get("hit") == 0 for row in settled_rows)
    if passed:
        status = "passed"
    else:
        open_outcomes = any(str(row.get("outcome_status") or "") == "open" or row.get("outcome_status") is None for row in rows)
        status = "failed" if deadline_reached and not open_outcomes else "open"
    return {
        "status": status,
        "deadline_utc": deadline_utc,
        "summary": settlement_rule_summary(rule),
        "evidence": {
            "proposal_count": len({str(row.get("proposal_key") or "") for row in rows}),
            "settled_outcome_count": len(settled_rows),
            "top_matches": [
                {
                    "proposal_key": row.get("proposal_key"),
                    "confidence": row.get("confidence"),
                    "signed_return_bps": row.get("signed_return_bps"),
                    "hit": row.get("hit"),
                    "outcome_label": row.get("outcome_label"),
                }
                for row in settled_rows[:5]
            ],
        },
    }


def _evaluate_proposal_presence_rule(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], as_of: datetime) -> Dict[str, Any]:
    deadline_utc = _rule_deadline_utc(contract, rule)
    rows = _proposal_rows(storage, contract=contract, rule=rule, deadline_utc=deadline_utc)
    count = len({str(row.get("proposal_key") or "") for row in rows})
    operator = str(rule.get("operator") or "")
    deadline_passed = _deadline_passed(deadline_utc, as_of)
    if operator == "hit_is_true":
        status = "passed" if count > 0 else ("failed" if deadline_passed else "open")
    elif operator == "hit_is_false":
        status = "failed" if count > 0 else ("passed" if deadline_passed else "open")
    else:
        status = _evaluate_count_rule(
            count=count,
            operator=operator,
            threshold=float(rule.get("threshold") or 0.0),
            deadline_passed=deadline_passed,
        )
    return {
        "status": status,
        "deadline_utc": deadline_utc,
        "summary": settlement_rule_summary(rule),
        "evidence": {
            "proposal_count": count,
            "top_matches": [
                {
                    "proposal_key": row.get("proposal_key"),
                    "confidence": row.get("confidence"),
                    "created_at_utc": row.get("created_at_utc"),
                }
                for row in rows[:5]
            ],
        },
    }


def _research_job_rows(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], deadline_utc: str | None) -> List[Dict[str, Any]]:
    clause, params = _build_scope_clause(
        rule=rule,
        contract=contract,
        run_field="source_run_id",
        case_field="source_case_key",
        hypothesis_field="source_hypothesis_key",
    )
    sql = f"select * from research_jobs where {clause}"
    if deadline_utc:
        sql += " and created_at_utc <= ?"
        params.append(deadline_utc)
    if rule.get("job_kind"):
        sql += " and job_kind = ?"
        params.append(str(rule["job_kind"]))
    return [dict(row) for row in storage._execute(sql, params).fetchall()]


def _evaluate_research_job_rule(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], as_of: datetime) -> Dict[str, Any]:
    deadline_utc = _rule_deadline_utc(contract, rule)
    rows = _research_job_rows(storage, contract=contract, rule=rule, deadline_utc=deadline_utc)
    metric = str(rule.get("metric") or "total")
    if metric == "total":
        count = len(rows)
    else:
        count = sum(1 for row in rows if str(row.get("status") or "") == metric)
    status = _evaluate_count_rule(
        count=count,
        operator=str(rule.get("operator") or ""),
        threshold=float(rule.get("threshold") or 0.0),
        deadline_passed=_deadline_passed(deadline_utc, as_of),
    )
    return {
        "status": status,
        "deadline_utc": deadline_utc,
        "summary": settlement_rule_summary(rule),
        "evidence": {
            "metric": metric,
            "count": count,
            "jobs": [
                {
                    "job_key": row.get("job_key"),
                    "job_kind": row.get("job_kind"),
                    "status": row.get("status"),
                    "title": row.get("title"),
                }
                for row in rows[:5]
            ],
        },
    }


def _event_rows(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], deadline_utc: str | None) -> List[Dict[str, Any]]:
    clause, params = _build_scope_clause(
        rule=rule,
        contract=contract,
        run_field="run_id",
        case_field="case_key",
        hypothesis_field="json_extract(payload_json, '$.hypothesis_key')",
    )
    sql = f"select * from event_log where {clause} and event_type = ?"
    params.append(str(rule["event_type"]))
    if deadline_utc:
        sql += " and created_at_utc <= ?"
        params.append(deadline_utc)
    if rule.get("severity"):
        sql += " and severity = ?"
        params.append(str(rule["severity"]))
    return [dict(row) for row in storage._execute(sql, params).fetchall()]


def _evaluate_event_log_rule(storage, *, contract: Mapping[str, Any], rule: Mapping[str, Any], as_of: datetime) -> Dict[str, Any]:
    deadline_utc = _rule_deadline_utc(contract, rule)
    rows = _event_rows(storage, contract=contract, rule=rule, deadline_utc=deadline_utc)
    status = _evaluate_count_rule(
        count=len(rows),
        operator=str(rule.get("operator") or ""),
        threshold=float(rule.get("threshold") or 0.0),
        deadline_passed=_deadline_passed(deadline_utc, as_of),
    )
    return {
        "status": status,
        "deadline_utc": deadline_utc,
        "summary": settlement_rule_summary(rule),
        "evidence": {
            "event_count": len(rows),
            "events": [
                {
                    "event_type": row.get("event_type"),
                    "severity": row.get("severity"),
                    "title": row.get("title"),
                    "created_at_utc": row.get("created_at_utc"),
                }
                for row in rows[:5]
            ],
        },
    }


def _price_cutoff(contract: Mapping[str, Any], rule: Mapping[str, Any]) -> datetime | None:
    deadline = _parse_utc(_rule_deadline_utc(contract, rule))
    if deadline is not None:
        return deadline
    created = _parse_utc(str(contract.get("created_at_utc") or ""))
    if created is None or rule.get("horizon_hours") is None:
        return None
    return created + timedelta(hours=int(rule["horizon_hours"]))


def _evaluate_price_threshold_rule(
    storage,
    *,
    contract: Mapping[str, Any],
    rule: Mapping[str, Any],
    data_sources,
    as_of: datetime,
    macro_conn_cache: Dict[str, Any],
    candle_cache: Dict[tuple[str, str, str, str, int, int], List[Dict[str, Any]]],
) -> Dict[str, Any]:
    cutoff = _price_cutoff(contract, rule)
    deadline_utc = _utc_text(cutoff)
    if cutoff is None:
        return {
            "status": "open",
            "deadline_utc": deadline_utc,
            "summary": settlement_rule_summary(rule),
            "evidence": {"issue": "missing_cutoff"},
        }
    if as_of < cutoff:
        return {
            "status": "open",
            "deadline_utc": deadline_utc,
            "summary": settlement_rule_summary(rule),
            "evidence": {"issue": "deadline_not_reached"},
        }
    if data_sources is None:
        return {
            "status": "open",
            "deadline_utc": deadline_utc,
            "summary": settlement_rule_summary(rule),
            "evidence": {"issue": "missing_data_sources"},
        }
    conn_key = "macro"
    if conn_key not in macro_conn_cache:
        macro_conn_cache[conn_key] = connect_read_only(data_sources.macro)
    conn = macro_conn_cache[conn_key]
    start_dt = _parse_utc(str(contract.get("created_at_utc") or "")) or (cutoff - timedelta(days=7))
    start_ms = int(start_dt.timestamp() * 1000)
    cutoff_ms = int(cutoff.timestamp() * 1000)
    cache_key = (
        str(rule["source"]),
        str(rule["market"]),
        str(rule["symbol"]),
        str(rule["interval"]),
        start_ms,
        cutoff_ms,
    )
    if cache_key not in candle_cache:
        candle_cache[cache_key] = _fetch_candles(
            conn,
            source=str(rule["source"]),
            market=str(rule["market"]),
            symbol=str(rule["symbol"]),
            interval=str(rule["interval"]),
            start_ms=start_ms,
            end_ms=cutoff_ms,
        )
    candles = candle_cache[cache_key]
    settlement = next((row for row in candles if int(row.get("close_time_ms") or 0) >= cutoff_ms), None)
    if settlement is None:
        return {
            "status": "open",
            "deadline_utc": deadline_utc,
            "summary": settlement_rule_summary(rule),
            "evidence": {"issue": "missing_settlement_candle"},
        }
    window = [row for row in candles if int(row.get("close_time_ms") or 0) <= int(settlement["close_time_ms"])]
    operator = str(rule.get("operator") or "")
    threshold = float(rule.get("threshold") or 0.0)
    if operator == "close_gte":
        passed = float(settlement["close"]) >= threshold
    elif operator == "close_lte":
        passed = float(settlement["close"]) <= threshold
    elif operator == "high_gte":
        passed = any(float(row.get("high") or 0.0) >= threshold for row in window)
    elif operator == "low_lte":
        passed = any(float(row.get("low") or 0.0) <= threshold for row in window)
    else:
        raise ValueError(f"unsupported price_threshold operator: {operator}")
    return {
        "status": "passed" if passed else "failed",
        "deadline_utc": deadline_utc,
        "summary": settlement_rule_summary(rule),
        "evidence": {
            "threshold": threshold,
            "operator": operator,
            "settlement_close": float(settlement["close"]),
            "settlement_close_time_ms": int(settlement["close_time_ms"]),
            "window_high": max(float(row.get("high") or 0.0) for row in window) if window else None,
            "window_low": min(float(row.get("low") or 0.0) for row in window) if window else None,
        },
    }


def _evaluate_rule(
    storage,
    *,
    contract: Mapping[str, Any],
    rule: Mapping[str, Any],
    data_sources,
    as_of: datetime,
    macro_conn_cache: Dict[str, Any],
    candle_cache: Dict[tuple[str, str, str, str, int, int], List[Dict[str, Any]]],
) -> Dict[str, Any]:
    rule_kind = str(rule.get("rule_kind") or "")
    if rule_kind == "proposal_outcome":
        return _evaluate_proposal_outcome_rule(storage, contract=contract, rule=rule, as_of=as_of)
    if rule_kind == "proposal_presence":
        return _evaluate_proposal_presence_rule(storage, contract=contract, rule=rule, as_of=as_of)
    if rule_kind == "research_job":
        return _evaluate_research_job_rule(storage, contract=contract, rule=rule, as_of=as_of)
    if rule_kind == "event_log":
        return _evaluate_event_log_rule(storage, contract=contract, rule=rule, as_of=as_of)
    if rule_kind == "price_threshold":
        return _evaluate_price_threshold_rule(
            storage,
            contract=contract,
            rule=rule,
            data_sources=data_sources,
            as_of=as_of,
            macro_conn_cache=macro_conn_cache,
            candle_cache=candle_cache,
        )
    raise ValueError(f"unsupported settlement rule_kind: {rule_kind}")


def settle_open_forecast_contracts(storage, *, data_sources=None, as_of_utc: str | None = None) -> Dict[str, Any]:
    as_of = _as_of_datetime(as_of_utc)
    summary = {
        "generated_at_utc": _utc_text(as_of),
        "open_count": 0,
        "settled_count": 0,
        "correct_count": 0,
        "incorrect_count": 0,
        "expired_count": 0,
        "updated_contract_keys": [],
    }
    macro_conn_cache: Dict[str, Any] = {}
    candle_cache: Dict[tuple[str, str, str, str, int, int], List[Dict[str, Any]]] = {}
    try:
        contracts = storage.load_open_forecast_contracts(limit=512)
        summary["open_count"] = len(contracts)
        for contract in contracts:
            rules = normalize_settlement_rules(contract.get("settlement_rules") or [])
            contract_deadline_utc = _contract_deadline_utc(contract, rules)
            evaluations = [
                _evaluate_rule(
                    storage,
                    contract=contract,
                    rule=rule,
                    data_sources=data_sources,
                    as_of=as_of,
                    macro_conn_cache=macro_conn_cache,
                    candle_cache=candle_cache,
                )
                for rule in rules
            ]
            statuses = [str(item.get("status") or "") for item in evaluations]
            if not rules:
                if _deadline_passed(contract_deadline_utc, as_of):
                    status = "expired"
                    outcome = "missing_settlement_rules"
                else:
                    continue
            elif "failed" in statuses:
                status = "settled"
                outcome = "incorrect"
            elif statuses and all(item == "passed" for item in statuses):
                status = "settled"
                outcome = "correct"
            elif _deadline_passed(contract_deadline_utc, as_of):
                status = "expired"
                outcome = "expired_no_resolution"
            else:
                continue
            settled_at_utc = _utc_text(as_of)
            settlement_payload = {
                "generated_at_utc": settled_at_utc,
                "contract_deadline_utc": contract_deadline_utc,
                "rule_evaluations": evaluations,
            }
            if outcome == "correct":
                notes = "All settlement rules passed."
                summary["correct_count"] += 1
            elif outcome == "incorrect":
                notes = "At least one settlement rule failed."
                summary["incorrect_count"] += 1
            elif outcome == "missing_settlement_rules":
                notes = "Contract expired because no machine-settleable rules were recorded."
                summary["expired_count"] += 1
            else:
                notes = "Contract expired without a decisive rule resolution."
                summary["expired_count"] += 1
            storage.apply_forecast_contract_settlement(
                contract_key=str(contract["contract_key"]),
                status=status,
                settlement_outcome=outcome,
                settlement_notes=notes,
                settlement_payload=settlement_payload,
                settled_at_utc=settled_at_utc,
            )
            storage.record_event(
                run_id=str(contract.get("run_id") or ""),
                case_key=str(contract.get("case_key") or "") or None,
                event_type="forecast_contract_settled",
                severity="normal" if outcome == "correct" else "elevated",
                title=f"Forecast contract {outcome}",
                body_markdown="\n".join(
                    [
                        str(contract.get("question") or "").strip(),
                        "",
                        f"Prediction: {contract.get('prediction')}",
                        f"Outcome: {outcome}",
                        f"Notes: {notes}",
                    ]
                ).strip(),
                payload={
                    "contract_key": contract.get("contract_key"),
                    "owner_role": contract.get("owner_role"),
                    "contract_kind": contract.get("contract_kind"),
                    "settlement_outcome": outcome,
                },
            )
            summary["settled_count"] += 1
            summary["updated_contract_keys"].append(str(contract["contract_key"]))
        return summary
    finally:
        for conn in macro_conn_cache.values():
            try:
                conn.close()
            except Exception:
                pass


def _load_run_packet_context(storage, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    packet_ref_by_run: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        run_id = str(row.get("run_id") or "")
        if not run_id or run_id in packet_ref_by_run:
            continue
        packet_row = storage._execute(
            """
            select r.packet_hash, p.path
            from runs r
            left join packets p on p.packet_hash = r.packet_hash
            where r.run_id = ?
            limit 1
            """,
            (run_id,),
        ).fetchone()
        if packet_row is None:
            continue
        packet_ref_by_run[run_id] = {
            "packet_hash": str(packet_row["packet_hash"] or "").strip() or None,
            "path": Path(str(packet_row["path"])) if packet_row["path"] else None,
        }
    context: Dict[str, Dict[str, Any]] = {}
    for run_id, packet_ref in packet_ref_by_run.items():
        path = packet_ref.get("path")
        packet_hash = packet_ref.get("packet_hash")
        if path is None:
            context[run_id] = {
                "packet_hash": packet_hash,
                "regime_label": "unknown",
                "decision_gate_mode": "unknown",
                "macro_regime_status": "unknown",
                "research_packet_hash": packet_hash,
                "prompt_bundle_hash": None,
                "policy_hash": None,
                "program_hash": None,
                "data_sources_hash": None,
            }
            continue
        try:
            packet = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            context[run_id] = {
                "packet_hash": packet_hash,
                "regime_label": "unknown",
                "decision_gate_mode": "unknown",
                "macro_regime_status": "unknown",
                "research_packet_hash": packet_hash,
                "prompt_bundle_hash": None,
                "policy_hash": None,
                "program_hash": None,
                "data_sources_hash": None,
            }
            continue
        lineage = dict(packet.get("freshness_and_lineage") or {})
        macro_status = str((((packet.get("macro_pack") or {}).get("macro_db") or {}).get("regime_status")) or "").strip() or "unknown"
        gate_mode = str(((lineage.get("primary_decision_gate") or {}).get("mode")) or "").strip() or "unknown"
        context[run_id] = {
            "packet_hash": packet_hash,
            "regime_label": f"{macro_status}|{gate_mode}",
            "decision_gate_mode": gate_mode,
            "macro_regime_status": macro_status,
            "research_packet_hash": str(lineage.get("research_packet_hash") or packet_hash or "").strip() or None,
            "prompt_bundle_hash": str(lineage.get("prompt_bundle_hash") or "").strip() or None,
            "policy_hash": str(lineage.get("policy_hash") or "").strip() or None,
            "program_hash": str(lineage.get("program_hash") or "").strip() or None,
            "data_sources_hash": str(lineage.get("data_sources_hash") or "").strip() or None,
        }
    return context


def _load_role_execution_context(storage, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    run_ids = sorted({str(row.get("run_id") or "").strip() for row in rows if str(row.get("run_id") or "").strip()})
    context: Dict[str, Dict[str, Any]] = {}
    for run_id in run_ids:
        executions = storage.load_run_role_executions(run_id)
        by_role: Dict[str, Dict[str, Any]] = {}
        for row in executions:
            role_name = str(row.get("role_name") or "").strip()
            if role_name:
                by_role[role_name] = row
        fallback = by_role.get("chief_strategist") or (executions[-1] if executions else None)
        context[run_id] = {"by_role": by_role, "fallback": fallback or {}}
    return context


def _related_truth_rows(storage) -> List[Dict[str, Any]]:
    rows = storage._execute(
        """
        select fc.*, r.trigger_classification
        from forecast_contracts fc
        left join runs r on r.run_id = fc.run_id
        order by coalesce(fc.settled_at_utc, fc.updated_at_utc) desc, fc.updated_at_utc desc
        """
    ).fetchall()
    payloads = [storage._forecast_contract_row(row) for row in rows]
    payloads = [row for row in payloads if row is not None]
    packet_context = _load_run_packet_context(storage, payloads)
    execution_context = _load_role_execution_context(storage, payloads)
    for row in payloads:
        run_id = str(row.get("run_id") or "")
        run_meta = packet_context.get(run_id, {})
        row["regime_label"] = run_meta.get("regime_label")
        row["decision_gate_mode"] = run_meta.get("decision_gate_mode")
        row["macro_regime_status"] = run_meta.get("macro_regime_status")
        row["research_packet_hash"] = run_meta.get("research_packet_hash")
        row["prompt_bundle_hash"] = run_meta.get("prompt_bundle_hash")
        row["policy_hash"] = run_meta.get("policy_hash")
        row["program_hash"] = run_meta.get("program_hash")
        row["data_sources_hash"] = run_meta.get("data_sources_hash")
        runtime_meta = execution_context.get(run_id, {})
        by_role = dict(runtime_meta.get("by_role") or {})
        role_name = str(row.get("owner_role") or "").strip()
        execution_row = by_role.get(role_name) or dict(runtime_meta.get("fallback") or {})
        row["runtime_profile"] = execution_row.get("runtime_profile")
        row["runtime_backend"] = execution_row.get("runtime_backend")
        row["runtime_provider_mode"] = execution_row.get("runtime_provider_mode")
        row["model"] = execution_row.get("model")
        row["reasoning_effort"] = execution_row.get("reasoning_effort")
    return payloads


def _skeptic_rescue_scorecard(storage) -> Dict[str, Any]:
    flaws = [
        dict(row)
        for row in storage._execute(
            "select * from flaw_assessments where should_block = 1 order by created_at_utc desc limit 1024"
        ).fetchall()
    ]
    resolved = 0
    rescued = 0
    recent: List[Dict[str, Any]] = []
    for flaw in flaws:
        params: List[Any] = []
        where: List[str] = []
        if flaw.get("hypothesis_key"):
            where.append("hypothesis_key = ?")
            params.append(str(flaw["hypothesis_key"]))
        if flaw.get("case_key"):
            where.append("case_key = ?")
            params.append(str(flaw["case_key"]))
        if not where:
            where.append("run_id = ?")
            params.append(str(flaw.get("run_id") or ""))
        proposal_rows = [
            dict(row)
            for row in storage._execute(
                f"select * from proposal_ledger where {' or '.join(where)} order by created_at_utc desc limit 64",
                params,
            ).fetchall()
        ]
        proposal_keys = [str(row["proposal_key"]) for row in proposal_rows]
        negative_signal = False
        positive_signal = False
        if proposal_keys:
            placeholders = ",".join("?" for _ in proposal_keys)
            outcomes = [
                dict(row)
                for row in storage._execute(
                    f"select * from proposal_outcomes where proposal_key in ({placeholders}) and status = 'settled'",
                    proposal_keys,
                ).fetchall()
            ]
            if outcomes:
                negative_signal = any((row.get("hit") in (0, False)) or float(row.get("signed_return_bps") or 0.0) <= 0.0 for row in outcomes)
                positive_signal = any((row.get("hit") in (1, True)) or float(row.get("signed_return_bps") or 0.0) > 0.0 for row in outcomes)
        contract_rows = [
            dict(row)
            for row in storage._execute(
                f"select * from forecast_contracts where {' or '.join(where)} and status = 'settled' order by updated_at_utc desc limit 32",
                params,
            ).fetchall()
        ]
        chief_contract_incorrect = any(
            str(row.get("owner_role") or "") == "chief_strategist" and str(row.get("settlement_outcome") or "") == "incorrect"
            for row in contract_rows
        )
        chief_contract_correct = any(
            str(row.get("owner_role") or "") == "chief_strategist" and str(row.get("settlement_outcome") or "") == "correct"
            for row in contract_rows
        )
        if negative_signal or chief_contract_incorrect:
            resolved += 1
            rescued += 1
            recent.append(
                {
                    "title": flaw.get("title"),
                    "hypothesis_key": flaw.get("hypothesis_key"),
                    "case_key": flaw.get("case_key"),
                    "outcome": "rescued",
                }
            )
        elif positive_signal or chief_contract_correct:
            resolved += 1
            recent.append(
                {
                    "title": flaw.get("title"),
                    "hypothesis_key": flaw.get("hypothesis_key"),
                    "case_key": flaw.get("case_key"),
                    "outcome": "not_rescued",
                }
            )
    return {
        "blocking_flaw_count": len(flaws),
        "resolved_count": resolved,
        "rescue_count": rescued,
        "rescue_rate": round(rescued / resolved, 4) if resolved else None,
        "recent_examples": recent[:12],
    }


def _drift_summary(rows: Sequence[Mapping[str, Any]], *, window_days: int) -> Dict[str, Any]:
    scorable = [row for row in rows if str(row.get("settlement_outcome") or "") in {"correct", "incorrect"}]
    now = datetime.now(timezone.utc)
    recent_cutoff = now - timedelta(days=window_days)
    prior_cutoff = now - timedelta(days=window_days * 2)
    recent = [
        row
        for row in scorable
        if (timestamp := _parse_utc(str(row.get("settled_at_utc") or ""))) is not None and timestamp >= recent_cutoff
    ]
    prior = [
        row
        for row in scorable
        if (timestamp := _parse_utc(str(row.get("settled_at_utc") or ""))) is not None and prior_cutoff <= timestamp < recent_cutoff
    ]
    recent_metrics = _binary_metrics(recent)
    prior_metrics = _binary_metrics(prior)
    recent_accuracy = recent_metrics.get("accuracy")
    prior_accuracy = prior_metrics.get("accuracy")
    return {
        "window_days": int(window_days),
        "recent": recent_metrics,
        "prior": prior_metrics,
        "accuracy_delta": None if recent_accuracy is None or prior_accuracy is None else round(float(recent_accuracy) - float(prior_accuracy), 4),
    }


def build_truth_scorecard(storage, *, drift_window_days: int = 30) -> Dict[str, Any]:
    rows = _related_truth_rows(storage)
    by_role: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_kind: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_trigger: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_regime: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_gate_mode: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_macro_regime: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_runtime_profile: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_model: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_reasoning: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_policy_hash: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_prompt_bundle_hash: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_program_hash: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_role[str(row.get("owner_role") or "unknown")].append(row)
        by_kind[str(row.get("contract_kind") or "unknown")].append(row)
        by_trigger[str(row.get("trigger_classification") or "unknown")].append(row)
        by_regime[str(row.get("regime_label") or "unknown")].append(row)
        by_gate_mode[str(row.get("decision_gate_mode") or "unknown")].append(row)
        by_macro_regime[str(row.get("macro_regime_status") or "unknown")].append(row)
        by_runtime_profile[str(row.get("runtime_profile") or "unknown")].append(row)
        by_model[str(row.get("model") or "unknown")].append(row)
        by_reasoning[str(row.get("reasoning_effort") or "unknown")].append(row)
        by_policy_hash[str(row.get("policy_hash") or "unknown")].append(row)
        by_prompt_bundle_hash[str(row.get("prompt_bundle_hash") or "unknown")].append(row)
        by_program_hash[str(row.get("program_hash") or "unknown")].append(row)
    abstention_rows = [row for row in rows if str(row.get("contract_kind") or "") == "abstention"]
    chief_rows = [row for row in rows if str(row.get("owner_role") or "") == "chief_strategist"]
    return {
        "generated_at_utc": utc_timestamp(),
        "contract_count": len(rows),
        "open_count": sum(1 for row in rows if str(row.get("status") or "") == "open"),
        "resolved_count": sum(1 for row in rows if str(row.get("status") or "") != "open"),
        "recent_settlements": [_row_summary(row) for row in rows[:12]],
        "overall": _binary_metrics(rows),
        "calibration": _calibration_scorecard(rows),
        "chief_accuracy": _binary_metrics(chief_rows),
        "abstention_precision": _binary_metrics(abstention_rows),
        "by_role": _aggregate_groups(by_role, label_key="owner_role"),
        "by_contract_kind": _aggregate_groups(by_kind, label_key="contract_kind"),
        "by_trigger_classification": _aggregate_groups(by_trigger, label_key="trigger_classification"),
        "by_regime": _aggregate_groups(by_regime, label_key="regime_label"),
        "by_decision_gate_mode": _aggregate_groups(by_gate_mode, label_key="decision_gate_mode"),
        "by_macro_regime_status": _aggregate_groups(by_macro_regime, label_key="macro_regime_status"),
        "by_runtime_profile": _aggregate_groups(by_runtime_profile, label_key="runtime_profile"),
        "by_model": _aggregate_groups(by_model, label_key="model"),
        "by_reasoning_effort": _aggregate_groups(by_reasoning, label_key="reasoning_effort"),
        "by_policy_hash": _aggregate_groups(by_policy_hash, label_key="policy_hash"),
        "by_prompt_bundle_hash": _aggregate_groups(by_prompt_bundle_hash, label_key="prompt_bundle_hash"),
        "by_program_hash": _aggregate_groups(by_program_hash, label_key="program_hash"),
        "skeptic_rescue": _skeptic_rescue_scorecard(storage),
        "drift": _drift_summary(rows, window_days=drift_window_days),
    }


def _weakest_group(rows: Sequence[Mapping[str, Any]] | None, *, label_key: str, min_scorable: int = 4) -> Dict[str, Any] | None:
    candidates = [
        dict(row)
        for row in rows or []
        if int(row.get("scorable_count") or 0) >= int(min_scorable) and row.get("accuracy") is not None
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda row: (
            float(row.get("accuracy") or 1.0),
            -int(row.get("resolved_count") or 0),
            str(row.get(label_key) or ""),
        )
    )
    return candidates[0]


def _candidate_evidence_line(label: str, value: Any) -> str:
    return f"{label}={value}"


def _candidate_payload(
    *,
    title: str,
    priority: int,
    target_surface: str,
    proposed_patch: Any,
    rationale: str,
    evidence: Sequence[str],
    scorecard_refs: Sequence[str],
    affected_slices: Mapping[str, Any] | None = None,
    sample_floor: int | None = None,
) -> Dict[str, Any]:
    patch_json = json.dumps(proposed_patch, sort_keys=True)
    return {
        "candidate_key": stable_key(title, target_surface, patch_json, max_slug_len=48),
        "title": title,
        "priority": int(priority),
        "target_surface": target_surface,
        "proposed_patch": proposed_patch,
        "rationale": rationale,
        "evidence": [str(item) for item in evidence if str(item).strip()],
        "scorecard_refs": [str(item) for item in scorecard_refs if str(item).strip()],
        "affected_slices": {str(key): value for key, value in dict(affected_slices or {}).items() if value not in (None, "", [], {})},
        "sample_floor": int(sample_floor) if sample_floor is not None else None,
        "governance_mode": "operator_review_required",
    }


def derive_policy_adjustment_candidates(*, scorecard: Mapping[str, Any], program, policy: Mapping[str, Any]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    overall = dict(scorecard.get("overall") or {})
    calibration = dict(scorecard.get("calibration") or {})
    chief = dict(scorecard.get("chief_accuracy") or {})
    abstention = dict(scorecard.get("abstention_precision") or {})
    open_count = int(scorecard.get("open_count") or 0)
    program_cases = dict(getattr(program, "cases", {}) or {})
    policy_role_overrides = dict(policy.get("role_overrides") or {})
    chief_policy = dict(policy_role_overrides.get("chief_strategist") or {})
    current_cases_per_run = max(1, int(program_cases.get("max_cases_per_run", 3)))
    current_case_budget = max(current_cases_per_run, int(program_cases.get("max_case_budget", max(2, current_cases_per_run * 2))))
    current_ranked_proposals = max(1, int(policy.get("max_ranked_proposals", 5)))
    current_min_refs = max(1, int(policy.get("research_min_refs", 1)))
    current_chief_brief_chars = max(4000, int(chief_policy.get("prompt_max_desk_chief_briefing_chars", policy.get("prompt_max_desk_chief_briefing_chars", 26000))))
    current_chief_reasoning = str(chief_policy.get("reasoning_effort") or policy.get("default_reasoning_effort") or "").strip()
    weak_runtime = _weakest_group(scorecard.get("by_runtime_profile"), label_key="runtime_profile")
    weak_policy = _weakest_group(scorecard.get("by_policy_hash"), label_key="policy_hash")
    weak_trigger = _weakest_group(scorecard.get("by_trigger_classification"), label_key="trigger_classification")
    weak_regime = _weakest_group(scorecard.get("by_regime"), label_key="regime_label")
    max_calibration_gap = calibration.get("max_calibration_gap")
    expected_calibration_error = calibration.get("expected_calibration_error")
    if chief.get("accuracy") is not None and int(chief.get("scorable_count") or 0) >= 8 and float(chief["accuracy"]) < 0.55:
        candidates.append(
            _candidate_payload(
                title="Reduce concurrent case load for chief",
                priority=5,
                target_surface="program.cases",
                proposed_patch={"max_cases_per_run": max(1, current_cases_per_run - 1), "max_case_budget": max(2, current_case_budget - 1)},
                evidence=[
                    _candidate_evidence_line("chief_accuracy", chief.get("accuracy")),
                    _candidate_evidence_line("chief_scorable_count", chief.get("scorable_count")),
                    _candidate_evidence_line("weak_runtime_profile", weak_runtime.get("runtime_profile")) if weak_runtime else "",
                    _candidate_evidence_line("weak_policy_hash", weak_policy.get("policy_hash")) if weak_policy else "",
                ],
                scorecard_refs=["chief_accuracy", "by_runtime_profile", "by_policy_hash"],
                affected_slices={
                    "owner_role": "chief_strategist",
                    "runtime_profile": (weak_runtime or {}).get("runtime_profile"),
                    "policy_hash": (weak_policy or {}).get("policy_hash"),
                },
                sample_floor=8,
                rationale="Chief settlement accuracy is below the release floor; narrow simultaneous case load before widening throughput.",
            )
        )
    if chief.get("accuracy") is not None and int(chief.get("scorable_count") or 0) >= 8 and float(chief["accuracy"]) < 0.58 and current_chief_reasoning != "high":
        candidates.append(
            _candidate_payload(
                title="Raise chief reasoning floor",
                priority=4,
                target_surface="prompt_policy.role_overrides.chief_strategist",
                proposed_patch={"reasoning_effort": "high"},
                evidence=[
                    _candidate_evidence_line("chief_accuracy", chief.get("accuracy")),
                    _candidate_evidence_line("current_reasoning_effort", current_chief_reasoning or "unset"),
                    _candidate_evidence_line("weak_runtime_profile", weak_runtime.get("runtime_profile")) if weak_runtime else "",
                ],
                scorecard_refs=["chief_accuracy", "by_runtime_profile"],
                affected_slices={
                    "owner_role": "chief_strategist",
                    "runtime_profile": (weak_runtime or {}).get("runtime_profile"),
                },
                sample_floor=8,
                rationale="Chief calibration is too weak for the current reasoning floor; raise the desk-chief reasoning baseline before changing role mix.",
            )
        )
    if abstention.get("accuracy") is not None and int(abstention.get("scorable_count") or 0) >= 6 and float(abstention["accuracy"]) < 0.55:
        current_min_priority = int(((getattr(program, "cases", {}) or {}).get("specialist_activation", {}) or {}).get("external_min_priority", 4))
        candidates.append(
            _candidate_payload(
                title="Lower external corroboration threshold",
                priority=4,
                target_surface="program.cases.specialist_activation",
                proposed_patch={"external_min_priority": max(1, current_min_priority - 1)},
                evidence=[
                    _candidate_evidence_line("abstention_precision", abstention.get("accuracy")),
                    _candidate_evidence_line("abstention_scorable_count", abstention.get("scorable_count")),
                    _candidate_evidence_line("weak_trigger", weak_trigger.get("trigger_classification")) if weak_trigger else "",
                    _candidate_evidence_line("weak_regime", weak_regime.get("regime_label")) if weak_regime else "",
                ],
                scorecard_refs=["abstention_precision", "by_trigger_classification", "by_regime"],
                affected_slices={
                    "contract_kind": "abstention",
                    "trigger_classification": (weak_trigger or {}).get("trigger_classification"),
                    "regime_label": (weak_regime or {}).get("regime_label"),
                },
                sample_floor=6,
                rationale="Abstention contracts are resolving poorly; widen corroboration for borderline cases instead of relying on unsupported waiting.",
            )
        )
    if open_count >= 24:
        candidates.append(
            _candidate_payload(
                title="Tighten proposal scarcity while contracts are open",
                priority=3,
                target_surface="prompt_policy.max_ranked_proposals",
                proposed_patch=max(1, current_ranked_proposals - 1),
                evidence=[_candidate_evidence_line("open_forecast_contracts", open_count)],
                scorecard_refs=["open_count"],
                affected_slices={"state": "open_contract_backlog"},
                rationale="The desk is carrying too many unresolved truth claims; reduce proposal volume until the open contract backlog clears.",
            )
        )
    if overall.get("brier_score") is not None and float(overall["brier_score"]) > 0.24:
        candidates.append(
            _candidate_payload(
                title="Shorten chief briefing budget",
                priority=3,
                target_surface="prompt_policy.role_overrides.chief_strategist",
                proposed_patch={"prompt_max_desk_chief_briefing_chars": max(12000, int(current_chief_brief_chars * 0.85))},
                evidence=[
                    _candidate_evidence_line("truth_brier_score", overall.get("brier_score")),
                    _candidate_evidence_line("expected_calibration_error", expected_calibration_error),
                    _candidate_evidence_line("max_calibration_gap", max_calibration_gap),
                ],
                scorecard_refs=["overall", "calibration"],
                affected_slices={"owner_role": "chief_strategist"},
                rationale="Confidence calibration is weak enough that the desk should force a tighter chief synthesis budget instead of rewarding broader, noisier narratives.",
            )
        )
    if (
        expected_calibration_error is not None
        and float(expected_calibration_error) >= 0.1
        and int(calibration.get("scorable_count") or 0) >= 10
        and current_min_refs < 2
    ):
        candidates.append(
            _candidate_payload(
                title="Raise minimum reference floor for research-backed claims",
                priority=3,
                target_surface="prompt_policy.research_min_refs",
                proposed_patch=min(3, current_min_refs + 1),
                evidence=[
                    _candidate_evidence_line("expected_calibration_error", expected_calibration_error),
                    _candidate_evidence_line("max_calibration_gap", max_calibration_gap),
                    _candidate_evidence_line("weak_policy_hash", weak_policy.get("policy_hash")) if weak_policy else "",
                ],
                scorecard_refs=["calibration", "by_policy_hash"],
                affected_slices={"policy_hash": (weak_policy or {}).get("policy_hash")},
                sample_floor=10,
                rationale="When confidence calibration drifts, Confinia should demand slightly stronger grounded reference support before letting research-backed claims widen.",
            )
        )
    return sorted(candidates, key=lambda item: (-int(item.get("priority") or 0), str(item.get("title") or "")))


def reconcile_truth_scoring(
    *,
    storage,
    program,
    policy: Mapping[str, Any],
    data_sources,
    run_id: str,
    run_dir: Path,
) -> Dict[str, Any]:
    settlement_summary = settle_open_forecast_contracts(storage, data_sources=data_sources)
    scorecard = build_truth_scorecard(storage)
    write_json(run_dir / "truth_settlement_summary.json", settlement_summary)
    write_json(run_dir / "truth_scorecard.json", scorecard)
    candidates = derive_policy_adjustment_candidates(scorecard=scorecard, program=program, policy=policy)
    adjustment_path = run_dir / "policy_adjustment_candidates.json"
    write_json(adjustment_path, {"generated_at_utc": utc_timestamp(), "candidates": candidates})
    truth_scorecard_pack = compact_truth_scorecard(scorecard)
    policy_lab_manifest = {
        "generated_at_utc": utc_timestamp(),
        "settlement_summary": settlement_summary,
        "truth_scorecard_path": str(run_dir / "truth_scorecard.json"),
        "truth_scorecard_pack": truth_scorecard_pack,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "evaluation_contract": {
            "operator_promotion_required": True,
            "minimum_sample_floors": {
                "chief_accuracy": 8,
                "abstention_precision": 6,
                "calibration": 10,
            },
            "writable_surfaces": sorted({str(item.get("target_surface") or "") for item in candidates if str(item.get("target_surface") or "").strip()}),
        },
    }
    policy_lab_path = run_dir / "policy_lab_manifest.json"
    write_json(policy_lab_path, policy_lab_manifest)
    existing_titles = {
        str(row.get("payload", {}).get("candidate_title") or "")
        for row in storage.load_operator_review_queue(limit=64)
        if str(row.get("payload", {}).get("operator_review_kind") or row.get("payload", {}).get("review_kind") or row.get("event_type") or "") == "policy_adjustment_review"
    }
    for candidate in candidates[:3]:
        if str(candidate["title"]) in existing_titles:
            continue
        storage.record_operator_review_required(
            run_id=run_id,
            title=f"Policy Adjustment Review | {candidate['title']}",
            review_kind="policy_adjustment_review",
            body_markdown="\n".join(
                [
                    candidate["rationale"],
                    "",
                    "Evidence:",
                    *[f"- {item}" for item in candidate.get("evidence", [])],
                    "",
                    f"Target surface: {candidate.get('target_surface')}",
                    f"Proposed patch: {json.dumps(candidate.get('proposed_patch') or {}, sort_keys=True)}",
                    f"Candidate key: {candidate.get('candidate_key')}",
                ]
            ),
            payload={
                "candidate_key": candidate.get("candidate_key"),
                "candidate_title": candidate["title"],
                "target_surface": candidate.get("target_surface"),
                "priority": candidate.get("priority"),
                "artifact_path": str(policy_lab_path),
            },
            severity="normal",
        )
    return {
        "settlement_summary": settlement_summary,
        "truth_scorecard_path": str(run_dir / "truth_scorecard.json"),
        "truth_scorecard": scorecard,
        "truth_scorecard_pack": truth_scorecard_pack,
        "policy_adjustment_candidates": candidates,
        "policy_adjustment_candidates_path": str(adjustment_path),
        "policy_lab_manifest": policy_lab_manifest,
        "policy_lab_manifest_path": str(policy_lab_path),
    }
