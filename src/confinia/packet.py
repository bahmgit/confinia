from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence

from .db import latest_packet_timestamp
from .deployment_manager import build_live_deployment_preview
from .domain_profile import domain_asset_code, program_domain_pack
from .models import TriggerDecision
from .source_access import (
    load_indicator_snapshot as _load_indicator_snapshot,
    load_macro_snapshot as _load_macro_snapshot,
    load_market_state as _load_market_state,
    load_options_snapshot as _load_options_snapshot,
    load_trade_bars as _load_trade_bars,
)
from .truth_intelligence import compact_truth_scorecard
from .util import canonical_json, clip_text, hash_bundle, hash_file, load_json, sha256_text, utc_timestamp


def _resolve_source_path(data_sources, raw: str | None) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if path.is_absolute():
        return path
    root = getattr(data_sources, "root", None)
    if isinstance(root, Path):
        return (root / path).resolve()
    return path.resolve()


def _load_macro_overlay(path: Path) -> Dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return load_json(path)
    except Exception as exc:  # noqa: BLE001
        return {"issues": [f"invalid macro overlay json: {exc}"]}


def _load_options_health(path: Path | None) -> Dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    try:
        payload = load_json(path)
    except Exception as exc:  # noqa: BLE001
        return {"status": "invalid", "issues": [f"invalid options health json: {exc}"]}
    if not isinstance(payload, dict):
        return {"status": "invalid", "issues": ["invalid options health json: root payload is not an object"]}
    return payload


def _distinct_issues(items: List[str]) -> List[str]:
    return list(dict.fromkeys(str(item).strip() for item in items if str(item).strip()))


def fetch_market_snapshot(*, data_sources, market_conn, indicator_conn, symbol: str, now_ms: int, chart_start_ms: int | None = None, chart_bucket_ms: int | None = None) -> Dict[str, Any]:
    return _load_market_state(
        data_sources=data_sources,
        market_conn=market_conn,
        indicator_conn=indicator_conn,
        symbol=symbol,
        now_ms=now_ms,
        chart_start_ms=chart_start_ms,
        chart_bucket_ms=chart_bucket_ms,
    )


def fetch_indicator_state(*, data_sources, indicator_conn, symbol: str, exchange: str | None) -> Dict[str, Any]:
    return _load_indicator_snapshot(
        data_sources=data_sources,
        indicator_conn=indicator_conn,
        symbol=symbol,
        exchange=exchange,
    )


def fetch_macro_state(*, data_sources, macro_conn, now_ms: int) -> Dict[str, Any]:
    return _load_macro_snapshot(data_sources=data_sources, macro_conn=macro_conn, now_ms=now_ms)


def fetch_options_surface_state(*, data_sources, options_conn, now_ms: int) -> Dict[str, Any]:
    return _load_options_snapshot(data_sources=data_sources, options_conn=options_conn, now_ms=now_ms)


def fetch_trade_bars(*, data_sources, indicator_conn, symbol: str, exchange: str | None, start_ms: int, bucket_ms: int, end_ms: int | None = None) -> List[Dict[str, Any]]:
    return _load_trade_bars(
        data_sources=data_sources,
        indicator_conn=indicator_conn,
        symbol=symbol,
        exchange=exchange,
        start_ms=start_ms,
        bucket_ms=bucket_ms,
        end_ms=end_ms,
    )


def _load_alpha_lab_pack(data_sources, *, now_ms: int) -> Dict[str, Any]:
    alpha_lab_cfg = data_sources.alpha_lab
    if not alpha_lab_cfg.get("enabled", False):
        return {"enabled": False, "issues": ["alpha_lab_disabled"]}
    issues: list[str] = []
    latest_raw = str(alpha_lab_cfg.get("latest_json_path", "")).strip()
    latest_research_raw = str(alpha_lab_cfg.get("latest_research_json_path", "")).strip()
    health_raw = str(alpha_lab_cfg.get("health_json_path", "")).strip()
    latest_path = _resolve_source_path(data_sources, latest_raw)
    latest_research_path = _resolve_source_path(data_sources, latest_research_raw)
    health_path = _resolve_source_path(data_sources, health_raw)
    latest_payload: Dict[str, Any] | None = None
    latest_research_payload: Dict[str, Any] | None = None
    health_payload: Dict[str, Any] | None = None
    if latest_path is None or not latest_path.exists():
        issues.append("alpha_lab_latest_missing")
    else:
        try:
            latest_payload = load_json(latest_path)
            if not isinstance(latest_payload, dict):
                issues.append("alpha_lab_latest_invalid:root_not_object")
                latest_payload = None
        except Exception as exc:  # noqa: BLE001
            issues.append(f"alpha_lab_latest_invalid:{exc}")
    if health_path is not None and health_path.exists():
        try:
            health_payload = load_json(health_path)
            if not isinstance(health_payload, dict):
                issues.append("alpha_lab_health_invalid:root_not_object")
                health_payload = None
        except Exception as exc:  # noqa: BLE001
            issues.append(f"alpha_lab_health_invalid:{exc}")
    elif health_path is not None:
        issues.append("alpha_lab_health_missing")
    if latest_research_path is not None and latest_research_path.exists():
        try:
            latest_research_payload = load_json(latest_research_path)
            if not isinstance(latest_research_payload, dict):
                issues.append("alpha_lab_research_invalid:root_not_object")
                latest_research_payload = None
        except Exception as exc:  # noqa: BLE001
            issues.append(f"alpha_lab_research_invalid:{exc}")
    if latest_payload is not None:
        as_of_ms = latest_payload.get("as_of_ms")
        if as_of_ms is not None:
            age_ms = int(now_ms) - int(as_of_ms)
            max_age_ms = int(alpha_lab_cfg.get("max_snapshot_age_ms", 21_600_000))
            if age_ms > max_age_ms:
                issues.append(f"alpha_lab_stale:{age_ms}>{max_age_ms}")
        else:
            issues.append("alpha_lab_asof_missing")
    status = "ok" if not issues else "degraded"
    if health_payload is not None:
        health_status = str(health_payload.get("status", "")).strip().lower()
        if health_status and health_status != "ok":
            issues.append(f"alpha_lab_health_status={health_status}")
            status = "degraded"
    attention = []
    focus = []
    sleeves = []
    candidates = []
    if latest_payload is not None:
        candidates = list(latest_payload.get("candidates", [])[: int(alpha_lab_cfg["max_candidate_rows"])])
        attention = list(latest_payload.get("attention", [])[: int(alpha_lab_cfg["max_attention_rows"])])
        focus = list(latest_payload.get("focus", [])[: int(alpha_lab_cfg["max_focus_rows"])])
        sleeves = list(latest_payload.get("sleeves", [])[: int(alpha_lab_cfg["max_sleeve_rows"])])
    return {
        "enabled": True,
        "status": status,
        "issues": _distinct_issues(issues),
        "as_of_ms": None if latest_payload is None else latest_payload.get("as_of_ms"),
        "as_of_utc": None if latest_payload is None else latest_payload.get("as_of_utc"),
        "lab_run_key": None if latest_payload is None else latest_payload.get("lab_run_key"),
        "evidence_mode": None if latest_payload is None else latest_payload.get("evidence_mode"),
        "actionability": None if latest_payload is None else latest_payload.get("actionability"),
        "validation_state": None if latest_payload is None else latest_payload.get("validation_state"),
        "evaluation_contract": None if latest_payload is None else latest_payload.get("evaluation_contract"),
        "manifest": None if latest_payload is None else latest_payload.get("manifest"),
        "summary": None if latest_payload is None else latest_payload.get("summary"),
        "current_price": None if latest_payload is None else latest_payload.get("current_price"),
        "current_context": None if latest_payload is None else latest_payload.get("current_context"),
        "candidates": candidates,
        "focus": focus,
        "attention": attention,
        "sleeves": sleeves,
        "data_quality_snapshot": None if latest_payload is None else latest_payload.get("data_quality_snapshot"),
        "latest_research": latest_research_payload,
        "health": health_payload,
    }


def _pane_state(*, required: bool, blocked: bool, reasons: List[str], details: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "required": required,
        "status": "blocked" if blocked else "admissible",
        "reasons": _distinct_issues(reasons),
        "details": details,
    }


def _packet_direction_label(return_bps: Any) -> str | None:
    if return_bps is None:
        return None
    try:
        value = float(return_bps)
    except (TypeError, ValueError):
        return None
    if value > 0.0:
        return "up"
    if value < 0.0:
        return "down"
    return "flat"


def _trade_window_lineage_entry(
    *,
    label: str,
    row: Dict[str, Any] | None,
    required: bool,
    admissible: bool,
    max_trade_end_lag_ms: int,
    min_trade_return_samples: int,
) -> Dict[str, Any]:
    coverage = dict((row or {}).get("trade_coverage") or {})
    stats = dict((row or {}).get("trade_stats") or {})
    derived = dict((row or {}).get("derived_return_state") or {})
    return_bps = stats.get("return_bps")
    coverage_ratio = float(coverage.get("coverage_ratio") or 0.0)
    sample_count = int(derived.get("sample_count") or 0)
    end_lag_ms = int(coverage.get("end_lag_ms") or 0)
    lineage_basis = {
        "label": label,
        "required": bool(required),
        "coverage_ratio": round(coverage_ratio, 6),
        "start_complete": bool(coverage.get("start_complete", False)),
        "end_complete": bool(coverage.get("end_complete", False)),
        "history_complete": bool(coverage.get("history_complete", False)),
        "requested_start_ms": coverage.get("requested_start_ms"),
        "requested_end_ms": coverage.get("requested_end_ms"),
        "available_start_ms": coverage.get("available_start_ms"),
        "available_end_ms": coverage.get("available_end_ms"),
        "end_lag_ms": end_lag_ms,
        "source_first_bucket_ms": coverage.get("source_first_bucket_ms"),
        "source_last_bucket_ms": coverage.get("source_last_bucket_ms"),
        "bucket_timeframe": coverage.get("bucket_timeframe"),
        "timeframe_window_ms": coverage.get("timeframe_window_ms"),
        "sample_count": sample_count,
        "trade_count": int(stats.get("trades") or 0),
        "return_bps": None if return_bps is None else round(float(return_bps), 6),
        "direction_label": _packet_direction_label(return_bps),
        "admissible": bool(admissible),
        "thresholds": {
            "coverage_ratio_min": 1.0,
            "max_end_lag_ms": int(max_trade_end_lag_ms),
            "min_return_samples": int(min_trade_return_samples),
        },
    }
    return {
        **lineage_basis,
        "lineage_hash": sha256_text(canonical_json(lineage_basis)),
    }


def _pane_lineage_entry(pane_name: str, pane: Dict[str, Any]) -> Dict[str, Any]:
    details = dict(pane.get("details") or {})
    lineage_basis = {
        "pane_name": pane_name,
        "required": bool(pane.get("required")),
        "status": str(pane.get("status") or ""),
        "reasons": list(pane.get("reasons") or []),
        "details": details,
    }
    return {
        **lineage_basis,
        "lineage_hash": sha256_text(canonical_json(lineage_basis)),
    }


def _position_size_active(value: Any) -> bool:
    if value in (None, "", False):
        return False
    try:
        return abs(float(value)) > 1e-12
    except (TypeError, ValueError):
        return str(value).strip() not in {"", "0", "0.0", "-0", "-0.0"}


def _primary_inventory_proven(position_awareness: Dict[str, Any], *, asset_code: str) -> bool:
    aggregate = (position_awareness.get("aggregate") or {}) if isinstance(position_awareness, dict) else {}
    if not bool(aggregate.get("decision_safe")):
        return False
    position_backend = (position_awareness.get("position_backend") or {}) if isinstance(position_awareness, dict) else {}
    summary = (position_backend.get("summary") or {}) if isinstance(position_backend, dict) else {}
    if summary.get("primary_inventory_proven") is not None:
        return bool(summary.get("primary_inventory_proven"))
    primary_position = summary.get("primary_position") or {}
    if isinstance(primary_position, dict) and _position_size_active(primary_position.get("size")):
        return True
    position = (position_backend.get("position") or {}) if isinstance(position_backend, dict) else {}
    normalized_asset_code = str(asset_code or "PRIMARY").strip().upper() or "PRIMARY"
    if str(position.get("coin") or "").strip().upper() == normalized_asset_code and _position_size_active(position.get("size")):
        return True
    exposure = (position_backend.get("exposure") or {}) if isinstance(position_backend, dict) else {}
    for row in list(exposure.get("instruments") or []):
        if str(row.get("instrumentName") or row.get("coin") or "").strip().upper() != normalized_asset_code:
            continue
        if _position_size_active(row.get("size")) or _position_size_active(row.get("netDelta")):
            return True
    for row in list(exposure.get("currencies") or []):
        if str(row.get("currency") or row.get("coin") or "").strip().upper() != normalized_asset_code:
            continue
        if _position_size_active(row.get("netDelta")) or _position_size_active(row.get("notionalUsd")):
            return True
    return False


def _load_packet_freshness_lineage(path: Path | None) -> Dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    try:
        payload = load_json(path)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(payload, dict):
        return None
    freshness = payload.get("freshness_and_lineage")
    if not isinstance(freshness, dict):
        return None
    return freshness


def _recent_packet_lineages(recent_packets: Sequence[Dict[str, Any]] | None, *, current_packet_timestamp_ms: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in recent_packets or []:
        path_raw = str(row.get("path") or "").strip()
        if not path_raw:
            continue
        path = Path(path_raw)
        freshness = _load_packet_freshness_lineage(path)
        if freshness is None:
            continue
        packet_timestamp_ms = int(freshness.get("packet_timestamp_ms") or row.get("packet_timestamp_ms") or 0)
        if packet_timestamp_ms <= 0 or packet_timestamp_ms >= int(current_packet_timestamp_ms):
            continue
        out.append(
            {
                "packet_hash": freshness.get("research_packet_hash") or row.get("packet_hash"),
                "packet_timestamp_ms": packet_timestamp_ms,
                "generated_at_utc": row.get("generated_at_utc"),
                "trade_window_lineage": list(freshness.get("trade_window_lineage") or []),
                "pane_lineage": list(freshness.get("pane_lineage") or []),
                "primary_decision_gate": dict(freshness.get("primary_decision_gate") or {}),
            }
        )
    out.sort(key=lambda item: int(item.get("packet_timestamp_ms") or 0), reverse=True)
    return out


def _trade_lineage_lookup(rows: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    lookup: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        label = str(row.get("label") or "").strip()
        if label:
            lookup[label] = dict(row)
    return lookup


def _lineage_confirmation(
    *,
    current_trade_lineage: Sequence[Dict[str, Any]],
    current_gate: Dict[str, Any],
    previous_packets: Sequence[Dict[str, Any]],
    required_trade_windows: Sequence[str],
    confirmation_windows: Sequence[str],
    required_consecutive_packets: int,
    max_confirmation_gap_ms: int,
) -> Dict[str, Any]:
    confirmation_windows = [str(item).strip() for item in confirmation_windows if str(item).strip()]
    current_lookup = _trade_lineage_lookup(current_trade_lineage)
    current_timestamp_ms = int(current_gate.get("packet_timestamp_ms") or 0)
    blocking_reasons: List[str] = []
    confirmed_packets: List[Dict[str, Any]] = []
    if int(required_consecutive_packets) <= 1:
        return {
            "required_consecutive_packets": 1,
            "confirmation_windows": confirmation_windows,
            "confirmed_packets": [],
            "status": "confirmed",
            "blocking_reasons": [],
        }
    if not previous_packets:
        blocking_reasons.append("lineage_confirmation:no_previous_packet")
    for previous in previous_packets:
        prev_timestamp_ms = int(previous.get("packet_timestamp_ms") or 0)
        if prev_timestamp_ms <= 0:
            continue
        if max_confirmation_gap_ms > 0 and current_timestamp_ms > 0 and (current_timestamp_ms - prev_timestamp_ms) > max_confirmation_gap_ms:
            continue
        previous_gate = dict(previous.get("primary_decision_gate") or {})
        previous_packet_admissible = bool(
            previous_gate.get("current_packet_admissible", str(previous_gate.get("status") or "") == "admissible")
        )
        if not previous_packet_admissible:
            continue
        previous_lookup = _trade_lineage_lookup(previous.get("trade_window_lineage") or [])
        required_ok = True
        for label in required_trade_windows:
            prev_row = previous_lookup.get(label)
            current_row = current_lookup.get(label)
            if not prev_row or not current_row:
                required_ok = False
                break
            if not bool(prev_row.get("admissible")) or not bool(current_row.get("admissible")):
                required_ok = False
                break
        if not required_ok:
            continue
        aligned = True
        alignment: Dict[str, str | None] = {}
        for label in confirmation_windows:
            prev_row = previous_lookup.get(label)
            current_row = current_lookup.get(label)
            prev_direction = None if prev_row is None else prev_row.get("direction_label")
            current_direction = None if current_row is None else current_row.get("direction_label")
            alignment[label] = current_direction
            if prev_direction is None or current_direction is None or prev_direction != current_direction:
                aligned = False
                break
        if not aligned:
            continue
        confirmed_packets.append(
            {
                "packet_hash": previous.get("packet_hash"),
                "packet_timestamp_ms": prev_timestamp_ms,
                "alignment": alignment,
            }
        )
        if len(confirmed_packets) >= int(required_consecutive_packets) - 1:
            break
    if len(confirmed_packets) < int(required_consecutive_packets) - 1:
        blocking_reasons.append(
            f"lineage_confirmation:need_{int(required_consecutive_packets)}_consecutive_packets_have_{len(confirmed_packets)+1}"
        )
    return {
        "required_consecutive_packets": int(required_consecutive_packets),
        "confirmation_windows": confirmation_windows,
        "confirmed_packets": confirmed_packets,
        "status": "confirmed" if not blocking_reasons else "blocked",
        "blocking_reasons": _distinct_issues(blocking_reasons),
    }


def _primary_decision_gate(
    *,
    now_ms: int,
    packet_timestamp_ms: int,
    market_state: Dict[str, Any],
    indicator_state: Dict[str, Any],
    macro_state: Dict[str, Any],
    macro_overlay: Dict[str, Any] | None,
    options_surface: Dict[str, Any],
    alpha_lab_pack: Dict[str, Any],
    position_awareness: Dict[str, Any],
    recent_packet_lineages: Sequence[Dict[str, Any]] | None,
    program,
    data_sources,
) -> Dict[str, Any]:
    packet_cfg = getattr(program, "research_packet", {}) or {}
    required_trade_windows = [str(item) for item in packet_cfg["required_trade_windows"]]
    asset_code = domain_asset_code(getattr(program, "domain", {}) or {})
    confirmation_windows = [str(item) for item in packet_cfg["directional_confirmation_windows"]]
    max_trade_end_lag_ms = int(packet_cfg["max_trade_end_lag_ms"])
    max_orderbook_age_ms = int(packet_cfg["max_orderbook_age_ms"])
    max_indicator_age_ms = int(packet_cfg["max_indicator_age_ms"])
    min_trade_return_samples = max(1, int(packet_cfg["min_trade_return_samples"]))
    required_consecutive_packets = max(1, int(packet_cfg["required_consecutive_admissible_packets"]))
    max_confirmation_gap_ms = max(0, int(packet_cfg["max_confirmation_gap_ms"]))
    require_position_safe = bool(getattr(program, "positions", {})["require_decision_safe"])

    trade_windows = {str(item.get("label") or ""): item for item in market_state.get("windows", [])}
    trade_window_details = []
    trade_window_lineage = []
    trade_window_reasons: List[str] = []
    for label in required_trade_windows:
        row = trade_windows.get(label)
        if row is None:
            trade_window_reasons.append(f"trade_window_missing:{label}")
            trade_window_details.append({"label": label, "status": "blocked", "reasons": [f"trade_window_missing:{label}"]})
            trade_window_lineage.append(
                _trade_window_lineage_entry(
                    label=label,
                    row=None,
                    required=True,
                    admissible=False,
                    max_trade_end_lag_ms=max_trade_end_lag_ms,
                    min_trade_return_samples=min_trade_return_samples,
                )
            )
            continue
        coverage = row.get("trade_coverage", {}) or {}
        derived = row.get("derived_return_state", {}) or {}
        stats = row.get("trade_stats", {}) or {}
        reasons: List[str] = []
        coverage_ratio = float(coverage.get("coverage_ratio") or 0.0)
        start_complete = bool(coverage.get("start_complete", False))
        end_complete = bool(coverage.get("end_complete", False))
        end_lag_ms = int(coverage.get("end_lag_ms") or 0)
        if not start_complete:
            reasons.append(f"trade_window_start_incomplete:{label}")
            if coverage_ratio < 1.0:
                reasons.append(f"trade_window_coverage:{label}:{coverage_ratio:.3f}<1.000")
        if not end_complete and end_lag_ms > max_trade_end_lag_ms:
            reasons.append(f"trade_window_end_incomplete:{label}")
        if end_lag_ms > max_trade_end_lag_ms:
            reasons.append(f"trade_window_lag:{label}:{end_lag_ms}>{max_trade_end_lag_ms}")
        if int(derived.get("sample_count") or 0) < min_trade_return_samples:
            reasons.append(f"trade_window_return_samples:{label}:{int(derived.get('sample_count') or 0)}<{min_trade_return_samples}")
        if int(stats.get("trades") or 0) <= 0:
            reasons.append(f"trade_window_empty:{label}")
        trade_window_details.append(
            {
                "label": label,
                "status": "blocked" if reasons else "admissible",
                "reasons": _distinct_issues(reasons),
                "coverage": coverage,
                "trade_stats": {"trades": stats.get("trades"), "return_bps": stats.get("return_bps")},
                "derived_return_state": {"sample_count": derived.get("sample_count"), "realized_vol_bps": derived.get("realized_vol_bps")},
            }
        )
        trade_window_lineage.append(
            _trade_window_lineage_entry(
                label=label,
                row=row,
                required=True,
                admissible=not reasons,
                max_trade_end_lag_ms=max_trade_end_lag_ms,
                min_trade_return_samples=min_trade_return_samples,
            )
        )
        trade_window_reasons.extend(reasons)
    trade_pane = _pane_state(
        required=True,
        blocked=bool(trade_window_reasons),
        reasons=trade_window_reasons,
        details={"required_labels": required_trade_windows, "windows": trade_window_details},
    )

    latest_orderbook = market_state.get("latest_orderbook") or {}
    orderbook_timestamp_ms = latest_orderbook.get("timestamp_ms")
    orderbook_age_ms = None if orderbook_timestamp_ms is None else max(0, int(now_ms) - int(orderbook_timestamp_ms))
    orderbook_reasons: List[str] = []
    if orderbook_timestamp_ms is None:
        orderbook_reasons.append("orderbook_missing")
    elif orderbook_age_ms is not None and orderbook_age_ms > max_orderbook_age_ms:
        orderbook_reasons.append(f"orderbook_stale:{orderbook_age_ms}>{max_orderbook_age_ms}")
    for item in market_state.get("windows", []):
        label = str(item.get("label") or "")
        if label not in required_trade_windows:
            continue
        snapshots = int(((item.get("microstructure_stats") or {}).get("snapshots")) or 0)
        if snapshots <= 0:
            orderbook_reasons.append(f"orderbook_window_empty:{label}")
    orderbook_pane = _pane_state(
        required=True,
        blocked=bool(orderbook_reasons),
        reasons=orderbook_reasons,
        details={
            "latest_timestamp_ms": orderbook_timestamp_ms,
            "age_ms": orderbook_age_ms,
            "required_labels": required_trade_windows,
        },
    )

    indicator_timestamps = [
        int(item.get("last_timestamp_ms"))
        for item in indicator_state.get("state", [])
        if item.get("last_timestamp_ms") is not None
    ]
    indicator_timestamps.extend(
        int(item.get("computed_at_ms"))
        for item in indicator_state.get("levels", [])
        if item.get("computed_at_ms") is not None
    )
    latest_indicator_timestamp_ms = max(indicator_timestamps) if indicator_timestamps else None
    indicator_age_ms = None if latest_indicator_timestamp_ms is None else max(0, int(now_ms) - int(latest_indicator_timestamp_ms))
    indicator_reasons: List[str] = []
    if latest_indicator_timestamp_ms is None:
        indicator_reasons.append("indicator_state_missing")
    elif indicator_age_ms is not None and indicator_age_ms > max_indicator_age_ms:
        indicator_reasons.append(f"indicator_state_stale:{indicator_age_ms}>{max_indicator_age_ms}")
    indicator_pane = _pane_state(
        required=True,
        blocked=bool(indicator_reasons),
        reasons=indicator_reasons,
        details={
            "latest_timestamp_ms": latest_indicator_timestamp_ms,
            "age_ms": indicator_age_ms,
            "level_count": len(indicator_state.get("levels", []) or []),
            "state_count": len(indicator_state.get("state", []) or []),
        },
    )

    options_issues = list(options_surface.get("issues", []) or [])
    options_snapshot_ms = options_surface.get("snapshot_ms")
    options_required = bool(data_sources.options.get("required", False))
    options_pane = _pane_state(
        required=options_required,
        blocked=options_required and (options_snapshot_ms is None or bool(options_issues)),
        reasons=(["options_snapshot_missing"] if options_snapshot_ms is None else []) + options_issues,
        details={"snapshot_ms": options_snapshot_ms, "issue_count": len(options_issues)},
    )

    macro_issues = list(macro_state.get("issues", []) or [])
    macro_required = bool(data_sources.macro.get("required", False))
    macro_reasons = list(macro_issues)
    macro_pane = _pane_state(
        required=macro_required,
        blocked=macro_required and bool(macro_reasons),
        reasons=macro_reasons,
        details={
            "snapshot_ms": macro_state.get("snapshot_ms"),
            "regime_status": macro_state.get("regime_status"),
            "overlay_present": bool(macro_overlay),
            "overlay_configured": bool(data_sources.macro.get("overlay_json_path")),
            "canonical_source": "macro_db",
            "overlay_role": "supplemental",
        },
    )

    aggregate = position_awareness.get("aggregate", {}) or {}
    position_reasons: List[str] = []
    if require_position_safe and not bool(aggregate.get("decision_safe", False)):
        position_reasons.append(f"position_decision_safe={aggregate.get('decision_safe')}")
    position_pane = _pane_state(
        required=require_position_safe,
        blocked=require_position_safe and bool(position_reasons),
        reasons=position_reasons,
        details={
            "decision_safe": aggregate.get("decision_safe"),
            "completeness_state": aggregate.get("completeness_state"),
            "execution_ready": aggregate.get("execution_ready"),
        },
    )

    alpha_lab_pane = {
        "required": False,
        "status": "admissible" if str(alpha_lab_pack.get("status") or "") == "ok" else "degraded",
        "reasons": _distinct_issues(list(alpha_lab_pack.get("issues", []) or [])),
        "details": {
            "status": alpha_lab_pack.get("status"),
            "validation_state": alpha_lab_pack.get("validation_state"),
            "actionability": alpha_lab_pack.get("actionability"),
            "lab_run_key": alpha_lab_pack.get("lab_run_key"),
            "focus_count": len(alpha_lab_pack.get("focus", []) or []),
            "attention_count": len(alpha_lab_pack.get("attention", []) or []),
            "sleeve_count": len(alpha_lab_pack.get("sleeves", []) or []),
        },
    }

    panes = {
        "trade_windows": trade_pane,
        "orderbook": orderbook_pane,
        "indicator_state": indicator_pane,
        "options_surface": options_pane,
        "macro": macro_pane,
        "positions": position_pane,
        "alpha_lab": alpha_lab_pane,
    }
    pane_blocking_reasons: List[str] = []
    for pane_name, pane in panes.items():
        if pane.get("required") and pane.get("status") == "blocked":
            for reason in pane.get("reasons", []) or []:
                pane_blocking_reasons.append(f"{pane_name}:{reason}")
    pane_lineage = [_pane_lineage_entry(name, pane) for name, pane in panes.items()]
    current_packet_admissible = not pane_blocking_reasons
    if not current_packet_admissible:
        confirmation = {
            "required_consecutive_packets": int(required_consecutive_packets),
            "confirmation_windows": confirmation_windows,
            "confirmed_packets": [],
            "status": "skipped",
            "blocking_reasons": [],
            "skip_reason": "current_packet_not_admissible",
        }
    else:
        confirmation = _lineage_confirmation(
            current_trade_lineage=trade_window_lineage,
            current_gate={"status": "admissible", "packet_timestamp_ms": packet_timestamp_ms},
            previous_packets=recent_packet_lineages,
            required_trade_windows=required_trade_windows,
            confirmation_windows=confirmation_windows,
            required_consecutive_packets=required_consecutive_packets,
            max_confirmation_gap_ms=max_confirmation_gap_ms,
        )
    sponsorship_blocking_reasons = list(confirmation.get("blocking_reasons", []) or [])
    primary_inventory_proven = _primary_inventory_proven(position_awareness, asset_code=asset_code)
    inventory_management_allowed = (
        current_packet_admissible and bool(aggregate.get("decision_safe")) and primary_inventory_proven
    )
    fresh_directional_sponsorship_allowed = current_packet_admissible and not sponsorship_blocking_reasons
    if fresh_directional_sponsorship_allowed:
        gate_mode = "directional_sponsorship_allowed"
    elif inventory_management_allowed:
        gate_mode = "inventory_management_only"
    elif current_packet_admissible:
        gate_mode = "monitor_only"
    else:
        gate_mode = "blocked"
    blocking_reasons = _distinct_issues(pane_blocking_reasons + sponsorship_blocking_reasons)
    return {
        "status": "admissible" if current_packet_admissible else "blocked",
        "mode": gate_mode,
        "current_packet_admissible": current_packet_admissible,
        "inventory_management_allowed": inventory_management_allowed,
        "primary_inventory_proven": primary_inventory_proven,
        "directional_routing_allowed": fresh_directional_sponsorship_allowed,
        "fresh_directional_sponsorship_allowed": fresh_directional_sponsorship_allowed,
        "blocking_reasons": blocking_reasons,
        "sponsorship_blocking_reasons": _distinct_issues(sponsorship_blocking_reasons),
        "panes": panes,
        "trade_window_lineage": trade_window_lineage,
        "pane_lineage": pane_lineage,
        "confirmation": confirmation,
        "required_trade_windows": required_trade_windows,
        "confirmation_windows": confirmation_windows,
    }


def _event_digest(storage_snapshot) -> Dict[str, Any]:
    recent_events = []
    for row in storage_snapshot.recent_events[:12]:
        recent_events.append(
            {
                "created_at_utc": row.get("created_at_utc"),
                "event_type": row.get("event_type"),
                "severity": row.get("severity"),
                "title": row.get("title"),
                "body_markdown": row.get("body_markdown"),
            }
        )
    return {"recent_events": recent_events}


def _indicator_request_digest(storage_snapshot) -> Dict[str, Any]:
    requests = []
    for row in storage_snapshot.indicator_requests[:8]:
        requests.append(
            {
                "request_key": row.get("request_key"),
                "title": row.get("title"),
                "objective": row.get("objective"),
                "requester_role": row.get("requester_role"),
                "label_namespace": row.get("label_namespace"),
                "target_repo": row.get("target_repo"),
                "priority": row.get("priority"),
                "status": row.get("status"),
                "approved_by": row.get("approved_by"),
                "updated_at_utc": row.get("updated_at_utc"),
            }
        )
    return {"open_requests": requests}


def _frontier_digest(storage_snapshot) -> Dict[str, Any]:
    reports = []
    for row in list(getattr(storage_snapshot, "recent_frontier_reports", []) or [])[:8]:
        reports.append(
            {
                "source_run_id": row.get("source_run_id"),
                "frontier_run_id": row.get("frontier_run_id"),
                "status": row.get("status"),
                "summary": row.get("summary"),
                "created_at_utc": row.get("created_at_utc"),
                "publication_candidate_count": len(row.get("publication_candidates", [])),
                "proposal_candidate_count": len(row.get("proposal_candidates", [])),
            }
        )
    publications = []
    for row in list(getattr(storage_snapshot, "recent_frontier_publications", []) or [])[:8]:
        publications.append(
            {
                "publication_key": row.get("publication_key"),
                "title": row.get("title"),
                "summary": row.get("summary"),
                "publication_target": row.get("publication_target"),
                "created_at_utc": row.get("created_at_utc"),
                "tags": row.get("tags", []),
            }
        )
    return {
        "recent_reports": reports,
        "recent_publications": publications,
    }


def _deployment_book_digest(storage_snapshot) -> Dict[str, Any]:
    entries = []
    status_counts: Dict[str, int] = {}
    for row in list(getattr(storage_snapshot, "deployment_sleeves", []) or [])[:16]:
        status = str(row.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        entries.append(
            {
                "sleeve_id": row.get("sleeve_id"),
                "candidate_id": row.get("candidate_id"),
                "status": status,
                "approval_class": row.get("approval_class"),
                "approved_by": row.get("approved_by"),
                "approved_at_utc": row.get("approved_at_utc"),
                "operator_notes": row.get("operator_notes"),
                "weight_envelope": row.get("weight_envelope", {}),
                "activation_policy": row.get("activation_policy", {}),
                "updated_at_utc": row.get("updated_at_utc"),
            }
        )
    recent_decisions = []
    for row in list(getattr(storage_snapshot, "recent_deployment_decisions", []) or [])[:8]:
        recent_decisions.append(
            {
                "decision_key": row.get("decision_key"),
                "decision_kind": row.get("decision_kind"),
                "deployment_mode": row.get("deployment_mode"),
                "status": row.get("status"),
                "active_sleeve_count": row.get("active_sleeve_count"),
                "watchlist_count": row.get("watchlist_count"),
                "approved_by": row.get("approved_by"),
                "approved_at_utc": row.get("approved_at_utc"),
                "updated_at_utc": row.get("updated_at_utc"),
            }
        )
    return {
        "entries": entries,
        "summary": {
            "entry_count": len(entries),
            "status_counts": status_counts,
        },
        "recent_decisions": recent_decisions,
    }


def _truth_scorecard_digest(storage_snapshot) -> Dict[str, Any]:
    return compact_truth_scorecard(getattr(storage_snapshot, "truth_scorecard", {}) or {})


def build_research_packet(
    *,
    root: Path,
    program,
    data_sources,
    storage_snapshot,
    market_conn,
    indicator_conn,
    macro_conn,
    options_conn,
    macro_issue: str | None = None,
    options_issue: str | None = None,
    symbol: str,
    operator_directive: str,
    prompt_bundle_paths: List[Path],
    policy_path: Path,
    program_path: Path,
    data_sources_path: Path,
    position_awareness: Dict[str, Any],
    context_file_pack: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    domain_pack = program_domain_pack(program, data_sources=data_sources)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    market_symbol = str(data_sources.market_core.get("symbol") or symbol).strip() or symbol
    indicator_symbol = str(data_sources.market_indicator.get("symbol") or market_symbol).strip() or market_symbol
    lookback_ms = int(program.data.get("dashboard_lookback_hours", 72)) * 3_600_000
    start_ms = now_ms - lookback_ms
    bucket_ms = int(program.artifacts.get("chart_bucket_minutes", 15)) * 60_000
    market_state = fetch_market_snapshot(
        data_sources=data_sources,
        market_conn=market_conn,
        indicator_conn=indicator_conn,
        symbol=market_symbol,
        now_ms=now_ms,
        chart_start_ms=start_ms,
        chart_bucket_ms=bucket_ms,
    )
    indicator_state = fetch_indicator_state(
        data_sources=data_sources,
        indicator_conn=indicator_conn,
        symbol=indicator_symbol,
        exchange=market_state.get("exchange"),
    )
    if macro_conn is None:
        macro_state = {
            "snapshot_ms": None,
            "regime_status": "unavailable",
            "regime_score": None,
            "regime_confidence": None,
            "insights": [],
            "issues": ([f"macro_db_unavailable: {macro_issue}"] if macro_issue else ["macro_db_unavailable"]),
        }
    else:
        macro_state = fetch_macro_state(data_sources=data_sources, macro_conn=macro_conn, now_ms=now_ms)
    macro_overlay_raw = str(data_sources.macro.get("overlay_json_path", "")).strip()
    macro_overlay_path = _resolve_source_path(data_sources, macro_overlay_raw)
    macro_overlay = _load_macro_overlay(macro_overlay_path) if macro_overlay_path else None
    if not data_sources.options.get("enabled", True):
        options_surface = {
            "source": "options_data",
            "snapshot_ms": None,
            "snapshot_iso": None,
            "issues": ["options_data_disabled"],
            "underlying_price": None,
            "expiries": [],
        }
    elif options_conn is None:
        options_surface = {
            "source": "options_data",
            "snapshot_ms": None,
            "snapshot_iso": None,
            "issues": ([f"options_data_unavailable: {options_issue}"] if options_issue else ["options_data_unavailable"]),
            "underlying_price": None,
            "expiries": [],
        }
    else:
        options_surface = fetch_options_surface_state(data_sources=data_sources, options_conn=options_conn, now_ms=now_ms)
    options_health_raw = str(data_sources.options.get("health_json_path", "")).strip()
    options_health_path = _resolve_source_path(data_sources, options_health_raw)
    options_health = _load_options_health(options_health_path)
    if options_health is not None:
        options_surface["health"] = options_health
        health_status = str(options_health.get("status", "")).strip().lower()
        if health_status and health_status != "ok":
            options_surface.setdefault("issues", []).append(f"options_health_status={health_status}")
        for issue in options_health.get("issues", []) or []:
            options_surface.setdefault("issues", []).append(f"options_health_issue: {issue}")
    packet_timestamp_ms = latest_packet_timestamp(market_state, indicator_state, macro_state, options_surface)
    previous_packet_lineages = _recent_packet_lineages(
        getattr(storage_snapshot, "recent_packets", []) or [],
        current_packet_timestamp_ms=int(packet_timestamp_ms or 0),
    )
    alpha_lab_pack = _load_alpha_lab_pack(data_sources, now_ms=now_ms)
    trade_bars = fetch_trade_bars(
        data_sources=data_sources,
        indicator_conn=indicator_conn,
        symbol=market_symbol,
        exchange=market_state.get("exchange"),
        start_ms=start_ms,
        bucket_ms=bucket_ms,
        end_ms=now_ms,
    )
    spread_bars = list(market_state.get("spread_bars", []) or [])
    primary_decision_gate = _primary_decision_gate(
        now_ms=now_ms,
        packet_timestamp_ms=packet_timestamp_ms,
        market_state=market_state,
        indicator_state=indicator_state,
        macro_state=macro_state,
        macro_overlay=macro_overlay,
        options_surface=options_surface,
        alpha_lab_pack=alpha_lab_pack,
        position_awareness=position_awareness,
        recent_packet_lineages=previous_packet_lineages,
        program=program,
        data_sources=data_sources,
    )
    context_summary_pack = getattr(storage_snapshot, "context_summary_pack", {}) or {}
    memory_pack = {
        "active_hypotheses": storage_snapshot.active_hypotheses,
        "recent_forum_posts": storage_snapshot.recent_posts,
        "memory_notes": storage_snapshot.memory_notes,
        "docket_items": storage_snapshot.docket_items,
        "context_summary_pack": context_summary_pack,
    }
    packet = {
        "generated_at_utc": utc_timestamp(),
        "symbol": symbol,
        "domain_pack": domain_pack,
        "venue_scope": program.data["venue_scope"],
        "market_regime_pack": {
            "source_symbol": market_symbol,
            "latest_trade": market_state.get("latest_trade"),
            "trade_bucket_source": market_state.get("trade_bucket_source"),
            "trade_windows": market_state.get("windows", []),
            "trade_bars": trade_bars,
        },
        "flow_microstructure_pack": {
            "source_symbol": market_symbol,
            "bar_source": market_state.get("microstructure_bar_source") or "indicator_spread_stats",
            "latest_orderbook": market_state.get("latest_orderbook"),
            "microstructure_windows": [
                {"label": item["label"], "microstructure_stats": item["microstructure_stats"]}
                for item in market_state.get("windows", [])
            ],
            "spread_bars": spread_bars,
        },
        "indicator_pack": {**indicator_state, "source_symbol": indicator_symbol},
        "options_surface_pack": options_surface,
        "macro_pack": {
            "macro_db": macro_state,
            "macro_overlay": macro_overlay,
            "overlay_contract": {
                "configured": bool(macro_overlay_path),
                "required": bool(data_sources.macro.get("required", False)),
                "present": bool(macro_overlay),
                "canonical_source": "macro_db",
                "overlay_role": "supplemental" if macro_overlay_path else "none",
            },
        },
        "alpha_lab_pack": alpha_lab_pack,
        "position_awareness_pack": position_awareness,
        "event_context_pack": _event_digest(storage_snapshot),
        "indicator_request_pack": _indicator_request_digest(storage_snapshot),
        "frontier_research_pack": _frontier_digest(storage_snapshot),
        "truth_scorecard_pack": _truth_scorecard_digest(storage_snapshot),
        "research_memory_pack": memory_pack,
        "context_summary_pack": context_summary_pack,
        "deployment_policy_pack": dict(getattr(program, "deployment", {}) or {}),
        "deployment_book_pack": _deployment_book_digest(storage_snapshot),
        "context_file_pack": dict(context_file_pack or {}),
        "operator_directive_pack": {
            "directive_markdown": clip_text(
                operator_directive,
                int(program.prompting.get("operator_directive_chars", 6000)),
                "operator_directive",
            )
        },
        "web_context_pack": {
            "runtime_note": "Codex roles may use bounded web research for evidence and novelty checks. Internal data remains primary.",
        },
        "freshness_and_lineage": {
            "packet_timestamp_ms": packet_timestamp_ms,
            "prompt_bundle_hash": hash_bundle(prompt_bundle_paths, root),
            "policy_hash": hash_file(policy_path),
            "program_hash": hash_file(program_path),
            "data_sources_hash": hash_file(data_sources_path),
            "trade_window_lineage": primary_decision_gate.get("trade_window_lineage", []),
            "pane_lineage": primary_decision_gate.get("pane_lineage", []),
            "primary_decision_gate": primary_decision_gate,
            "previous_packets_considered": [
                {
                    "packet_hash": item.get("packet_hash"),
                    "packet_timestamp_ms": item.get("packet_timestamp_ms"),
                }
                for item in previous_packet_lineages[:4]
            ],
        },
    }
    packet["deployment_preview_pack"] = build_live_deployment_preview(packet)
    packet["freshness_and_lineage"]["research_packet_hash"] = sha256_text(canonical_json(packet))
    return packet


def _find_atm_iv(packet: Dict[str, Any]) -> float | None:
    expiries = packet.get("options_surface_pack", {}).get("expiries", [])
    if not expiries:
        return None
    return expiries[0].get("atm_iv_avg")


def _find_skew(packet: Dict[str, Any]) -> float | None:
    expiries = packet.get("options_surface_pack", {}).get("expiries", [])
    if not expiries:
        return None
    return expiries[0].get("put_minus_call_iv")


def _indicator_state_hash(packet: Dict[str, Any]) -> str:
    indicator = packet.get("indicator_pack", {})
    levels = []
    for row in indicator.get("levels", [])[:24]:
        levels.append(
            {
                "level_id": row.get("level_id"),
                "indicator_type": row.get("indicator_type"),
                "timeframe": row.get("timeframe"),
                "price": row.get("price"),
                "status": row.get("status"),
                "touched_at_ms": row.get("touched_at_ms"),
            }
        )
    state = []
    for row in indicator.get("state", [])[:12]:
        state.append(
            {
                "component": row.get("component"),
                "stream": row.get("stream"),
                "last_timestamp_ms": row.get("last_timestamp_ms"),
            }
        )
    return sha256_text(canonical_json({"levels": levels, "state": state}))


def _flow_regime_signature(packet: Dict[str, Any]) -> Dict[str, Any]:
    latest = packet.get("flow_microstructure_pack", {}).get("latest_orderbook") or {}
    return {
        "spread_bps": latest.get("spread_bps"),
        "bid_depth_5": latest.get("bid_depth_5"),
        "ask_depth_5": latest.get("ask_depth_5"),
        "total_bid_volume": latest.get("total_bid_volume"),
        "total_ask_volume": latest.get("total_ask_volume"),
        "levels_count": latest.get("levels_count"),
    }


def _flow_regime_changed(packet: Dict[str, Any], previous_packet: Dict[str, Any] | None, threshold_bps: float) -> bool:
    if previous_packet is None:
        return False
    current = _flow_regime_signature(packet)
    previous = _flow_regime_signature(previous_packet)
    current_spread = current.get("spread_bps")
    previous_spread = previous.get("spread_bps")
    if current_spread is not None and previous_spread is not None and abs(float(current_spread) - float(previous_spread)) >= threshold_bps:
        return True
    current_bid = float(current.get("bid_depth_5") or 0.0)
    current_ask = float(current.get("ask_depth_5") or 0.0)
    previous_bid = float(previous.get("bid_depth_5") or 0.0)
    previous_ask = float(previous.get("ask_depth_5") or 0.0)
    current_ratio = current_bid - current_ask
    previous_ratio = previous_bid - previous_ask
    return abs(current_ratio - previous_ratio) >= float(max(current_bid + current_ask, previous_bid + previous_ask, 1.0)) * 0.15


def evaluate_triggers(
    *,
    journal_events: List[Dict[str, Any]],
    active_hypotheses: int,
    supervisor_cfg: Dict[str, Any],
) -> TriggerDecision:
    reasons: List[str] = []
    event_types: List[str] = []
    material_event_types: List[str] = []
    review_event_types: List[str] = []
    price_change_bps = None
    options_iv_change = None
    due_hypotheses = 0
    due_docket_items = 0
    macro_changed = False
    position_changed = False
    indicator_state_changed = False
    options_surface_changed = False
    flow_regime_changed = False
    for row in journal_events:
        event_type = str(row.get("event_type") or "").strip()
        if not event_type:
            continue
        payload = row.get("payload") or {}
        if event_type not in event_types:
            event_types.append(event_type)
        if str(row.get("materiality") or "").strip() == "review":
            if event_type not in review_event_types:
                review_event_types.append(event_type)
        else:
            if event_type not in material_event_types:
                material_event_types.append(event_type)
        title = str(row.get("title") or event_type).strip()
        if title and title not in reasons:
            reasons.append(title)
        if event_type == "price_move" and price_change_bps is None:
            price_change_bps = payload.get("price_change_bps")
        if event_type == "options_iv_move" and options_iv_change is None:
            options_iv_change = payload.get("options_iv_change")
        if event_type == "macro_update":
            macro_changed = True
        if event_type == "position_update":
            position_changed = True
        if event_type == "indicator_update":
            indicator_state_changed = True
        if event_type == "options_surface_change":
            options_surface_changed = True
        if event_type == "flow_regime_change":
            flow_regime_changed = True
        due_hypotheses = max(due_hypotheses, int(payload.get("due_hypotheses") or 0))
        due_docket_items = max(due_docket_items, int(payload.get("due_docket_items") or 0))
    active_hypothesis_pressure = active_hypotheses > 0
    material_wake = bool(material_event_types)
    review_wake = bool(review_event_types)
    severity = "elevated" if len(material_event_types) >= 3 or macro_changed or position_changed else "normal"
    if material_wake:
        return TriggerDecision(
            run_full_cycle=True,
            reasons=reasons,
            classification="wake",
            recommended_sleep_seconds=int(supervisor_cfg.get("active_sleep_sec", 1800)),
            material_wake=True,
            price_change_bps=price_change_bps,
            options_iv_change=options_iv_change,
            macro_changed=macro_changed,
            position_changed=position_changed,
            active_hypothesis_pressure=active_hypothesis_pressure,
            indicator_state_changed=indicator_state_changed,
            options_surface_changed=options_surface_changed,
            flow_regime_changed=flow_regime_changed,
            due_hypotheses=due_hypotheses,
            due_docket_items=due_docket_items,
            event_types=event_types,
            material_event_types=material_event_types,
            review_event_types=review_event_types,
            severity=severity,
        )
    if review_wake:
        return TriggerDecision(
            run_full_cycle=True,
            reasons=reasons,
            classification="review",
            recommended_sleep_seconds=int(supervisor_cfg.get("review_sleep_sec", supervisor_cfg.get("active_sleep_sec", 1800))),
            material_wake=False,
            price_change_bps=price_change_bps,
            options_iv_change=options_iv_change,
            macro_changed=macro_changed,
            position_changed=position_changed,
            active_hypothesis_pressure=active_hypothesis_pressure,
            indicator_state_changed=indicator_state_changed,
            options_surface_changed=options_surface_changed,
            flow_regime_changed=flow_regime_changed,
            due_hypotheses=due_hypotheses,
            due_docket_items=due_docket_items,
            event_types=event_types,
            material_event_types=material_event_types,
            review_event_types=review_event_types,
            severity="normal",
        )
    return TriggerDecision(
        run_full_cycle=False,
        reasons=["no wake triggers"],
        classification="sleep",
        recommended_sleep_seconds=int(supervisor_cfg.get("idle_sleep_sec", 3600)),
        material_wake=False,
        price_change_bps=price_change_bps,
        options_iv_change=options_iv_change,
        macro_changed=macro_changed,
        position_changed=position_changed,
        active_hypothesis_pressure=active_hypothesis_pressure,
        indicator_state_changed=indicator_state_changed,
        options_surface_changed=options_surface_changed,
        flow_regime_changed=flow_regime_changed,
        due_hypotheses=due_hypotheses,
        due_docket_items=due_docket_items,
        event_types=event_types,
        material_event_types=material_event_types,
        review_event_types=review_event_types,
        severity="normal",
    )
