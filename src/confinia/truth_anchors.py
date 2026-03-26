from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence

from .util import canonical_json, sha256_text

INVALIDATING_TRUTH_KEYS: tuple[str, ...] = (
    "position_state_hash",
    "decision_gate_hash",
)


def _clean_anchor(anchor: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(anchor, dict):
        return {}
    return {str(key): value for key, value in anchor.items() if value not in (None, "", [], {})}


def indicator_state_hash_from_packet(packet: Dict[str, Any]) -> str | None:
    indicator = (packet.get("indicator_pack") or {}) if isinstance(packet, dict) else {}
    levels = []
    for row in list(indicator.get("levels") or [])[:24]:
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
    for row in list(indicator.get("state") or [])[:16]:
        state.append(
            {
                "component": row.get("component"),
                "stream": row.get("stream"),
                "last_timestamp_ms": row.get("last_timestamp_ms"),
            }
        )
    if not levels and not state:
        return None
    return sha256_text(canonical_json({"levels": levels, "state": state}))


def macro_state_hash_from_packet(packet: Dict[str, Any]) -> str | None:
    macro_db = ((packet.get("macro_pack") or {}).get("macro_db") or {}) if isinstance(packet, dict) else {}
    payload = {
        "snapshot_ms": macro_db.get("snapshot_ms"),
        "regime_status": macro_db.get("regime_status"),
        "regime_score": macro_db.get("regime_score"),
        "issues": list(macro_db.get("issues") or []),
    }
    payload = {key: value for key, value in payload.items() if value not in (None, "", [], {})}
    if not payload:
        return None
    return sha256_text(canonical_json(payload))


def options_surface_hash_from_packet(packet: Dict[str, Any]) -> str | None:
    surface = (packet.get("options_surface_pack") or {}) if isinstance(packet, dict) else {}
    expiries = []
    for row in list(surface.get("expiries") or [])[:3]:
        expiries.append(
            {
                "expiry": row.get("expiry"),
                "atm_iv_avg": row.get("atm_iv_avg"),
                "put_minus_call_iv": row.get("put_minus_call_iv"),
                "butterfly_25d": row.get("butterfly_25d") or row.get("bfly_25d"),
            }
        )
    payload = {
        "snapshot_ms": surface.get("snapshot_ms"),
        "underlying_price": surface.get("underlying_price"),
        "issues": list(surface.get("issues") or []),
        "expiries": expiries,
    }
    payload = {key: value for key, value in payload.items() if value not in (None, "", [], {})}
    if not payload:
        return None
    return sha256_text(canonical_json(payload))


def alpha_lab_state_hash_from_packet(packet: Dict[str, Any]) -> str | None:
    alpha = (packet.get("alpha_lab_pack") or {}) if isinstance(packet, dict) else {}
    payload = {
        "validation_state": alpha.get("validation_state"),
        "actionability": alpha.get("actionability"),
        "lab_run_key": alpha.get("lab_run_key"),
        "focus": [
            {
                "attention_key": row.get("attention_key"),
                "candidate_id": row.get("candidate_id"),
                "sleeve_id": row.get("sleeve_id"),
                "trigger_state": row.get("trigger_state"),
                "significance_band": row.get("significance_band"),
                "promotion_state": row.get("promotion_state"),
            }
            for row in list(alpha.get("focus") or [])[:12]
        ],
    }
    payload = {key: value for key, value in payload.items() if value not in (None, "", [], {})}
    if not payload:
        return None
    return sha256_text(canonical_json(payload))


def decision_gate_hash_from_packet(packet: Dict[str, Any]) -> str | None:
    gate = ((packet.get("freshness_and_lineage") or {}).get("primary_decision_gate") or {}) if isinstance(packet, dict) else {}
    payload = {
        "status": gate.get("status"),
        "mode": gate.get("mode"),
        "current_packet_admissible": gate.get("current_packet_admissible"),
        "inventory_management_allowed": gate.get("inventory_management_allowed"),
        "directional_routing_allowed": gate.get("directional_routing_allowed"),
        "fresh_directional_sponsorship_allowed": gate.get("fresh_directional_sponsorship_allowed"),
        "blocking_reasons": list(gate.get("blocking_reasons") or []),
        "sponsorship_blocking_reasons": list(gate.get("sponsorship_blocking_reasons") or []),
        "confirmation_status": ((gate.get("confirmation") or {}).get("status")),
        "confirmed_packets": list(((gate.get("confirmation") or {}).get("confirmed_packets") or [])),
    }
    payload = {key: value for key, value in payload.items() if value not in (None, "", [], {})}
    if not payload:
        return None
    return sha256_text(canonical_json(payload))


def truth_anchor_from_packet(packet: Dict[str, Any]) -> Dict[str, Any]:
    aggregate = ((packet.get("position_awareness_pack") or {}).get("aggregate") or {}) if isinstance(packet, dict) else {}
    alpha = (packet.get("alpha_lab_pack") or {}) if isinstance(packet, dict) else {}
    anchor = {
        "anchor_version": 1,
        "generated_at_utc": packet.get("generated_at_utc") if isinstance(packet, dict) else None,
        "position_state_hash": aggregate.get("position_state_hash"),
        "decision_gate_hash": decision_gate_hash_from_packet(packet),
        "indicator_state_hash": indicator_state_hash_from_packet(packet),
        "macro_state_hash": macro_state_hash_from_packet(packet),
        "options_surface_hash": options_surface_hash_from_packet(packet),
        "alpha_lab_state_hash": alpha_lab_state_hash_from_packet(packet),
        "alpha_lab_run_key": alpha.get("lab_run_key"),
    }
    return _clean_anchor(anchor)


def compare_truth_anchors(
    stored_anchor: Dict[str, Any] | None,
    current_anchor: Dict[str, Any] | None,
    *,
    keys: Sequence[str] | None = None,
) -> List[str]:
    stored = _clean_anchor(stored_anchor)
    current = _clean_anchor(current_anchor)
    if not stored or not current:
        return []
    candidate_keys = list(keys or INVALIDATING_TRUTH_KEYS)
    conflicts: List[str] = []
    for key in candidate_keys:
        if key not in stored or key not in current:
            continue
        if stored.get(key) != current.get(key):
            conflicts.append(key)
    return conflicts


def truth_anchor_matches(
    stored_anchor: Dict[str, Any] | None,
    current_anchor: Dict[str, Any] | None,
    *,
    keys: Sequence[str] | None = None,
) -> bool:
    return not compare_truth_anchors(stored_anchor, current_anchor, keys=keys)


def truth_anchor_issue_text(conflicts: Iterable[str]) -> str:
    parts = [str(item).strip() for item in conflicts if str(item).strip()]
    return ", ".join(parts) if parts else "none"
