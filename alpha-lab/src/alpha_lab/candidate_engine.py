from __future__ import annotations

from bisect import bisect_right
from concurrent.futures import ALL_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict
from datetime import datetime, timezone
import json
import math
import multiprocessing
from typing import Any, Dict, Iterable, List, Sequence

import numpy as np
import pandas as pd

from .config import AlphaLabConfig, render_trigger_state
from .contracts import EventBar, HOUR_MS, MINUTE_MS, EventObservation, PolicyEvaluation, PolicyInputSet
from .util import stable_key, utc_timestamp


def _as_utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _evaluation_value(evaluation: Any, field: str, default: Any = None) -> Any:
    if isinstance(evaluation, dict):
        return evaluation.get(field, default)
    return getattr(evaluation, field, default)


def _feature_frame(rows: Sequence[Dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["timestamp_ms"])
    frame = pd.DataFrame(rows)
    if "timestamp_ms" not in frame.columns:
        return pd.DataFrame(columns=["timestamp_ms"])
    frame = frame.sort_values("timestamp_ms", kind="stable").drop_duplicates(subset=["timestamp_ms"], keep="last")
    return frame.reset_index(drop=True)


def _feature_quantiles(rows: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    if not rows:
        return {}
    frame = _feature_frame(rows)
    if frame.empty:
        return {}
    out: Dict[str, Dict[str, float]] = {}
    for column in frame.columns:
        if column == "timestamp_ms":
            continue
        values = pd.to_numeric(frame[column], errors="coerce").dropna().to_numpy(dtype=np.float64, copy=False)
        if values.size < 4:
            continue
        q25, q50, q75 = np.quantile(values, [0.25, 0.50, 0.75])
        out[column] = {"q25": q25, "q50": q50, "q75": q75}
    return out


def _snapshot_asof(frame: pd.DataFrame, timestamp_ms: int) -> Dict[str, float | str | None]:
    if frame.empty:
        return {}
    base = pd.DataFrame({"timestamp_ms": [int(timestamp_ms)]})
    merged = pd.merge_asof(
        base.sort_values("timestamp_ms"),
        frame.sort_values("timestamp_ms"),
        on="timestamp_ms",
        direction="backward",
    )
    row = merged.iloc[0].to_dict()
    out: Dict[str, float | str | None] = {}
    for key, value in row.items():
        if key == "timestamp_ms":
            continue
        if value is None or (isinstance(value, float) and math.isnan(value)):
            out[key] = None
        elif isinstance(value, (float, int, np.floating, np.integer)):
            out[key] = float(value)
        else:
            out[key] = str(value)
    return out


def _flatten_metadata(prefix: str, value: Any, out: Dict[str, float | str | bool | None]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            child = str(key).strip().lower().replace(" ", "_")
            if not child:
                continue
            _flatten_metadata(f"{prefix}{child}_", item, out)
        return
    if isinstance(value, (list, tuple)):
        if all(isinstance(item, (str, int, float, bool)) for item in value):
            joined = "|".join(str(item).strip() for item in value if str(item).strip())
            if joined:
                out[prefix.rstrip("_")] = joined
        return
    key = prefix.rstrip("_")
    if isinstance(value, bool):
        out[key] = value
    elif isinstance(value, (int, float, np.integer, np.floating)):
        out[key] = float(value)
    elif value not in (None, ""):
        out[key] = str(value)


def _event_context(level: Dict[str, Any], *, touched_at_ms: int) -> Dict[str, float | str | bool | None]:
    payload: Dict[str, float | str | bool | None] = {
        "level_naked": bool(level.get("naked", False)),
        "level_status": None if level.get("status") in (None, "") else str(level.get("status")),
    }
    version_timestamp_ms = level.get("version_timestamp_ms")
    if version_timestamp_ms not in (None, ""):
        try:
            age_ms = max(0, int(touched_at_ms) - int(version_timestamp_ms))
            payload["level_age_hours"] = float(age_ms) / float(HOUR_MS)
        except (TypeError, ValueError):
            pass
    metadata = level.get("metadata")
    if isinstance(metadata, dict):
        _flatten_metadata("meta_", metadata, payload)
    return payload


def derive_event_observations(inputs: PolicyInputSet) -> List[EventObservation]:
    if not inputs.event_bars or not inputs.touched_levels:
        return []
    bars = sorted(inputs.event_bars, key=lambda row: row.bucket_ms)
    bucket_lookup = [row.bucket_ms for row in bars]
    feature_df = _feature_frame(inputs.feature_rows)
    events: List[EventObservation] = []
    bar_index = 0
    for level in sorted(inputs.touched_levels, key=lambda row: int(row.get("touched_at_ms") or 0)):
        touched_at_ms = int(level.get("touched_at_ms") or 0)
        if touched_at_ms <= 0:
            continue
        event_bucket = (touched_at_ms // MINUTE_MS) * MINUTE_MS
        while bar_index < len(bucket_lookup) and bucket_lookup[bar_index] < event_bucket:
            bar_index += 1
        if bar_index <= 0 or bar_index >= len(bars):
            continue
        current_bar = bars[bar_index]
        prior_bar = bars[bar_index - 1]
        level_price = float(level["price"])
        if float(prior_bar.close_px) > level_price:
            approach_side = "from_above"
        elif float(prior_bar.close_px) < level_price:
            approach_side = "from_below"
        else:
            continue
        feature_snapshot = _snapshot_asof(feature_df, touched_at_ms)
        event_context = _event_context(level, touched_at_ms=touched_at_ms)
        level_age_ms = None
        if level.get("version_timestamp_ms") not in (None, ""):
            try:
                level_age_ms = max(0, int(touched_at_ms) - int(level.get("version_timestamp_ms")))
            except (TypeError, ValueError):
                level_age_ms = None
        event_key = stable_key(
            "event_observation",
            level.get("level_id"),
            touched_at_ms,
            level.get("indicator_type"),
            level.get("timeframe"),
        )
        events.append(
            EventObservation(
                event_key=event_key,
                event_timestamp_ms=touched_at_ms,
                event_timestamp_utc=_as_utc(touched_at_ms),
                level_id=str(level["level_id"]),
                indicator_type=str(level["indicator_type"]),
                timeframe=str(level["timeframe"]),
                exchange=str(level.get("exchange") or ""),
                level_price=level_price,
                approach_side=approach_side,
                touch_kind="first_touch",
                naked=bool(level.get("naked", False)),
                level_age_ms=level_age_ms,
                event_bar_bucket_ms=current_bar.bucket_ms,
                event_bar_close_px=float(current_bar.close_px),
                prior_close_px=float(prior_bar.close_px),
                feature_snapshot=feature_snapshot,
                event_context=event_context,
            )
        )
    return events


def _bar_index_lookup(bars: Sequence[EventBar]) -> Dict[int, int]:
    return {row.bucket_ms: idx for idx, row in enumerate(bars)}


def _long_return_bps(entry: float, exit_price: float) -> float:
    return ((float(exit_price) / float(entry)) - 1.0) * 10_000.0


def _short_return_bps(entry: float, exit_price: float) -> float:
    if float(exit_price) <= 0.0:
        return 0.0
    return ((float(entry) / float(exit_price)) - 1.0) * 10_000.0


def _simulate_single(
    *,
    event: EventObservation,
    bars: Sequence[EventBar],
    bucket_lookup: Dict[int, int],
    bar_bucket_ms: Sequence[int],
    stop_distance_pct: float,
    holding_hours: int,
) -> PolicyEvaluation | None:
    start_index = bucket_lookup.get(event.event_bar_bucket_ms)
    if start_index is None:
        return None
    start_index += 1
    if start_index >= len(bars):
        return None
    last_bucket_ms = event.event_timestamp_ms + int(holding_hours) * HOUR_MS
    end_index = bisect_right(bar_bucket_ms, int(last_bucket_ms))
    relevant = bars[start_index:end_index]
    if not relevant:
        return None
    distance = float(stop_distance_pct) / 100.0
    entry = float(event.level_price)
    side = "long" if event.approach_side == "from_above" else "short"
    if side == "long":
        high_water = entry
        stop = entry * (1.0 - distance)
        max_high = entry
        min_low = entry
        exit_price = float(relevant[-1].close_px)
        exit_reason = "time_barrier"
        exit_timestamp_ms = int(relevant[-1].bucket_ms)
        for bar in relevant:
            max_high = max(max_high, float(bar.high_px))
            min_low = min(min_low, float(bar.low_px))
            high_water = max(high_water, float(bar.high_px))
            stop = max(stop, high_water * (1.0 - distance))
            if float(bar.low_px) <= stop:
                exit_price = stop
                exit_reason = "trailing_stop"
                exit_timestamp_ms = int(bar.bucket_ms)
                break
        return_bps = _long_return_bps(entry, exit_price)
        mfe_bps = _long_return_bps(entry, max_high)
        mae_bps = _long_return_bps(entry, min_low)
    else:
        low_water = entry
        stop = entry * (1.0 + distance)
        max_high = entry
        min_low = entry
        exit_price = float(relevant[-1].close_px)
        exit_reason = "time_barrier"
        exit_timestamp_ms = int(relevant[-1].bucket_ms)
        for bar in relevant:
            max_high = max(max_high, float(bar.high_px))
            min_low = min(min_low, float(bar.low_px))
            low_water = min(low_water, float(bar.low_px))
            stop = min(stop, low_water * (1.0 + distance))
            if float(bar.high_px) >= stop:
                exit_price = stop
                exit_reason = "trailing_stop"
                exit_timestamp_ms = int(bar.bucket_ms)
                break
        return_bps = _short_return_bps(entry, exit_price)
        mfe_bps = _short_return_bps(entry, min_low)
        mae_bps = _short_return_bps(entry, max_high)
    return PolicyEvaluation(
        evaluation_key=stable_key(event.event_key, stop_distance_pct, holding_hours),
        event_key=event.event_key,
        event_timestamp_ms=event.event_timestamp_ms,
        indicator_type=event.indicator_type,
        timeframe=event.timeframe,
        approach_side=event.approach_side,
        side=side,
        stop_distance_pct=float(stop_distance_pct),
        holding_hours=int(holding_hours),
        entry_price=entry,
        exit_price=float(exit_price),
        exit_timestamp_ms=int(exit_timestamp_ms),
        exit_reason=exit_reason,
        return_bps=float(return_bps),
        mfe_bps=float(mfe_bps),
        mae_bps=float(mae_bps),
        feature_snapshot=event.feature_snapshot,
        event_context=event.event_context,
    )


def simulate_policies(
    inputs: PolicyInputSet,
    config: AlphaLabConfig,
    *,
    events: Sequence[EventObservation] | None = None,
) -> List[PolicyEvaluation]:
    events = list(events) if events is not None else derive_event_observations(inputs)
    if not events:
        return []
    bars = sorted(inputs.event_bars, key=lambda row: row.bucket_ms)
    bucket_lookup = _bar_index_lookup(bars)
    bar_bucket_ms = [row.bucket_ms for row in bars]
    stop_grid = [float(value) for value in config.policy["stop_distances_pct"]]
    holding_hours = [int(value) for value in config.policy["holding_hours"]]
    evaluations: List[PolicyEvaluation] = []
    for event in events:
        for stop_distance_pct in stop_grid:
            for horizon in holding_hours:
                evaluation = _simulate_single(
                    event=event,
                    bars=bars,
                    bucket_lookup=bucket_lookup,
                    bar_bucket_ms=bar_bucket_ms,
                    stop_distance_pct=stop_distance_pct,
                    holding_hours=horizon,
                )
                if evaluation is not None:
                    evaluations.append(evaluation)
    return evaluations


def _normalize_predicate_value(value: Any) -> float | str | bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, np.integer, np.floating)):
        number = float(value)
        if math.isnan(number):
            return None
        return number
    text = str(value).strip()
    return text or None


def _predicate_input(evaluation: PolicyEvaluation) -> Dict[str, float | str | bool | None]:
    existing = _evaluation_value(evaluation, "predicate_input")
    if isinstance(existing, dict):
        return {
            str(key): value
            for key, value in existing.items()
        }
    payload: Dict[str, float | str | bool | None] = {}
    feature_snapshot = _evaluation_value(evaluation, "feature_snapshot", {}) or {}
    event_context = _evaluation_value(evaluation, "event_context", {}) or {}
    for source in (feature_snapshot, event_context):
        for key, value in source.items():
            normalized = _normalize_predicate_value(value)
            if normalized is not None:
                payload[str(key)] = normalized
    return payload


def _base_family_stream_id(evaluation: PolicyEvaluation, *, config: AlphaLabConfig | None = None) -> str:
    del config
    prefix = "event_family"
    return stable_key(
        prefix,
        _evaluation_value(evaluation, "indicator_type"),
        _evaluation_value(evaluation, "timeframe"),
        _evaluation_value(evaluation, "approach_side"),
        _evaluation_value(evaluation, "stop_distance_pct"),
        _evaluation_value(evaluation, "holding_hours"),
    )


def _base_descriptor(evaluation: PolicyEvaluation) -> Dict[str, Any]:
    return {
        "indicator_type": _evaluation_value(evaluation, "indicator_type"),
        "timeframe": _evaluation_value(evaluation, "timeframe"),
        "approach_side": _evaluation_value(evaluation, "approach_side"),
        "side": _evaluation_value(evaluation, "side"),
        "stop_distance_pct": _evaluation_value(evaluation, "stop_distance_pct"),
        "holding_hours": _evaluation_value(evaluation, "holding_hours"),
    }


def _candidate_key(
    *,
    family_stream_id: str,
    predicate: Dict[str, Any],
) -> str:
    signature = _predicate_signature(predicate)
    return stable_key("candidate", family_stream_id, signature)


def _numeric_field_quantiles(values: Sequence[float]) -> tuple[float, float, float] | None:
    if len(values) < 4:
        return None
    array = np.asarray(values, dtype=np.float64)
    q25, q50, q75 = np.quantile(array, [0.25, 0.50, 0.75])
    if q75 <= q25:
        return None
    return (q25, q50, q75)


def _canonicalize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _canonicalize_value(val) for key, val in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_canonicalize_value(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True))
    return value


def _clause_value_signature(value: Any) -> str:
    return json.dumps(_canonicalize_value(value), sort_keys=True, separators=(",", ":"))


def _canonical_clause_key(clause: Dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        _field_signature(clause),
        str(clause.get("label") or "").strip(),
        str(clause.get("op") or "").strip(),
        _clause_value_signature(clause.get("value")),
    )


def _canonicalize_clause(clause: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(clause)
    if "value" in normalized:
        normalized["value"] = _canonicalize_value(normalized.get("value"))
    return normalized


def _canonicalize_predicate(predicate: Dict[str, Any] | None) -> Dict[str, Any]:
    payload = dict(predicate or {})
    clauses = [
        _canonicalize_clause(dict(clause))
        for clause in list(payload.get("clauses") or [])
        if isinstance(clause, dict)
    ]
    clauses.sort(key=_canonical_clause_key)
    groups = [
        _canonicalize_predicate(group)
        for group in list(payload.get("groups") or [])
        if isinstance(group, dict)
    ]
    groups.sort(key=_predicate_signature)
    return {
        "logic": str(payload.get("logic") or "all").strip().lower(),
        "clauses": clauses,
        "groups": groups,
    }


def _clause_summary(clause: Dict[str, Any]) -> str:
    field = str(clause.get("field") or "")
    op = str(clause.get("op") or "")
    label = str(clause.get("label") or "")
    threshold = clause.get("value")
    if op == "gte":
        return f"{field}>={float(threshold):.4f} ({label})"
    if op == "lte":
        return f"{field}<={float(threshold):.4f} ({label})"
    if op == "between":
        try:
            lower, upper = clause.get("value") or [None, None]
            return f"{field} in [{float(lower):.4f}, {float(upper):.4f}] ({label})"
        except (TypeError, ValueError):
            return f"{field} between {clause.get('value')} ({label})"
    if op == "in":
        value = clause.get("value") or []
        if isinstance(value, (list, tuple)):
            joined = ", ".join(str(item) for item in value)
            return f"{field} in {{{joined}}} ({label})"
        return f"{field} in {value} ({label})"
    return f"{field}={threshold} ({label})"


def _predicate_summary(predicate: Dict[str, Any]) -> str:
    normalized = _canonicalize_predicate(predicate)
    clauses = list(normalized.get("clauses") or [])
    groups = list(normalized.get("groups") or [])
    if not clauses and not groups:
        return "unconditional"
    logic = str(normalized.get("logic") or "all").strip().lower()
    parts = [_clause_summary(clause) for clause in clauses]
    parts.extend(_predicate_summary(group) for group in groups if isinstance(group, dict))
    joiner = " and " if logic != "any" else " or "
    summary = joiner.join(part for part in parts if part)
    if len(parts) > 1:
        return f"({summary})"
    return summary or "unconditional"


def _predicate_signature(predicate: Dict[str, Any]) -> str:
    normalized = _canonicalize_predicate(predicate)
    clauses = list(normalized.get("clauses") or [])
    groups = list(normalized.get("groups") or [])
    if not clauses and not groups:
        return "unconditional"
    logic = str(normalized.get("logic") or "all").strip().lower()
    parts = [
        ":".join(
            [
                str(clause.get("field") or "").strip(),
                str(clause.get("op") or "").strip(),
                _clause_value_signature(clause.get("value")),
                str(clause.get("label") or "").strip(),
            ]
        )
        for clause in clauses
    ]
    parts.extend(_predicate_signature(group) for group in groups if isinstance(group, dict))
    return f"{logic}(" + "|".join(parts) + ")"


def _predicate_clauses(predicate: Dict[str, Any]) -> List[Dict[str, Any]]:
    normalized = _canonicalize_predicate(predicate)
    clauses = [dict(clause) for clause in list(normalized.get("clauses") or []) if isinstance(clause, dict)]
    for group in list(normalized.get("groups") or []):
        if isinstance(group, dict):
            clauses.extend(_predicate_clauses(group))
    return clauses


def _matches_clause(clause: Dict[str, Any], values: Dict[str, float | str | bool | None]) -> bool:
    field = str(clause.get("field") or "")
    if not field:
        return False
    candidate = values.get(field)
    if candidate is None:
        return False
    op = str(clause.get("op") or "")
    target = clause.get("value")
    if op == "gte":
        try:
            return float(candidate) >= float(target)
        except (TypeError, ValueError):
            return False
    if op == "lte":
        try:
            return float(candidate) <= float(target)
        except (TypeError, ValueError):
            return False
    if op == "between":
        try:
            lower, upper = clause.get("value") or [None, None]
            return float(lower) <= float(candidate) <= float(upper)
        except (TypeError, ValueError):
            return False
    if op == "in":
        allowed = clause.get("value")
        if isinstance(allowed, (list, tuple, set)):
            return candidate in allowed
        return candidate == allowed
    return candidate == target


def _matches_predicate(predicate: Dict[str, Any], values: Dict[str, float | str | bool | None]) -> bool:
    clauses = list(predicate.get("clauses") or [])
    groups = list(predicate.get("groups") or [])
    logic = str(predicate.get("logic") or "all").strip().lower()
    results = [_matches_clause(clause, values) for clause in clauses]
    results.extend(_matches_predicate(group, values) for group in groups if isinstance(group, dict))
    if not results:
        return True
    if logic == "any":
        return any(results)
    return all(results)


def _predicate_config(config: AlphaLabConfig) -> Dict[str, Any]:
    predicate_search = config.predicate_search
    return {
        "max_numeric_fields": int(predicate_search["max_numeric_fields"]),
        "max_pairwise_numeric_fields": int(predicate_search["max_pairwise_numeric_fields"]),
        "max_categorical_fields": int(predicate_search["max_categorical_fields"]),
        "max_categorical_values": int(predicate_search["max_categorical_values"]),
        "max_clause_depth": int(predicate_search["max_clause_depth"]),
        "beam_width": int(predicate_search["beam_width"]),
        "max_expansions_per_depth": int(predicate_search["max_expansions_per_depth"]),
        "max_single_predicates_per_base": int(predicate_search["max_single_predicates_per_base"]),
        "max_pairwise_predicates_per_base": int(predicate_search["max_pairwise_predicates_per_base"]),
        "max_candidates_per_base": int(predicate_search["max_candidates_per_base"]),
        "min_events_per_predicate": int(predicate_search["min_events_per_predicate"]),
        "min_support_ratio": float(predicate_search["min_support_ratio"]),
        "min_edge_lift_bps": float(predicate_search["min_edge_lift_bps"]),
        "min_pairwise_lift_bps": float(predicate_search["min_pairwise_lift_bps"]),
        "max_rejected_candidates": int(predicate_search["max_rejected_candidates"]),
    }


def _controller_config(config: AlphaLabConfig) -> Dict[str, Any]:
    search_controller = config.search_controller
    return {
        "progressive_widening_base_children": int(search_controller["progressive_widening_base_children"]),
        "progressive_widening_growth": float(search_controller["progressive_widening_growth"]),
        "max_children_per_parent": int(search_controller["max_children_per_parent"]),
        "family_prior_weight": float(search_controller["family_prior_weight"]),
        "judge_weight": float(search_controller["judge_weight"]),
        "history_weight": float(search_controller["history_weight"]),
        "exploration_weight": float(search_controller["exploration_weight"]),
        "judge_min_observations": int(search_controller["judge_min_observations"]),
        "crowded_child_scale": float(search_controller["crowded_child_scale"]),
        "crowded_expansion_scale": float(search_controller["crowded_expansion_scale"]),
        "crowded_support_ratio_bump": float(search_controller["crowded_support_ratio_bump"]),
        "crowded_min_lift_bps_bump": float(search_controller["crowded_min_lift_bps_bump"]),
        "crowded_seed_penalty": float(search_controller["crowded_seed_penalty"]),
    }


def _parallel_scoring_config(config: AlphaLabConfig) -> Dict[str, int]:
    evaluation = config.evaluation
    cpu_total = max(1, multiprocessing.cpu_count())
    worker_limit = max(1, int(evaluation["parallel_family_workers"]))
    return {
        "parallel_family_workers": min(worker_limit, cpu_total),
        "parallel_batch_factor": max(1, int(evaluation["parallel_batch_factor"])),
        "parallel_min_family_count": max(1, int(evaluation["parallel_min_family_count"])),
        "parallel_scoring_timeout_sec": max(30, int(evaluation["parallel_scoring_timeout_sec"])),
    }


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, float(value)))


def _clause_signatures(predicate: Dict[str, Any]) -> List[str]:
    signatures: List[str] = []
    for clause in _predicate_clauses(predicate):
        signatures.append(
            ":".join(
                item
                for item in (
                    _field_signature(clause),
                    str(clause.get("label") or "").strip(),
                    _clause_value_signature(clause.get("value")),
                )
                if item
            )
        )
    return [signature for signature in signatures if signature.strip(":")]


def _controller_family_nodes(controller: Dict[str, Any] | None, family_stream_id: str) -> Dict[str, Dict[str, Any]]:
    payload = dict(controller or {})
    node_stats = payload.get("node_stats")
    if not isinstance(node_stats, dict):
        return {}
    family_nodes = node_stats.get(family_stream_id)
    return family_nodes if isinstance(family_nodes, dict) else {}


def _controller_node(controller: Dict[str, Any] | None, family_stream_id: str, node_key: str) -> Dict[str, Any]:
    family_nodes = _controller_family_nodes(controller, family_stream_id)
    node = family_nodes.get(node_key)
    return dict(node) if isinstance(node, dict) else {}


def _controller_family_budget(controller: Dict[str, Any] | None, family_stream_id: str) -> Dict[str, Any]:
    payload = dict(controller or {})
    family_budget = payload.get("family_budget")
    if not isinstance(family_budget, dict):
        return {}
    budget = family_budget.get(family_stream_id)
    return dict(budget) if isinstance(budget, dict) else {}


def _prior_bucket(controller: Dict[str, Any] | None, family_stream_id: str, bucket_name: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
    payload = dict(controller or {})
    judge_prior = payload.get("judge_prior")
    if not isinstance(judge_prior, dict):
        return {}, {}
    global_bucket = ((judge_prior.get("global") or {}).get(bucket_name) or {})
    families = judge_prior.get("families") or {}
    family_bucket = (((families.get(family_stream_id) or {}).get(bucket_name) or {})) if isinstance(families, dict) else {}
    return (
        global_bucket if isinstance(global_bucket, dict) else {},
        family_bucket if isinstance(family_bucket, dict) else {},
    )


def _prior_entry_blend(
    *,
    global_entry: Dict[str, Any],
    family_entry: Dict[str, Any],
    family_weight: float,
) -> Dict[str, Any]:
    global_count = int(global_entry.get("count") or 0)
    family_count = int(family_entry.get("count") or 0)
    if global_count <= 0 and family_count <= 0:
        return {}
    if global_count <= 0:
        return family_entry
    if family_count <= 0:
        return global_entry
    weight = _clamp(family_weight, 0.0, 1.0)
    return {
        "count": family_count + global_count,
        "reward_mean": (weight * float(family_entry.get("reward_mean") or 0.0))
        + ((1.0 - weight) * float(global_entry.get("reward_mean") or 0.0)),
        "promotion_rate": (weight * float(family_entry.get("promotion_rate") or 0.0))
        + ((1.0 - weight) * float(global_entry.get("promotion_rate") or 0.0)),
        "retirement_rate": (weight * float(family_entry.get("retirement_rate") or 0.0))
        + ((1.0 - weight) * float(global_entry.get("retirement_rate") or 0.0)),
    }


def _prior_entry_score(entry: Dict[str, Any], *, min_observations: int) -> float:
    if not entry:
        return 0.0
    count = int(entry.get("count") or 0)
    if count <= 0:
        return 0.0
    confidence = 1.0 - math.exp(-float(count) / float(max(1, min_observations)))
    reward_mean = float(entry.get("reward_mean") or 0.0)
    promotion_rate = float(entry.get("promotion_rate") or 0.0)
    retirement_rate = float(entry.get("retirement_rate") or 0.0)
    structural_bias = (0.35 * promotion_rate) - (0.25 * retirement_rate)
    return confidence * (reward_mean + structural_bias)


def _judge_prior_components(
    *,
    predicate: Dict[str, Any],
    family_stream_id: str,
    controller: Dict[str, Any] | None,
    config: AlphaLabConfig,
) -> Dict[str, float]:
    controller_cfg = _controller_config(config)
    min_observations = controller_cfg["judge_min_observations"]
    family_weight = controller_cfg["family_prior_weight"]
    clause_scores: List[float] = []
    field_scores: List[float] = []
    depth = str(len(_predicate_clauses(predicate)))
    global_depths, family_depths = _prior_bucket(controller, family_stream_id, "depths")
    depth_entry = _prior_entry_blend(
        global_entry=dict(global_depths.get(depth) or {}),
        family_entry=dict(family_depths.get(depth) or {}),
        family_weight=family_weight,
    )
    depth_score = _prior_entry_score(depth_entry, min_observations=min_observations)
    global_fields, family_fields = _prior_bucket(controller, family_stream_id, "fields")
    for field in [
        str(clause.get("field") or "").strip()
        for clause in _predicate_clauses(predicate)
        if str(clause.get("field") or "").strip()
    ]:
        field_entry = _prior_entry_blend(
            global_entry=dict(global_fields.get(field) or {}),
            family_entry=dict(family_fields.get(field) or {}),
            family_weight=family_weight,
        )
        score = _prior_entry_score(field_entry, min_observations=min_observations)
        if score != 0.0:
            field_scores.append(score)
    global_clauses, family_clauses = _prior_bucket(controller, family_stream_id, "clauses")
    for signature in _clause_signatures(predicate):
        clause_entry = _prior_entry_blend(
            global_entry=dict(global_clauses.get(signature) or {}),
            family_entry=dict(family_clauses.get(signature) or {}),
            family_weight=family_weight,
        )
        score = _prior_entry_score(clause_entry, min_observations=min_observations)
        if score != 0.0:
            clause_scores.append(score)
    field_mean = float(np.mean(field_scores)) if field_scores else 0.0
    clause_mean = float(np.mean(clause_scores)) if clause_scores else 0.0
    score_parts = [depth_score]
    if field_scores:
        score_parts.append(field_mean)
    if clause_scores:
        score_parts.append(clause_mean)
    judge_prior_score = float(np.mean(score_parts)) if score_parts else 0.0
    return {
        "judge_prior_score": judge_prior_score,
        "judge_depth_score": depth_score,
        "judge_field_score": field_mean,
        "judge_clause_score": clause_mean,
    }


def _controller_seed(
    *,
    family_stream_id: str,
    predicate: Dict[str, Any],
    controller: Dict[str, Any] | None,
    config: AlphaLabConfig,
) -> Dict[str, float | int | str]:
    node_key = _candidate_key(family_stream_id=family_stream_id, predicate=predicate)
    node = _controller_node(controller, family_stream_id, node_key)
    family_budget = _controller_family_budget(controller, family_stream_id)
    history_reward_mean = float(node.get("reward_mean") or 0.0)
    historical_visit_count = int(node.get("visits") or 0)
    exploration_bonus = float(_controller_config(config)["exploration_weight"]) / math.sqrt(float(historical_visit_count) + 1.0)
    judge_components = _judge_prior_components(
        predicate=predicate,
        family_stream_id=family_stream_id,
        controller=controller,
        config=config,
    )
    controller_cfg = _controller_config(config)
    seed_score = (
        (controller_cfg["history_weight"] * history_reward_mean)
        + (controller_cfg["judge_weight"] * float(judge_components["judge_prior_score"]))
        + exploration_bonus
    )
    if str(family_budget.get("status") or "").strip().lower() == "crowded":
        seed_score -= float(controller_cfg["crowded_seed_penalty"])
    return {
        "search_node_key": node_key,
        "historical_reward_mean": history_reward_mean,
        "historical_visit_count": historical_visit_count,
        "best_historical_reward": float(node.get("best_reward") or 0.0),
        "exploration_bonus": exploration_bonus,
        "controller_seed_score": seed_score,
        "crowded_family_status": str(family_budget.get("status") or "normal"),
        "crowded_family_trial_count": int(family_budget.get("trial_count") or 0),
        **judge_components,
    }


def _progressive_child_budget(
    *,
    parent_visits: int,
    config: AlphaLabConfig,
    crowded_family: bool = False,
) -> int:
    controller_cfg = _controller_config(config)
    base_children = max(1, controller_cfg["progressive_widening_base_children"])
    growth = max(0.0, controller_cfg["progressive_widening_growth"])
    child_budget = base_children + int(growth * math.sqrt(float(max(1, parent_visits))))
    if crowded_family:
        child_budget = int(math.ceil(float(child_budget) * max(0.1, controller_cfg["crowded_child_scale"])))
    return max(1, min(controller_cfg["max_children_per_parent"], child_budget))


def _field_signature(clause: Dict[str, Any]) -> str:
    explicit = str(clause.get("field_signature") or "").strip()
    if explicit:
        return explicit
    field = str(clause.get("field") or "").strip()
    op = str(clause.get("op") or "").strip()
    return f"{field}:{op}" if op else field


def _collect_predicate_value_buckets(
    records: Sequence[Dict[str, Any]],
) -> tuple[Dict[str, List[tuple[int, float]]], Dict[str, List[str | bool]]]:
    numeric_positions: Dict[str, List[tuple[int, float]]] = {}
    categorical_values: Dict[str, List[str | bool]] = {}
    for index, record in enumerate(records):
        predicate_input = record["predicate_input"]
        for key, value in predicate_input.items():
            if isinstance(value, bool):
                categorical_values.setdefault(key, []).append(value)
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                number = float(value)
                if math.isnan(number):
                    continue
                numeric_positions.setdefault(key, []).append((index, number))
                continue
            if isinstance(value, str):
                stripped = value.strip()
                if stripped:
                    categorical_values.setdefault(key, []).append(stripped)
    return numeric_positions, categorical_values


def _rank_numeric_fields(
    numeric_positions: Dict[str, List[tuple[int, float]]],
    *,
    max_fields: int,
) -> List[str]:
    ranked: List[tuple[str, float]] = []
    for key in sorted(numeric_positions):
        values = [value for _, value in numeric_positions[key]]
        quantiles = _numeric_field_quantiles(values)
        if quantiles is None:
            continue
        q25, _, q75 = quantiles
        ranked.append((key, abs(q75 - q25)))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return [key for key, _ in ranked[: max(1, max_fields)]]


def _rank_categorical_fields(
    categorical_values: Dict[str, List[str | bool]],
    *,
    max_fields: int,
    max_values: int,
) -> List[str]:
    ranked: List[tuple[str, int]] = []
    for key in sorted(categorical_values):
        values = categorical_values[key]
        distinct = {value for value in values}
        if len(distinct) <= 1 or len(distinct) > max_values:
            continue
        ranked.append((key, len(distinct)))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return [key for key, _ in ranked[: max(1, max_fields)]]


def _mid_percentile_ranks(values: Sequence[float]) -> np.ndarray:
    ordered = np.asarray(values, dtype=np.float64)
    if ordered.size <= 1:
        return np.full(ordered.size or 1, 0.5, dtype=np.float64)[: ordered.size]
    sort_order = np.argsort(ordered, kind="stable")
    sorted_values = ordered[sort_order]
    ranks = np.empty(sorted_values.size, dtype=np.float64)
    start = 0
    while start < sorted_values.size:
        end = start + 1
        while end < sorted_values.size and sorted_values[end] == sorted_values[start]:
            end += 1
        mid_rank = float(start + end) / 2.0 / float(sorted_values.size)
        ranks[sort_order[start:end]] = mid_rank
        start = end
    return ranks


def _augment_records(
    records: Sequence[Dict[str, Any]],
    *,
    config: AlphaLabConfig,
) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    predicate_cfg = _predicate_config(config)
    augmented = [
        {
            "evaluation": record["evaluation"],
            "predicate_input": dict(record["predicate_input"]),
        }
        for record in records
    ]
    feature_stats: Dict[str, Dict[str, Any]] = {}
    numeric_positions, categorical_values = _collect_predicate_value_buckets(augmented)
    numeric_fields = _rank_numeric_fields(numeric_positions, max_fields=predicate_cfg["max_numeric_fields"])
    numeric_values: Dict[str, List[float]] = {
        field: [value for _, value in numeric_positions.get(field, [])]
        for field in numeric_fields
    }
    rank_value_maps: Dict[str, Dict[int, float]] = {}
    for field in numeric_fields:
        values = numeric_values.get(field) or []
        if len(values) < 4:
            continue
        quantiles = _numeric_field_quantiles(values)
        if quantiles is None:
            continue
        feature_stats[field] = {
            "source": "raw",
            "value_kind": "numeric",
            "quantiles": {"q25": quantiles[0], "q50": quantiles[1], "q75": quantiles[2]},
        }
        rank_field = f"rank::{field}"
        positions = numeric_positions.get(field) or []
        ranks = _mid_percentile_ranks(values)
        rank_map: Dict[int, float] = {}
        for (record_index, _), rank in zip(positions, ranks, strict=False):
            number = float(rank)
            augmented[record_index]["predicate_input"][rank_field] = number
            rank_map[record_index] = number
        rank_value_maps[rank_field] = rank_map
        feature_stats[rank_field] = {
            "source": "derived_rank",
            "value_kind": "numeric",
            "base_field": field,
            "quantiles": {"q25": 0.25, "q50": 0.50, "q75": 0.75},
        }
    pairwise_fields = list(feature_stats.keys())
    ranked_base_fields = [field for field in numeric_fields if field in feature_stats][
        : max(1, predicate_cfg["max_pairwise_numeric_fields"])
    ]
    for idx, left in enumerate(ranked_base_fields):
        left_rank_field = f"rank::{left}"
        if left_rank_field not in feature_stats:
            continue
        left_map = rank_value_maps.get(left_rank_field) or {}
        for right in ranked_base_fields[idx + 1 :]:
            right_rank_field = f"rank::{right}"
            if right_rank_field not in feature_stats:
                continue
            right_map = rank_value_maps.get(right_rank_field) or {}
            spread_field = f"spread::{left}__minus__{right}"
            spread_values: List[float] = []
            common_indexes = sorted(set(left_map).intersection(right_map))
            for record_index in common_indexes:
                spread = float(left_map[record_index]) - float(right_map[record_index])
                augmented[record_index]["predicate_input"][spread_field] = spread
                spread_values.append(spread)
            quantiles = _numeric_field_quantiles(spread_values)
            if quantiles is None:
                continue
            feature_stats[spread_field] = {
                "source": "derived_spread",
                "value_kind": "numeric",
                "left_field": left,
                "right_field": right,
                "quantiles": {"q25": quantiles[0], "q50": quantiles[1], "q75": quantiles[2]},
            }
            pairwise_fields.append(spread_field)
    return augmented, feature_stats


def _single_clause_specs(
    records: Sequence[Dict[str, Any]],
    feature_stats: Dict[str, Dict[str, Any]],
    config: AlphaLabConfig,
) -> List[Dict[str, Any]]:
    predicate_cfg = _predicate_config(config)
    specs: List[Dict[str, Any]] = []
    numeric_positions, categorical_values = _collect_predicate_value_buckets(records)
    numeric_field_order = [
        field
        for field in (
            _rank_numeric_fields(numeric_positions, max_fields=predicate_cfg["max_numeric_fields"])
            + [key for key in sorted(feature_stats) if str(feature_stats[key].get("source") or "").startswith("derived_")]
        )
        if field in feature_stats and feature_stats[field].get("value_kind") == "numeric"
    ]
    seen_numeric: set[str] = set()
    for field in numeric_field_order:
        if field in seen_numeric:
            continue
        seen_numeric.add(field)
        quantiles = dict(feature_stats.get(field, {}).get("quantiles") or {})
        if not quantiles:
            continue
        q25 = float(quantiles.get("q25"))
        q50 = float(quantiles.get("q50"))
        q75 = float(quantiles.get("q75"))
        specs.append({"logic": "all", "clauses": [{"field": field, "field_signature": _field_signature({"field": field}), "op": "lte", "value": q25, "label": "q25_or_lower"}]})
        specs.append({"logic": "all", "clauses": [{"field": field, "field_signature": _field_signature({"field": field}), "op": "gte", "value": q75, "label": "q75_or_higher"}]})
        if q75 > q25 and q50 > q25:
            specs.append({
                "logic": "all",
                "clauses": [{
                    "field": field,
                    "field_signature": _field_signature({"field": field}),
                    "op": "between",
                    "value": [q25, q75],
                    "label": "mid_regime",
                }],
            })
    for field in _rank_categorical_fields(
        categorical_values,
        max_fields=predicate_cfg["max_categorical_fields"],
        max_values=predicate_cfg["max_categorical_values"],
    ):
        values = categorical_values.get(field) or []
        distinct = list(dict.fromkeys(values))
        for value in distinct[: predicate_cfg["max_categorical_values"]]:
            label = "true" if value is True else ("false" if value is False else str(value))
            specs.append({"logic": "all", "clauses": [{"field": field, "field_signature": _field_signature({"field": field}), "op": "eq", "value": value, "label": label}]})
    return specs


def _candidate_metrics(
    evaluation_rows: Sequence[PolicyEvaluation],
    *,
    config: AlphaLabConfig,
    base_payload: Dict[str, Any] | None,
    predicate: Dict[str, Any],
) -> Dict[str, Any]:
    predicate = _canonicalize_predicate(predicate)
    first = evaluation_rows[0]
    returns = np.asarray([float(_evaluation_value(row, "return_bps") or 0.0) for row in evaluation_rows], dtype=np.float64)
    recent_window = max(1, int(config.policy["recent_window_events"]))
    recent = returns[-recent_window:]
    event_count = int(len(returns))
    expectancy = float(np.mean(returns))
    median = float(np.median(returns))
    win_rate = float(np.mean(returns > 0.0))
    tail_10 = float(np.quantile(returns, 0.10))
    recent_expectancy = float(np.mean(recent))
    recent_win_rate = float(np.mean(recent > 0.0))
    sample_scale = max(1.0, float(config.evaluation["sample_scale"]))
    sample_component = 1.0 - math.exp(-float(event_count) / sample_scale)
    risk_scale = max(25.0, abs(tail_10))
    edge_component = max(0.0, min(1.5, expectancy / risk_scale))
    recent_component = max(0.0, min(1.5, recent_expectancy / risk_scale))
    tail_component = max(0.0, min(1.0, 1.0 - (max(0.0, -tail_10) / 200.0)))
    recent_weight = float(config.evaluation["recent_weight"])
    drift_penalty_ratio = float(config.evaluation["drift_penalty_ratio"])
    drift_status = "stable"
    if expectancy > 0.0 and recent_expectancy < (expectancy * drift_penalty_ratio):
        drift_status = "degrading"
    if recent_expectancy <= 0.0 and expectancy > 0.0:
        drift_status = "broken"
    drift_penalty = 1.0 if drift_status == "stable" else (0.7 if drift_status == "degrading" else 0.35)
    stability = (0.35 * win_rate) + (0.25 * recent_win_rate) + (0.40 * tail_component)
    significance_score = float(
        sample_component
        * ((1.0 - recent_weight) * edge_component + recent_weight * recent_component)
        * max(0.2, stability)
        * drift_penalty
    )
    clause_count = len(_predicate_clauses(predicate))
    support_ratio = 1.0
    edge_lift = 0.0
    recent_lift = 0.0
    base_event_count = event_count
    base_expectancy = expectancy
    base_recent = recent_expectancy
    base_significance = significance_score
    if base_payload is not None:
        base_event_count = max(1, int(base_payload.get("event_count") or 1))
        base_expectancy = float(base_payload.get("expectancy_bps") or 0.0)
        base_recent = float(base_payload.get("recent_expectancy_bps") or 0.0)
        base_significance = float(base_payload.get("significance_score") or 0.0)
        support_ratio = float(event_count) / float(base_event_count)
        edge_lift = expectancy - base_expectancy
        recent_lift = recent_expectancy - base_recent
        specificity_penalty = 1.0 / (1.0 + (0.22 * max(0, clause_count - 1)))
        support_penalty = max(0.35, math.sqrt(max(0.0, support_ratio)))
        significance_score *= specificity_penalty * support_penalty
    predicate_cfg = _predicate_config(config)
    min_events = max(1, int(config.policy["min_events_per_family"]))
    if clause_count > 0:
        min_events = max(predicate_cfg["min_events_per_predicate"], min_events // 2)
    min_expectancy = float(config.policy["min_expectancy_bps"])
    medium_threshold = float(config.policy["medium_significance_threshold"])
    min_lift = 0.0 if clause_count == 0 else predicate_cfg["min_edge_lift_bps"]
    status = "ignore"
    if (
        event_count >= min_events
        and expectancy >= min_expectancy
        and significance_score >= medium_threshold
        and (clause_count == 0 or (support_ratio >= predicate_cfg["min_support_ratio"] and recent_expectancy > 0.0 and edge_lift >= min_lift))
    ):
        status = "ready"
    elif event_count >= max(4, min_events // 2):
        status = "monitor"
    return {
        "candidate_key": _candidate_key(
            family_stream_id=_base_family_stream_id(first, config=config),
            predicate=predicate,
        ),
        "family_key": _candidate_key(
            family_stream_id=_base_family_stream_id(first, config=config),
            predicate=predicate,
        ),
        "family_stream_id": _base_family_stream_id(first, config=config),
        "indicator_type": _evaluation_value(first, "indicator_type"),
        "timeframe": _evaluation_value(first, "timeframe"),
        "approach_side": _evaluation_value(first, "approach_side"),
        "side": _evaluation_value(first, "side"),
        "stop_distance_pct": _evaluation_value(first, "stop_distance_pct"),
        "holding_hours": _evaluation_value(first, "holding_hours"),
        "event_count": event_count,
        "expectancy_bps": expectancy,
        "recent_expectancy_bps": recent_expectancy,
        "median_return_bps": median,
        "win_rate": win_rate,
        "recent_win_rate": recent_win_rate,
        "tail_10_bps": tail_10,
        "stability_score": float(stability),
        "significance_score": significance_score,
        "drift_status": drift_status,
        "status": status,
        "predicate": predicate,
        "predicate_summary": _predicate_summary(predicate),
        "predicate_clause_count": clause_count,
        "predicate_fields": [
            str(clause.get("field") or "")
            for clause in _predicate_clauses(predicate)
            if str(clause.get("field") or "").strip()
        ],
        "support_ratio": round(support_ratio, 6),
        "base_event_count": base_event_count,
        "base_expectancy_bps": base_expectancy,
        "base_recent_expectancy_bps": base_recent,
        "base_significance_score": base_significance,
        "edge_lift_bps": edge_lift,
        "recent_lift_bps": recent_lift,
        "search_depth": clause_count,
        "operative_label": (
            f"{_evaluation_value(first, 'indicator_type')} {_evaluation_value(first, 'timeframe')} | {_predicate_summary(predicate)}"
            if clause_count > 0
            else f"{_evaluation_value(first, 'indicator_type')} {_evaluation_value(first, 'timeframe')}"
        ),
    }


def _candidate_projection(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "candidate_key": payload.get("candidate_key"),
        "family_key": payload.get("family_key"),
        "family_stream_id": payload.get("family_stream_id"),
        "indicator_type": payload.get("indicator_type"),
        "timeframe": payload.get("timeframe"),
        "approach_side": payload.get("approach_side"),
        "side": payload.get("side"),
        "stop_distance_pct": payload.get("stop_distance_pct"),
        "holding_hours": payload.get("holding_hours"),
        "status": payload.get("status"),
        "event_count": payload.get("event_count"),
        "expectancy_bps": payload.get("expectancy_bps"),
        "recent_expectancy_bps": payload.get("recent_expectancy_bps"),
        "significance_score": payload.get("significance_score"),
        "drift_status": payload.get("drift_status"),
        "predicate": dict(payload.get("predicate") or {}),
        "predicate_summary": payload.get("predicate_summary"),
        "predicate_clause_count": payload.get("predicate_clause_count"),
        "predicate_fields": list(payload.get("predicate_fields") or []),
        "support_ratio": payload.get("support_ratio"),
        "edge_lift_bps": payload.get("edge_lift_bps"),
        "recent_lift_bps": payload.get("recent_lift_bps"),
        "search_depth": payload.get("search_depth"),
        "search_pressure_score": payload.get("search_pressure_score"),
        "search_node_key": payload.get("search_node_key"),
        "historical_reward_mean": payload.get("historical_reward_mean"),
        "historical_visit_count": payload.get("historical_visit_count"),
        "best_historical_reward": payload.get("best_historical_reward"),
        "judge_prior_score": payload.get("judge_prior_score"),
        "judge_depth_score": payload.get("judge_depth_score"),
        "judge_field_score": payload.get("judge_field_score"),
        "judge_clause_score": payload.get("judge_clause_score"),
        "exploration_bonus": payload.get("exploration_bonus"),
        "controller_score": payload.get("controller_score"),
        "operative_label": payload.get("operative_label"),
    }


def _controller_score_from_payload(payload: Dict[str, Any], config: AlphaLabConfig) -> float:
    controller_cfg = _controller_config(config)
    quality = (
        (0.55 * float(payload.get("significance_score") or 0.0))
        + (0.20 * _clamp(float(payload.get("recent_expectancy_bps") or 0.0) / 20.0, -1.5, 2.0))
        + (0.15 * _clamp(float(payload.get("edge_lift_bps") or 0.0) / 10.0, -1.0, 1.5))
        + (0.10 * _clamp(float(payload.get("support_ratio") or 0.0), 0.0, 1.0))
    )
    return float(
        quality
        + (controller_cfg["history_weight"] * float(payload.get("historical_reward_mean") or 0.0))
        + (controller_cfg["judge_weight"] * float(payload.get("judge_prior_score") or 0.0))
        + float(payload.get("exploration_bonus") or 0.0)
    )


def _predicate_payload(
    *,
    records: Sequence[Dict[str, Any]],
    predicate: Dict[str, Any],
    config: AlphaLabConfig,
    base_payload: Dict[str, Any],
    matched_indices: Sequence[int] | None = None,
    record_evaluations: Sequence[PolicyEvaluation] | None = None,
) -> Dict[str, Any] | None:
    if matched_indices is not None and record_evaluations is not None:
        matched = [record_evaluations[index] for index in matched_indices]
    else:
        matched = [
            record["evaluation"]
            for record in records
            if _matches_predicate(predicate, record["predicate_input"])
        ]
    if not matched:
        return None
    return _candidate_metrics(matched, config=config, base_payload=base_payload, predicate=predicate)


def _eligible_predicate_payload(
    payload: Dict[str, Any] | None,
    *,
    config: AlphaLabConfig,
    pairwise: bool = False,
    min_support_ratio: float | None = None,
    min_lift_bps: float | None = None,
) -> bool:
    if payload is None:
        return False
    predicate_cfg = _predicate_config(config)
    support_floor = float(predicate_cfg["min_support_ratio"] if min_support_ratio is None else min_support_ratio)
    min_lift = float(
        (predicate_cfg["min_pairwise_lift_bps"] if pairwise else predicate_cfg["min_edge_lift_bps"])
        if min_lift_bps is None
        else min_lift_bps
    )
    return (
        int(payload.get("event_count") or 0) >= predicate_cfg["min_events_per_predicate"]
        and float(payload.get("support_ratio") or 0.0) >= support_floor
        and float(payload.get("expectancy_bps") or 0.0) > 0.0
        and float(payload.get("recent_expectancy_bps") or 0.0) > 0.0
        and float(payload.get("edge_lift_bps") or 0.0) >= min_lift
    )


def _combine_predicates(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any] | None:
    clauses = _predicate_clauses(left) + _predicate_clauses(right)
    field_signatures = [_field_signature(clause) for clause in clauses]
    if len(field_signatures) != len(set(field_signatures)):
        return None
    return _canonicalize_predicate({"logic": "all", "clauses": clauses})


def _intersect_sorted_indices(left: Sequence[int], right: Sequence[int]) -> tuple[int, ...]:
    intersection: List[int] = []
    left_index = 0
    right_index = 0
    left_size = len(left)
    right_size = len(right)
    while left_index < left_size and right_index < right_size:
        left_value = int(left[left_index])
        right_value = int(right[right_index])
        if left_value == right_value:
            intersection.append(left_value)
            left_index += 1
            right_index += 1
        elif left_value < right_value:
            left_index += 1
        else:
            right_index += 1
    return tuple(intersection)


def _candidate_sort_key(item: Dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(item.get("status")) != "ready",
        -float(item.get("controller_score") or item.get("controller_seed_score") or 0.0),
        -float(item.get("significance_score") or 0.0),
        -float(item.get("recent_expectancy_bps") or 0.0),
        -float(item.get("edge_lift_bps") or 0.0),
        -float(item.get("judge_prior_score") or 0.0),
        -int(item.get("event_count") or 0),
        int(item.get("predicate_clause_count") or 0),
        str(item.get("predicate_summary") or ""),
    )


def _rejection_reason(
    payload: Dict[str, Any],
    config: AlphaLabConfig,
    *,
    pairwise: bool,
    min_support_ratio: float | None = None,
    min_lift_bps: float | None = None,
) -> str:
    predicate_cfg = _predicate_config(config)
    min_events = predicate_cfg["min_events_per_predicate"]
    if int(payload.get("event_count") or 0) < min_events:
        return f"event_count<{min_events}"
    support_floor = float(predicate_cfg["min_support_ratio"] if min_support_ratio is None else min_support_ratio)
    if float(payload.get("support_ratio") or 0.0) < support_floor:
        return f"support_ratio<{support_floor:.2f}"
    if float(payload.get("expectancy_bps") or 0.0) <= 0.0:
        return "expectancy_non_positive"
    if float(payload.get("recent_expectancy_bps") or 0.0) <= 0.0:
        return "recent_expectancy_non_positive"
    min_lift = float(
        (predicate_cfg["min_pairwise_lift_bps"] if pairwise else predicate_cfg["min_edge_lift_bps"])
        if min_lift_bps is None
        else min_lift_bps
    )
    if float(payload.get("edge_lift_bps") or 0.0) < min_lift:
        return f"edge_lift<{min_lift:.1f}"
    return "gated_by_rank"


def _discover_base_candidates(
    evaluation_rows: Sequence[PolicyEvaluation],
    *,
    config: AlphaLabConfig,
    controller: Dict[str, Any] | None = None,
    predicate_input_cache: Dict[str, Dict[str, float | str | bool | None]] | None = None,
) -> tuple[List[Dict[str, Any]], Dict[str, Any], List[Dict[str, Any]]]:
    base_payload = _candidate_metrics(evaluation_rows, config=config, base_payload=None, predicate={"logic": "all", "clauses": []})
    predicate_inputs = predicate_input_cache or {}
    records = [
        {
            "evaluation": row,
            "predicate_input": dict(
                predicate_inputs.get(str(_evaluation_value(row, "event_key") or "")) or _predicate_input(row)
            ),
        }
        for row in evaluation_rows
    ]
    records, feature_stats = _augment_records(records, config=config)
    record_evaluations = [record["evaluation"] for record in records]
    predicate_cfg = _predicate_config(config)
    controller_cfg = _controller_config(config)
    family_stream_id = _base_family_stream_id(evaluation_rows[0], config=config)
    family_budget = _controller_family_budget(controller, family_stream_id)
    crowded_family = str(family_budget.get("status") or "").strip().lower() == "crowded"
    support_ratio_floor = float(predicate_cfg["min_support_ratio"])
    min_lift_bump = 0.0
    if crowded_family:
        support_ratio_floor += float(controller_cfg["crowded_support_ratio_bump"])
        min_lift_bump = float(controller_cfg["crowded_min_lift_bps_bump"])
    base_seed = _controller_seed(
        family_stream_id=family_stream_id,
        predicate={"logic": "all", "clauses": []},
        controller=controller,
        config=config,
    )
    base_payload.update(base_seed)
    base_payload["controller_score"] = _controller_score_from_payload(base_payload, config)
    primitive_specs = _single_clause_specs(records, feature_stats, config)
    frontier: List[Dict[str, Any]] = [base_payload]
    combined: Dict[str, Dict[str, Any]] = {str(base_payload["candidate_key"]): base_payload}
    rejected_candidates: List[Dict[str, Any]] = []
    predicate_match_cache: Dict[str, tuple[int, ...]] = {
        str(base_payload["candidate_key"]): tuple(range(len(records)))
    }
    evaluated_predicates = 0
    accepted_predicates = 1
    max_depth = max(1, predicate_cfg["max_clause_depth"])
    primitive_match_cache: Dict[str, tuple[int, ...]] = {}
    for primitive in primitive_specs:
        primitive_key = _candidate_key(
            family_stream_id=family_stream_id,
            predicate=primitive,
        )
        primitive_match_cache[primitive_key] = tuple(
            index
            for index, record in enumerate(records)
            if _matches_predicate(primitive, record["predicate_input"])
        )
    for depth in range(1, max_depth + 1):
        expansions: List[Dict[str, Any]] = []
        expansion_budget = max(1, predicate_cfg["max_expansions_per_depth"])
        if crowded_family:
            expansion_budget = max(
                1,
                int(math.ceil(float(expansion_budget) * max(0.1, controller_cfg["crowded_expansion_scale"]))),
            )
        for parent in frontier:
            parent_predicate = dict(parent.get("predicate") or {})
            parent_key = str(parent.get("candidate_key") or "")
            parent_match_indices = predicate_match_cache.get(parent_key, tuple(range(len(records))))
            parent_field_signatures = {
                _field_signature(clause)
                for clause in _predicate_clauses(parent_predicate)
            }
            parent_node = _controller_node(controller, family_stream_id, str(parent.get("candidate_key") or ""))
            child_budget = _progressive_child_budget(
                parent_visits=int(parent_node.get("visits") or parent.get("historical_visit_count") or 0),
                config=config,
                crowded_family=crowded_family,
            )
            ranked_specs: List[tuple[tuple[Any, ...], Dict[str, Any], Dict[str, Any], tuple[int, ...]]] = []
            for primitive in primitive_specs:
                primitive_clause = list(primitive.get("clauses") or [None])[0]
                if primitive_clause is None:
                    continue
                primitive_signature = _field_signature(primitive_clause)
                if primitive_signature in parent_field_signatures:
                    continue
                combined_predicate = _combine_predicates(parent_predicate, primitive)
                if combined_predicate is None:
                    continue
                candidate_key = _candidate_key(
                    family_stream_id=family_stream_id,
                    predicate=combined_predicate,
                )
                if candidate_key in combined:
                    continue
                primitive_key = _candidate_key(
                    family_stream_id=family_stream_id,
                    predicate=primitive,
                )
                matched_indices = _intersect_sorted_indices(
                    parent_match_indices,
                    primitive_match_cache.get(primitive_key, ()),
                )
                if not matched_indices:
                    continue
                seed = _controller_seed(
                    family_stream_id=family_stream_id,
                    predicate=combined_predicate,
                    controller=controller,
                    config=config,
                )
                ranked_specs.append(
                    (
                        (
                            -float(seed.get("controller_seed_score") or 0.0),
                            -float(seed.get("judge_prior_score") or 0.0),
                            str(_predicate_summary(combined_predicate)),
                        ),
                        combined_predicate,
                        seed,
                        matched_indices,
                    )
                )
            ranked_specs.sort(key=lambda item: item[0])
            for _, combined_predicate, seed, matched_indices in ranked_specs[:child_budget]:
                evaluated_predicates += 1
                payload = _predicate_payload(
                    records=records,
                    predicate=combined_predicate,
                    config=config,
                    base_payload=base_payload,
                    matched_indices=matched_indices,
                    record_evaluations=record_evaluations,
                )
                if payload is None:
                    continue
                payload.update(seed)
                payload["search_iteration"] = depth
                payload["search_parent_candidate_key"] = parent.get("candidate_key")
                payload["controller_score"] = _controller_score_from_payload(payload, config)
                min_lift = float(
                    (predicate_cfg["min_pairwise_lift_bps"] if depth >= 2 else predicate_cfg["min_edge_lift_bps"])
                    + min_lift_bump
                )
                eligible = _eligible_predicate_payload(
                    payload,
                    config=config,
                    pairwise=depth >= 2,
                    min_support_ratio=support_ratio_floor,
                    min_lift_bps=min_lift,
                )
                if eligible:
                    expansions.append(payload)
                    combined[str(payload.get("candidate_key") or candidate_key)] = payload
                    predicate_match_cache[str(payload.get("candidate_key") or candidate_key)] = matched_indices
                    accepted_predicates += 1
                elif len(rejected_candidates) < max(1, predicate_cfg["max_rejected_candidates"]):
                    rejected_candidates.append(
                        {
                            **_candidate_projection(payload),
                            "reason": _rejection_reason(
                                payload,
                                config,
                                pairwise=depth >= 2,
                                min_support_ratio=support_ratio_floor,
                                min_lift_bps=min_lift,
                            ),
                            "search_iteration": depth,
                        }
                    )
                if evaluated_predicates >= expansion_budget * max_depth * max(1, predicate_cfg["beam_width"]):
                    break
            if evaluated_predicates >= expansion_budget * max_depth * max(1, predicate_cfg["beam_width"]):
                break
        expansions.sort(key=_candidate_sort_key)
        frontier = expansions[: max(1, predicate_cfg["beam_width"])]
        if not frontier:
            break
    out = list(combined.values())
    accepted_non_base = max(1, accepted_predicates - 1)
    search_pressure_score = float(evaluated_predicates) / float(accepted_non_base)
    for item in out:
        item["search_pressure_score"] = round(search_pressure_score, 6)
        if "controller_score" not in item:
            item["controller_score"] = _controller_score_from_payload(item, config)
    out.sort(key=_candidate_sort_key)
    diagnostics = {
        "primitive_clause_count": len(primitive_specs),
        "feature_stat_count": len(feature_stats),
        "evaluated_predicate_count": evaluated_predicates,
        "accepted_predicate_count": accepted_predicates,
        "search_pressure_score": round(search_pressure_score, 6),
        "beam_width": predicate_cfg["beam_width"],
        "max_clause_depth": predicate_cfg["max_clause_depth"],
        "top_search_fields": list(feature_stats.keys())[:12],
        "search_controller": {
            "history_backed_family": bool(_controller_family_nodes(controller, family_stream_id)),
            "crowded_family": crowded_family,
            "crowded_family_trial_count": int(family_budget.get("trial_count") or 0),
            "progressive_widening_base_children": controller_cfg["progressive_widening_base_children"],
            "progressive_widening_growth": controller_cfg["progressive_widening_growth"],
            "crowded_child_scale": controller_cfg["crowded_child_scale"],
            "crowded_expansion_scale": controller_cfg["crowded_expansion_scale"],
            "crowded_support_ratio_bump": controller_cfg["crowded_support_ratio_bump"],
            "crowded_min_lift_bps_bump": controller_cfg["crowded_min_lift_bps_bump"],
            "crowded_seed_penalty": controller_cfg["crowded_seed_penalty"],
            "family_prior_weight": controller_cfg["family_prior_weight"],
            "judge_weight": controller_cfg["judge_weight"],
            "history_weight": controller_cfg["history_weight"],
            "exploration_weight": controller_cfg["exploration_weight"],
        },
    }
    rejected_candidates.sort(
        key=lambda item: (
            -float(item.get("controller_score") or item.get("controller_seed_score") or 0.0),
            -float(item.get("significance_score") or 0.0),
            -float(item.get("recent_expectancy_bps") or 0.0),
            -float(item.get("edge_lift_bps") or 0.0),
        )
    )
    return out[: predicate_cfg["max_candidates_per_base"]], diagnostics, rejected_candidates[: predicate_cfg["max_rejected_candidates"]]


def _score_family_batch(
    family_batches: Sequence[tuple[str, Sequence[Any]]],
    *,
    config: AlphaLabConfig,
    controller: Dict[str, Any] | None,
) -> Dict[str, Any]:
    candidate_families: List[Dict[str, Any]] = []
    rejected_candidates: List[Dict[str, Any]] = []
    diagnostics = {
        "base_family_count": len(family_batches),
        "primitive_clause_count": 0,
        "feature_stat_count": 0,
        "evaluated_predicate_count": 0,
        "accepted_predicate_count": 0,
    }
    for _, rows in family_batches:
        ordered_rows = sorted(rows, key=lambda item: int(_evaluation_value(item, "event_timestamp_ms") or 0))
        family_candidates, family_diagnostics, family_rejections = _discover_base_candidates(
            ordered_rows,
            config=config,
            controller=controller,
            predicate_input_cache=None,
        )
        candidate_families.extend(family_candidates)
        rejected_candidates.extend(family_rejections)
        diagnostics["primitive_clause_count"] += int(family_diagnostics.get("primitive_clause_count") or 0)
        diagnostics["feature_stat_count"] += int(family_diagnostics.get("feature_stat_count") or 0)
        diagnostics["evaluated_predicate_count"] += int(family_diagnostics.get("evaluated_predicate_count") or 0)
        diagnostics["accepted_predicate_count"] += int(family_diagnostics.get("accepted_predicate_count") or 0)
    return {
        "candidate_families": candidate_families,
        "rejected_candidates": rejected_candidates,
        "diagnostics": diagnostics,
    }


def _chunk_family_batches(
    grouped_items: Sequence[tuple[str, Sequence[PolicyEvaluation]]],
    *,
    worker_count: int,
    batch_factor: int,
) -> List[List[tuple[str, Sequence[PolicyEvaluation]]]]:
    if not grouped_items:
        return []
    batch_count = max(worker_count, worker_count * max(1, batch_factor))
    batch_size = max(1, math.ceil(len(grouped_items) / float(batch_count)))
    return [
        list(grouped_items[index : index + batch_size])
        for index in range(0, len(grouped_items), batch_size)
    ]


def _compact_parallel_row(
    evaluation: PolicyEvaluation,
    *,
    predicate_input: Dict[str, float | str | bool | None],
) -> Dict[str, Any]:
    return {
        "event_key": _evaluation_value(evaluation, "event_key"),
        "event_timestamp_ms": int(_evaluation_value(evaluation, "event_timestamp_ms") or 0),
        "indicator_type": _evaluation_value(evaluation, "indicator_type"),
        "timeframe": _evaluation_value(evaluation, "timeframe"),
        "approach_side": _evaluation_value(evaluation, "approach_side"),
        "side": _evaluation_value(evaluation, "side"),
        "stop_distance_pct": float(_evaluation_value(evaluation, "stop_distance_pct") or 0.0),
        "holding_hours": int(_evaluation_value(evaluation, "holding_hours") or 0),
        "return_bps": float(_evaluation_value(evaluation, "return_bps") or 0.0),
        "predicate_input": dict(predicate_input),
    }


def score_candidate_families(
    evaluations: Sequence[PolicyEvaluation],
    config: AlphaLabConfig,
    controller: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if not evaluations:
        return {
            "evaluated_event_count": 0,
            "family_count": 0,
            "ready_family_count": 0,
            "validation_state": "calibrating",
            "candidate_families": [],
            "rejected_candidates": [],
            "search_diagnostics": {},
            "feature_quantiles": {},
        }
    event_feature_rows: Dict[str, Dict[str, Any]] = {}
    predicate_input_cache: Dict[str, Dict[str, float | str | bool | None]] = {}
    grouped: Dict[str, List[PolicyEvaluation]] = {}
    for row in evaluations:
        grouped.setdefault(_base_family_stream_id(row, config=config), []).append(row)
        event_key = str(_evaluation_value(row, "event_key") or "")
        if event_key not in event_feature_rows:
            event_feature_rows[event_key] = {
                **dict(_evaluation_value(row, "feature_snapshot", {}) or {}),
                **dict(_evaluation_value(row, "event_context", {}) or {}),
            }
        if event_key not in predicate_input_cache:
            predicate_input_cache[event_key] = _predicate_input(row)
    feature_quantiles = _feature_quantiles(list(event_feature_rows.values()))
    candidate_families: List[Dict[str, Any]] = []
    rejected_candidates: List[Dict[str, Any]] = []
    parallel_cfg = _parallel_scoring_config(config)
    grouped_items = sorted(grouped.items(), key=lambda item: item[0])
    parallel_workers = min(parallel_cfg["parallel_family_workers"], len(grouped_items))
    parallel_enabled = parallel_workers > 1 and len(grouped_items) >= parallel_cfg["parallel_min_family_count"]
    aggregate_diagnostics = {
        "base_family_count": len(grouped),
        "primitive_clause_count": 0,
        "feature_stat_count": 0,
        "evaluated_predicate_count": 0,
        "accepted_predicate_count": 0,
        "max_clause_depth": int(_predicate_config(config)["max_clause_depth"]),
        "beam_width": int(_predicate_config(config)["beam_width"]),
        "search_controller": dict(((controller or {}).get("judge_prior") or {}).get("summary") or {}),
        "parallel_enabled": parallel_enabled,
        "parallel_workers": parallel_workers if parallel_enabled else 1,
        "parallel_batches": 0,
        "parallel_runtime": "serial",
    }

    def _score_serial_rows() -> None:
        for _, rows in grouped_items:
            ordered_rows = sorted(rows, key=lambda item: int(_evaluation_value(item, "event_timestamp_ms") or 0))
            family_candidates, diagnostics, family_rejections = _discover_base_candidates(
                ordered_rows,
                config=config,
                controller=controller,
                predicate_input_cache=predicate_input_cache,
            )
            candidate_families.extend(family_candidates)
            rejected_candidates.extend(family_rejections)
            aggregate_diagnostics["primitive_clause_count"] += int(diagnostics.get("primitive_clause_count") or 0)
            aggregate_diagnostics["feature_stat_count"] += int(diagnostics.get("feature_stat_count") or 0)
            aggregate_diagnostics["evaluated_predicate_count"] += int(diagnostics.get("evaluated_predicate_count") or 0)
            aggregate_diagnostics["accepted_predicate_count"] += int(diagnostics.get("accepted_predicate_count") or 0)

    if parallel_enabled:
        grouped_compact = [
            (
                family_id,
                [
                    _compact_parallel_row(
                        row,
                        predicate_input=predicate_input_cache.get(str(_evaluation_value(row, "event_key") or ""), {}),
                    )
                    for row in rows
                ],
            )
            for family_id, rows in grouped_items
        ]
        family_batches = _chunk_family_batches(
            grouped_compact,
            worker_count=parallel_workers,
            batch_factor=parallel_cfg["parallel_batch_factor"],
        )
        aggregate_diagnostics["parallel_batches"] = len(family_batches)
        timeout_sec = parallel_cfg["parallel_scoring_timeout_sec"]
        try:
            with ProcessPoolExecutor(
                max_workers=parallel_workers,
                mp_context=multiprocessing.get_context("spawn"),
            ) as executor:
                futures = [
                    executor.submit(
                        _score_family_batch,
                        batch,
                        config=config,
                        controller=controller,
                    )
                    for batch in family_batches
                ]
                done, not_done = wait(futures, timeout=timeout_sec, return_when=ALL_COMPLETED)
                if not_done:
                    for future in not_done:
                        future.cancel()
                    raise TimeoutError(
                        f"parallel candidate scoring exceeded {timeout_sec}s across {len(family_batches)} batches"
                    )
                for future in done:
                    payload = future.result()
                    candidate_families.extend(list(payload.get("candidate_families") or []))
                    rejected_candidates.extend(list(payload.get("rejected_candidates") or []))
                    diagnostics = dict(payload.get("diagnostics") or {})
                    aggregate_diagnostics["primitive_clause_count"] += int(diagnostics.get("primitive_clause_count") or 0)
                    aggregate_diagnostics["feature_stat_count"] += int(diagnostics.get("feature_stat_count") or 0)
                    aggregate_diagnostics["evaluated_predicate_count"] += int(diagnostics.get("evaluated_predicate_count") or 0)
                    aggregate_diagnostics["accepted_predicate_count"] += int(diagnostics.get("accepted_predicate_count") or 0)
            aggregate_diagnostics["parallel_runtime"] = "process_pool"
        except (OSError, PermissionError) as exc:
            aggregate_diagnostics["parallel_runtime"] = "serial_fallback"
            aggregate_diagnostics["parallel_fallback_reason"] = str(exc).strip() or exc.__class__.__name__
            _score_serial_rows()
    else:
        _score_serial_rows()
    aggregate_diagnostics["search_controller"]["history_backed_family_count"] = sum(
        1
        for family_id in grouped
        if _controller_family_nodes(controller, family_id)
    )
    candidate_families.sort(
        key=_candidate_sort_key
    )
    ready_family_count = sum(1 for row in candidate_families if row["status"] == "ready")
    min_ready_families = int(config.policy["min_ready_families"])
    min_ready_events = int(config.policy["min_ready_events"])
    validation_state = (
        "candidate_ready"
        if len(evaluations) >= min_ready_events and ready_family_count >= min_ready_families
        else "calibrating"
    )
    return {
        "evaluated_event_count": len({str(_evaluation_value(row, "event_key") or "") for row in evaluations}),
        "evaluation_count": len(evaluations),
        "family_count": len(candidate_families),
        "ready_family_count": ready_family_count,
        "validation_state": validation_state,
        "candidate_families": candidate_families,
        "rejected_candidates": rejected_candidates[: max(1, _predicate_config(config)["max_rejected_candidates"])],
        "search_diagnostics": aggregate_diagnostics,
        "feature_quantiles": feature_quantiles,
    }


def _rank_value_from_quantiles(value: float, quantiles: Dict[str, Any]) -> float:
    q25 = float(quantiles.get("q25") or 0.0)
    q50 = float(quantiles.get("q50") or q25)
    q75 = float(quantiles.get("q75") or q50)
    number = float(value)
    if q75 <= q25:
        return 0.5
    if number <= q25:
        return 0.125
    if number >= q75:
        return 0.875
    if number <= q50 and q50 > q25:
        return 0.25 + (0.25 * ((number - q25) / (q50 - q25)))
    if q75 > q50:
        return 0.50 + (0.25 * ((number - q50) / (q75 - q50)))
    return 0.5


def _augment_live_values(
    values: Dict[str, float | str | bool | None],
    *,
    feature_quantiles: Dict[str, Dict[str, Any]],
) -> Dict[str, float | str | bool | None]:
    payload = dict(values)
    for field, quantiles in feature_quantiles.items():
        if field.startswith("rank::") or field.startswith("spread::"):
            continue
        base_value = payload.get(field)
        if isinstance(base_value, (int, float)) and not isinstance(base_value, bool):
            payload[f"rank::{field}"] = _rank_value_from_quantiles(float(base_value), quantiles)
    rank_keys = [key for key in payload if key.startswith("rank::")]
    for idx, left in enumerate(rank_keys):
        left_value = payload.get(left)
        if not isinstance(left_value, (int, float)) or isinstance(left_value, bool):
            continue
        left_base = left.split("rank::", 1)[1]
        for right in rank_keys[idx + 1 :]:
            right_value = payload.get(right)
            if not isinstance(right_value, (int, float)) or isinstance(right_value, bool):
                continue
            right_base = right.split("rank::", 1)[1]
            payload[f"spread::{left_base}__minus__{right_base}"] = float(left_value) - float(right_value)
    return payload


def _live_context(level: Dict[str, Any], current_snapshot: Dict[str, Any]) -> Dict[str, float | str | bool | None]:
    payload: Dict[str, float | str | bool | None] = {}
    for key, value in current_snapshot.items():
        normalized = _normalize_predicate_value(value)
        if normalized is not None:
            payload[str(key)] = normalized
    for key, value in _event_context(level, touched_at_ms=int(level.get("touched_at_ms") or 0)).items():
        normalized = _normalize_predicate_value(value)
        if normalized is not None:
            payload[str(key)] = normalized
    return payload


def build_live_registry(
    *,
    inputs: PolicyInputSet,
    family_summary: Dict[str, Any],
    config: AlphaLabConfig,
) -> List[Dict[str, Any]]:
    current_price = inputs.current_price
    if current_price is None:
        return []
    families = family_summary.get("candidate_families", []) or []
    if not families:
        return []
    max_distance_bps = float(config.policy["max_registry_distance_bps"])
    wake_distance_bps = float(config.policy["wake_distance_bps"])
    trigger_zone_bps = float(config.policy["trigger_zone_bps"])
    high_threshold = float(config.policy["high_significance_threshold"])
    medium_threshold = float(config.policy["medium_significance_threshold"])
    feature_quantiles = dict(family_summary.get("feature_quantiles") or {})
    rows: List[Dict[str, Any]] = []
    for level in inputs.active_levels:
        level_price = float(level["price"])
        if level_price <= 0.0:
            continue
        raw_distance_bps = ((float(current_price) / level_price) - 1.0) * 10_000.0
        proximity_bps = abs(raw_distance_bps)
        if proximity_bps > max_distance_bps:
            continue
        approach_side = "from_above" if raw_distance_bps >= 0.0 else "from_below"
        live_values = _augment_live_values(
            _live_context(level, inputs.current_feature_snapshot),
            feature_quantiles=feature_quantiles,
        )
        candidates = [
            row for row in families
            if row.get("indicator_type") == level.get("indicator_type")
            and row.get("timeframe") == level.get("timeframe")
            and row.get("approach_side") == approach_side
            and _matches_predicate(dict(row.get("predicate") or {}), live_values)
        ]
        if not candidates:
            continue
        best_row = max(
            candidates,
            key=lambda item: (
                float(item.get("significance_score") or 0.0),
                float(item.get("controller_score") or 0.0),
                float(item.get("judge_prior_score") or 0.0),
                float(item.get("recent_expectancy_bps") or 0.0),
                -int(item.get("predicate_clause_count") or 0),
            ),
        )
        significance = float(best_row.get("significance_score") or 0.0)
        if significance >= high_threshold:
            significance_band = "high"
        elif significance >= medium_threshold:
            significance_band = "medium"
        else:
            significance_band = "monitor"
        if proximity_bps <= trigger_zone_bps:
            trigger_state = render_trigger_state(config, "trigger")
        elif proximity_bps <= wake_distance_bps:
            trigger_state = render_trigger_state(config, "setup")
        else:
            trigger_state = render_trigger_state(config, "monitor")
        rationale = [
            f"{best_row['indicator_type']} {best_row['timeframe']} {approach_side} expectancy {best_row['expectancy_bps']:.1f} bps across {best_row['event_count']} events.",
            f"Predicate: {best_row['predicate_summary']}.",
            f"Lift vs base: {best_row['edge_lift_bps']:.1f} bps, drift {best_row['drift_status']}.",
            (
                f"Judge prior {float(best_row.get('judge_prior_score') or 0.0):.3f}, "
                f"history mean {float(best_row.get('historical_reward_mean') or 0.0):.3f} over "
                f"{int(best_row.get('historical_visit_count') or 0)} visits."
            ),
            f"Current proximity {proximity_bps:.1f} bps.",
        ]
        rows.append(
            {
                "registry_key": stable_key("live_event", level.get("level_id"), best_row.get("candidate_key"), int(inputs.as_of_ms)),
                "level_id": level.get("level_id"),
                "indicator_type": level.get("indicator_type"),
                "timeframe": level.get("timeframe"),
                "exchange": level.get("exchange"),
                "price": level_price,
                "naked": bool(level.get("naked", False)),
                "touched_at_ms": level.get("touched_at_ms"),
                "metadata": level.get("metadata") or {},
                "approach_side": approach_side,
                "recommended_side": "long" if approach_side == "from_above" else "short",
                "current_price": float(current_price),
                "proximity_bps": float(proximity_bps),
                "signed_distance_bps": float(raw_distance_bps),
                "trigger_state": trigger_state,
                "significance_score": significance,
                "significance_band": significance_band,
                "candidate_key": best_row.get("candidate_key"),
                "family_stream_id": best_row.get("family_stream_id"),
                "predicate_summary": best_row.get("predicate_summary"),
                "operative_label": best_row.get("operative_label"),
                "judge_prior_score": best_row.get("judge_prior_score"),
                "historical_reward_mean": best_row.get("historical_reward_mean"),
                "historical_visit_count": best_row.get("historical_visit_count"),
                "controller_score": best_row.get("controller_score"),
                "family_summary": best_row,
                "live_context": {
                    "feature_snapshot": inputs.current_feature_snapshot,
                    "predicate_input": live_values,
                },
                "rationale": rationale,
            }
        )
    rows.sort(
        key=lambda row: (
            {
                "trigger": 0,
                "trigger": 0,
                "setup": 1,
                "setup": 1,
                "monitor": 2,
            }.get(str(row.get("trigger_state")), 3),
            {"high": 0, "medium": 1, "monitor": 2}.get(str(row.get("significance_band")), 3),
            abs(float(row.get("proximity_bps") or 0.0)),
            -float(row.get("significance_score") or 0.0),
            -float(row.get("controller_score") or 0.0),
            len(str(row.get("predicate_summary") or "")),
        )
    )
    limit = int(config.output.get("max_live_registry_rows", 16))
    return rows[: max(1, limit)]


def evaluations_to_rows(evaluations: Iterable[PolicyEvaluation]) -> List[Dict[str, Any]]:
    return [asdict(row) for row in evaluations]


def events_to_rows(events: Iterable[EventObservation]) -> List[Dict[str, Any]]:
    return [asdict(row) for row in events]
