from __future__ import annotations

import json
from typing import Any, Dict, List

from .domain_profile import domain_asset_label, packet_domain_pack
from .util import canonical_json, sha256_text, stable_key, utc_timestamp


def _flow_regime_changed(current: Dict[str, Any], previous: Dict[str, Any], threshold_bps: float) -> bool:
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


def _json_load(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _canonical_trigger_state(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text == "trigger":
        return "trigger"
    if text == "setup":
        return "setup"
    return text or "monitor"


def _journal_payloads(
    *,
    packet: Dict[str, Any],
    due_hypotheses: int,
    due_docket_items: int,
    due_cases: int,
    supervisor_cfg: Dict[str, Any],
    now_epoch_sec: int,
) -> List[Dict[str, Any]]:
    latest_trade = (packet.get("market_regime_pack", {}) or {}).get("latest_trade") or {}
    latest_orderbook = (packet.get("flow_microstructure_pack", {}) or {}).get("latest_orderbook") or {}
    expiries = (packet.get("options_surface_pack", {}) or {}).get("expiries") or []
    first_expiry = expiries[0] if expiries else {}
    macro_db = (packet.get("macro_pack", {}) or {}).get("macro_db") or {}
    macro_semantic_state = {
        "regime_status": macro_db.get("regime_status"),
        "regime_score": macro_db.get("regime_score"),
    }
    position_aggregate = (packet.get("position_awareness_pack", {}) or {}).get("aggregate") or {}
    alpha_lab_pack = (packet.get("alpha_lab_pack", {}) or {})
    current_focus = list((alpha_lab_pack.get("focus") or [])[:3])
    review_slot_seconds = max(60, int(supervisor_cfg.get("review_sleep_sec", 900)))
    review_slot = now_epoch_sec // review_slot_seconds
    return [
        {
            "source_key": "market_price",
            "cursor_value": str(latest_trade.get("timestamp_ms") or packet.get("freshness_and_lineage", {}).get("packet_timestamp_ms") or ""),
            "payload": {
                "price": latest_trade.get("price"),
            },
        },
        {
            "source_key": "flow_regime",
            "cursor_value": str(latest_orderbook.get("timestamp_ms") or packet.get("freshness_and_lineage", {}).get("packet_timestamp_ms") or ""),
            "payload": {
                "spread_bps": latest_orderbook.get("spread_bps"),
                "bid_depth_5": latest_orderbook.get("bid_depth_5"),
                "ask_depth_5": latest_orderbook.get("ask_depth_5"),
            },
        },
        {
            "source_key": "options_surface",
            "cursor_value": str((packet.get("options_surface_pack", {}) or {}).get("snapshot_ms") or ""),
            "payload": {
                "atm_iv_avg": first_expiry.get("atm_iv_avg"),
                "put_minus_call_iv": first_expiry.get("put_minus_call_iv"),
            },
        },
        {
            "source_key": "macro_snapshot",
            "cursor_value": sha256_text(canonical_json(macro_semantic_state)),
            "payload": {
                "snapshot_ms": macro_db.get("snapshot_ms"),
                **macro_semantic_state,
            },
        },
        {
            "source_key": "position_state",
            "cursor_value": str(position_aggregate.get("position_state_hash") or ""),
            "payload": {
                "position_state_hash": position_aggregate.get("position_state_hash"),
                "completeness_state": position_aggregate.get("completeness_state"),
                "decision_safe": position_aggregate.get("decision_safe"),
            },
        },
        {
            "source_key": "indicator_state",
            "cursor_value": str(sha256_text(canonical_json((packet.get("indicator_pack", {}) or {}).get("state", [])[:16]))),
            "payload": {
                "state_hash": sha256_text(canonical_json((packet.get("indicator_pack", {}) or {}).get("state", [])[:16])),
                "levels_hash": sha256_text(canonical_json((packet.get("indicator_pack", {}) or {}).get("levels", [])[:24])),
            },
        },
        {
            "source_key": "review_queue",
            "cursor_value": f"{review_slot}:{due_hypotheses}:{due_docket_items}:{due_cases}",
            "payload": {
                "review_slot": review_slot,
                "due_hypotheses": due_hypotheses,
                "due_docket_items": due_docket_items,
                "due_cases": due_cases,
            },
        },
        {
            "source_key": "alpha_lab_attention",
            "cursor_value": sha256_text(
                canonical_json(
                    [
                        {
                            "attention_key": row.get("attention_key"),
                            "candidate_id": row.get("candidate_id"),
                            "trigger_state": row.get("trigger_state"),
                            "significance_band": row.get("significance_band"),
                            "promotion_state": row.get("promotion_state"),
                        }
                        for row in current_focus
                    ]
                )
            ),
            "payload": {
                "as_of_ms": alpha_lab_pack.get("as_of_ms"),
                "validation_state": alpha_lab_pack.get("validation_state"),
                "current_focus": current_focus,
            },
        },
    ]


def capture_scheduler_events(
    *,
    storage,
    packet: Dict[str, Any],
    due_hypotheses: int,
    due_docket_items: int,
    due_cases: int,
    supervisor_cfg: Dict[str, Any],
    now_epoch_sec: int,
) -> List[Dict[str, Any]]:
    captured_event_keys: List[str] = []
    asset_label = domain_asset_label(packet_domain_pack(packet))
    for item in _journal_payloads(
        packet=packet,
        due_hypotheses=due_hypotheses,
        due_docket_items=due_docket_items,
        due_cases=due_cases,
        supervisor_cfg=supervisor_cfg,
        now_epoch_sec=now_epoch_sec,
    ):
        source_key = item["source_key"]
        current_payload = item["payload"]
        current_cursor = item["cursor_value"]
        current_state_hash = sha256_text(canonical_json(current_payload))
        previous = storage.load_scheduler_source_cursor(source_key)
        previous_payload = _json_load(previous.get("payload_json") if previous else None, {})
        previous_cursor = str(previous.get("cursor_value") or "") if previous else ""
        price_threshold = float(supervisor_cfg.get("wake_price_change_bps", 35.0))
        iv_threshold = float(supervisor_cfg.get("wake_atm_iv_change", 1.0))
        skew_threshold = float(supervisor_cfg.get("wake_skew_change", 0.5))
        spread_threshold = float(supervisor_cfg.get("wake_spread_change_bps", 0.75))
        event_rearm_sec = max(60, int(supervisor_cfg.get("wake_event_rearm_sec", supervisor_cfg.get("review_sleep_sec", 900))))

        events: List[Dict[str, Any]] = []
        if previous:
            if source_key == "market_price":
                prev_price = previous_payload.get("price")
                cur_price = current_payload.get("price")
                if prev_price and cur_price:
                    price_change_bps = ((float(cur_price) / float(prev_price)) - 1.0) * 10_000.0
                    if abs(price_change_bps) >= price_threshold:
                        events.append(
                            {
                                "event_type": "price_move",
                                "materiality": "material",
                                "title": f"{asset_label} price moved {price_change_bps:.1f} bps",
                                "payload": {"price_change_bps": price_change_bps, **current_payload},
                            }
                        )
            elif source_key == "flow_regime":
                if _flow_regime_changed(current_payload, previous_payload, spread_threshold):
                    events.append(
                            {
                                "event_type": "flow_regime_change",
                                "materiality": "material",
                                "title": f"{asset_label} flow regime changed",
                                "payload": current_payload,
                            }
                        )
            elif source_key == "options_surface":
                current_iv = current_payload.get("atm_iv_avg")
                previous_iv = previous_payload.get("atm_iv_avg")
                if current_iv is not None and previous_iv is not None:
                    iv_change = float(current_iv) - float(previous_iv)
                    if abs(iv_change) >= iv_threshold:
                        events.append(
                            {
                                "event_type": "options_iv_move",
                                "materiality": "material",
                                "title": f"ATM IV moved {iv_change:.2f}",
                                "payload": {"options_iv_change": iv_change, **current_payload},
                            }
                        )
                current_skew = current_payload.get("put_minus_call_iv")
                previous_skew = previous_payload.get("put_minus_call_iv")
                if current_skew is not None and previous_skew is not None:
                    skew_change = float(current_skew) - float(previous_skew)
                    if abs(skew_change) >= skew_threshold:
                        events.append(
                            {
                                "event_type": "options_surface_change",
                                "materiality": "material",
                                "title": f"{asset_label} options skew changed",
                                "payload": {"skew_change": skew_change, **current_payload},
                            }
                        )
            elif source_key == "macro_snapshot":
                if current_cursor and previous_cursor and current_cursor != previous_cursor:
                    events.append(
                        {
                            "event_type": "macro_update",
                            "materiality": "material",
                            "title": "Macro snapshot changed",
                            "payload": current_payload,
                        }
                    )
            elif source_key == "position_state":
                if current_cursor and previous_cursor and current_cursor != previous_cursor:
                    events.append(
                        {
                            "event_type": "position_update",
                            "materiality": "material",
                            "title": "Position state changed",
                            "payload": current_payload,
                        }
                    )
            elif source_key == "indicator_state":
                if current_state_hash != str(previous.get("state_hash") or ""):
                    events.append(
                        {
                            "event_type": "indicator_update",
                            "materiality": "material",
                            "title": "Indicator state changed",
                            "payload": current_payload,
                        }
                    )
            elif source_key == "review_queue" and current_cursor != previous_cursor:
                if due_hypotheses > 0:
                    events.append(
                        {
                            "event_type": "hypothesis_review_due",
                            "materiality": "review",
                            "title": f"{due_hypotheses} hypotheses due for review",
                            "payload": current_payload,
                        }
                    )
            elif source_key == "alpha_lab_attention":
                previous_focus = list(previous_payload.get("current_focus") or [])
                current_focus = list(current_payload.get("current_focus") or [])
                previous_by_key = {
                    str(item.get("attention_key") or item.get("candidate_id")): item
                    for item in previous_focus
                }
                rearm_ms = max(1, int(supervisor_cfg.get("wake_event_rearm_sec", event_rearm_sec))) * 1000
                rearm_anchor_ms = int(current_payload.get("as_of_ms") or (now_epoch_sec * 1000))
                rearm_slot = rearm_anchor_ms // rearm_ms if rearm_ms > 0 else 0
                trigger_rows = [
                    item for item in current_focus
                    if _canonical_trigger_state(item.get("trigger_state")) == "trigger"
                    and (
                        _canonical_trigger_state(
                            (previous_by_key.get(str(item.get("attention_key") or item.get("candidate_id"))) or {}).get("trigger_state")
                        )
                        != "trigger"
                    )
                ]
                if trigger_rows:
                    events.append(
                        {
                            "event_type": "event_trigger",
                            "materiality": "material",
                            "title": f"{len(trigger_rows)} significant event anchors entered trigger range",
                            "payload": current_payload,
                            "key_cursor": f"{current_cursor}:{rearm_slot}",
                        }
                    )
                elif any(_canonical_trigger_state(item.get("trigger_state")) == "trigger" for item in current_focus):
                    events.append(
                        {
                            "event_type": "event_trigger",
                            "materiality": "material",
                            "title": "Significant event anchors remain in trigger range",
                            "payload": current_payload,
                            "key_cursor": f"{current_cursor}:{rearm_slot}",
                        }
                    )
                setup_rows = [
                    item for item in current_focus
                    if _canonical_trigger_state(item.get("trigger_state")) == "setup"
                    and _canonical_trigger_state(
                        (previous_by_key.get(str(item.get("attention_key") or item.get("candidate_id"))) or {}).get("trigger_state")
                    ) not in {"setup", "trigger"}
                ]
                if setup_rows:
                    events.append(
                        {
                            "event_type": "event_setup",
                            "materiality": "material",
                            "title": f"{len(setup_rows)} significant event anchors entered setup range",
                            "payload": current_payload,
                            "key_cursor": f"{current_cursor}:{rearm_slot}",
                        }
                    )
                elif not any(_canonical_trigger_state(item.get("trigger_state")) == "trigger" for item in current_focus) and any(
                    _canonical_trigger_state(item.get("trigger_state")) == "setup" for item in current_focus
                ):
                    events.append(
                        {
                            "event_type": "event_setup",
                            "materiality": "material",
                            "title": "Significant event anchors remain in setup range",
                            "payload": current_payload,
                            "key_cursor": f"{current_cursor}:{rearm_slot}",
                        }
                    )
                if current_cursor != previous_cursor and not trigger_rows and not setup_rows:
                    events.append(
                        {
                            "event_type": "event_state_change",
                            "materiality": "material",
                            "title": "Alpha lab attention changed",
                            "payload": current_payload,
                        }
                    )
                if due_docket_items > 0:
                    events.append(
                        {
                            "event_type": "docket_due",
                            "materiality": "review",
                            "title": f"{due_docket_items} docket items due",
                            "payload": current_payload,
                        }
                    )
                if due_cases > 0:
                    events.append(
                        {
                            "event_type": "due_cases",
                            "materiality": "review",
                            "title": f"{due_cases} cases due for wake",
                            "payload": current_payload,
                        }
                    )

        storage.upsert_scheduler_source_cursor(
            source_key=source_key,
            cursor_value=current_cursor,
            state_hash=current_state_hash,
            payload=current_payload,
        )
        for event in events:
            event_cursor = str(event.get("key_cursor") or current_cursor)
            event_key = stable_key(source_key, event_cursor, event["event_type"], max_slug_len=40)
            if storage.append_scheduler_journal_event(
                event_key=event_key,
                source_key=source_key,
                source_cursor=event_cursor,
                event_type=event["event_type"],
                materiality=event["materiality"],
                title=event["title"],
                payload={
                    **event["payload"],
                    "captured_at_utc": utc_timestamp(),
                    "source_key": source_key,
                },
                state_hash=current_state_hash,
            ):
                captured_event_keys.append(event_key)
    return storage.load_pending_scheduler_journal_events(
        limit=int(supervisor_cfg.get("journal_max_pending_events", 64))
    )
