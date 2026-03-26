from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence

from .db import connect_read_only
from .domain_profile import domain_price_symbol
from .truth_anchors import truth_anchor_from_packet
from .util import ensure_dir, stable_key, utc_timestamp, write_json


HOUR_MS = 3_600_000


def _proposal_cfg(program) -> Dict[str, Any]:
    cfg = getattr(program, "proposal_evaluation", {}) or {}
    default_price_symbol = domain_price_symbol(program)
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "price_source": str(cfg.get("price_source", "coinbase_spot")),
        "price_market": str(cfg.get("price_market", "spot")),
        "price_symbol": str(cfg.get("price_symbol", default_price_symbol)),
        "price_interval": str(cfg.get("price_interval", "1h")),
        "horizons_hours": [int(item) for item in (cfg.get("horizons_hours") or [4, 24, 72, 168])],
        "confidence_buckets": [float(item) for item in (cfg.get("confidence_buckets") or [0.35, 0.5, 0.65, 0.8])],
        "max_open_proposals": int(cfg.get("max_open_proposals", 256) or 256),
    }


def _confidence_bucket(confidence: float, thresholds: Sequence[float]) -> str:
    ordered = sorted(float(item) for item in thresholds)
    lower = 0.0
    for threshold in ordered:
        if confidence < threshold:
            return f"{lower:.2f}-{threshold:.2f}"
        lower = threshold
    return f"{lower:.2f}-1.00"


def _evaluation_mode(action: str) -> str:
    return {
        "buy": "directional_long",
        "sell": "directional_short",
    }.get(str(action).strip(), "not_generically_evaluable")


def _proposal_case_key(case_manifests: Sequence[Dict[str, Any]], hypothesis_key: str | None) -> str | None:
    if not hypothesis_key:
        return None
    for item in case_manifests:
        hypotheses = set(item.get("linked_hypotheses", []) or [])
        hypotheses.update(
            [
                proposal.get("hypothesis_key")
                for proposal in (item.get("case_output") or {}).get("ranked_proposals", [])
                if proposal.get("hypothesis_key")
            ]
        )
        if hypothesis_key in hypotheses:
            return item.get("case_key")
    return None


def _entry_utc(timestamp_ms: int | None) -> str | None:
    if timestamp_ms is None:
        return None
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fetch_candles(
    conn,
    *,
    source: str,
    market: str,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select open_time_ms, close_time_ms, open, high, low, close
            from macro_candles
            where source = %s
              and market = %s
              and symbol = %s
              and interval = %s
              and is_closed = true
              and close_time_ms >= %s
              and close_time_ms <= %s
            order by close_time_ms asc
            """,
            (source, market, symbol, interval, int(start_ms), int(end_ms)),
        )
        return [dict(row) for row in cur.fetchall()]


def _directional_outcome(
    *,
    proposal: Dict[str, Any],
    horizon_hours: int,
    as_of_ms: int,
    candles: Sequence[Dict[str, Any]],
    confidence_bucket: str,
) -> Dict[str, Any]:
    entry_timestamp_ms = int(proposal.get("entry_timestamp_ms") or 0)
    target_timestamp_ms = entry_timestamp_ms + (int(horizon_hours) * HOUR_MS)
    if as_of_ms < target_timestamp_ms:
        return {
            "proposal_key": proposal["proposal_key"],
            "horizon_hours": int(horizon_hours),
            "status": "open",
            "target_timestamp_ms": target_timestamp_ms,
            "settled_timestamp_ms": None,
            "realized_price": None,
            "realized_return_bps": None,
            "signed_return_bps": None,
            "max_favorable_bps": None,
            "max_adverse_bps": None,
            "hit": None,
            "confidence_bucket": confidence_bucket,
            "outcome_label": None,
            "notes": "awaiting horizon settlement",
        }
    entry_price = proposal.get("entry_price")
    if entry_price in (None, 0):
        return {
            "proposal_key": proposal["proposal_key"],
            "horizon_hours": int(horizon_hours),
            "status": "unscorable",
            "target_timestamp_ms": target_timestamp_ms,
            "settled_timestamp_ms": None,
            "realized_price": None,
            "realized_return_bps": None,
            "signed_return_bps": None,
            "max_favorable_bps": None,
            "max_adverse_bps": None,
            "hit": None,
            "confidence_bucket": confidence_bucket,
            "outcome_label": None,
            "notes": "missing entry_price",
        }
    settlement = next((row for row in candles if int(row["close_time_ms"]) >= target_timestamp_ms), None)
    if settlement is None:
        return {
            "proposal_key": proposal["proposal_key"],
            "horizon_hours": int(horizon_hours),
            "status": "open",
            "target_timestamp_ms": target_timestamp_ms,
            "settled_timestamp_ms": None,
            "realized_price": None,
            "realized_return_bps": None,
            "signed_return_bps": None,
            "max_favorable_bps": None,
            "max_adverse_bps": None,
            "hit": None,
            "confidence_bucket": confidence_bucket,
            "outcome_label": None,
            "notes": "missing settlement candle",
        }
    window = [row for row in candles if int(row["close_time_ms"]) <= int(settlement["close_time_ms"])]
    side = 1.0 if proposal["evaluation_mode"] == "directional_long" else -1.0
    realized_price = float(settlement["close"])
    realized_return_bps = ((realized_price / float(entry_price)) - 1.0) * 10_000.0
    signed_return_bps = side * realized_return_bps
    signed_extremes: List[float] = []
    for row in window:
        signed_extremes.append(side * (((float(row["high"]) / float(entry_price)) - 1.0) * 10_000.0))
        signed_extremes.append(side * (((float(row["low"]) / float(entry_price)) - 1.0) * 10_000.0))
    max_favorable_bps = max(signed_extremes) if signed_extremes else signed_return_bps
    max_adverse_bps = min(signed_extremes) if signed_extremes else signed_return_bps
    if signed_return_bps >= 75.0:
        outcome_label = "strong_positive"
    elif signed_return_bps > 0.0:
        outcome_label = "positive"
    elif signed_return_bps <= -75.0:
        outcome_label = "strong_negative"
    else:
        outcome_label = "negative"
    return {
        "proposal_key": proposal["proposal_key"],
        "horizon_hours": int(horizon_hours),
        "status": "settled",
        "target_timestamp_ms": target_timestamp_ms,
        "settled_timestamp_ms": int(settlement["close_time_ms"]),
        "realized_price": realized_price,
        "realized_return_bps": realized_return_bps,
        "signed_return_bps": signed_return_bps,
        "max_favorable_bps": max_favorable_bps,
        "max_adverse_bps": max_adverse_bps,
        "hit": signed_return_bps > 0.0,
        "confidence_bucket": confidence_bucket,
        "outcome_label": outcome_label,
        "notes": f"settled_on_close_time_ms={int(settlement['close_time_ms'])}",
    }


def reconcile_proposal_ledger(
    *,
    storage,
    program,
    data_sources,
    run_id: str,
    run_dir: Path,
    packet: Dict[str, Any],
    final_chief_output: Dict[str, Any],
    artifact_manifest: Dict[str, Any],
    case_manifests: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    cfg = _proposal_cfg(program)
    audit_root = ensure_dir(run_dir / "evaluation")
    entry_price = (packet.get("market_regime_pack") or {}).get("latest_trade", {}).get("price")
    entry_timestamp_ms = int((packet.get("freshness_and_lineage") or {}).get("packet_timestamp_ms") or 0) or None
    proposal_artifacts = {
        int(item["rank"]): item
        for item in artifact_manifest.get("proposal_artifacts", [])
    }
    recorded: List[str] = []
    truth_anchor = truth_anchor_from_packet(packet)
    for rank, proposal in enumerate(final_chief_output.get("ranked_proposals", []), start=1):
        proposal_key = stable_key(
            run_id,
            str(rank),
            proposal.get("hypothesis_key") or "global",
            proposal["action"],
            proposal["venue"],
        )
        evaluation_mode = _evaluation_mode(str(proposal.get("action") or ""))
        storage.upsert_proposal_ledger_entry(
            proposal_key=proposal_key,
            run_id=run_id,
            case_key=_proposal_case_key(case_manifests, proposal.get("hypothesis_key")),
            hypothesis_key=proposal.get("hypothesis_key"),
            rank=rank,
            action=proposal["action"],
            venue=proposal["venue"],
            expression=proposal["expression"],
            thesis=proposal["thesis"],
            why_now=proposal["why_now"],
            trigger_text=proposal["trigger"],
            invalidation=proposal["invalidation"],
            position_interaction=proposal["position_interaction"],
            max_loss_expression=proposal["max_loss_expression"],
            confidence=float(proposal.get("confidence", 0.0)),
            novelty_score=float(proposal.get("novelty_score", 0.0)),
            numeric_evidence_state=str(proposal.get("numeric_evidence_state") or "insufficient"),
            numeric_evidence_summary=str(proposal.get("numeric_evidence_summary") or ""),
            missing_context_warnings=list(proposal.get("missing_context_warnings", [])),
            evaluation_mode=evaluation_mode,
            entry_price=float(entry_price) if entry_price is not None else None,
            entry_timestamp_ms=entry_timestamp_ms,
            entry_timestamp_utc=_entry_utc(entry_timestamp_ms),
            source_provider=cfg["price_source"],
            source_market=cfg["price_market"],
            source_symbol=cfg["price_symbol"],
            artifact_manifest=proposal_artifacts.get(rank, {}),
            proposal_payload=proposal,
            summary=f"{proposal['action']} {proposal['venue']} | {proposal['expression']}",
            truth_anchor=truth_anchor,
        )
        recorded.append(proposal_key)

    manifest: Dict[str, Any] = {
        "generated_at_utc": utc_timestamp(),
        "run_id": run_id,
        "recorded_proposal_keys": recorded,
        "evaluation_enabled": cfg["enabled"],
        "issues": [],
        "settled_outcomes": [],
    }
    if not cfg["enabled"]:
        manifest["scorecard"] = storage.load_proposal_scorecard()
        write_json(audit_root / "proposal_ledger_manifest.json", manifest)
        return manifest

    macro_cfg = data_sources.macro
    if not bool(macro_cfg.get("enabled", False)):
        manifest["issues"].append("macro_source_disabled")
        manifest["scorecard"] = storage.load_proposal_scorecard()
        write_json(audit_root / "proposal_ledger_manifest.json", manifest)
        return manifest

    proposals = [item for item in storage.load_open_proposals(limit=cfg["max_open_proposals"]) if item.get("source_symbol") == cfg["price_symbol"]]
    if not proposals:
        manifest["scorecard"] = storage.load_proposal_scorecard()
        write_json(audit_root / "proposal_ledger_manifest.json", manifest)
        return manifest
    as_of_ms = int((packet.get("freshness_and_lineage") or {}).get("packet_timestamp_ms") or 0)
    earliest_start_ms = min(int(item.get("entry_timestamp_ms") or as_of_ms) for item in proposals)
    try:
        conn = connect_read_only(macro_cfg)
        candles = _fetch_candles(
            conn,
            source=cfg["price_source"],
            market=cfg["price_market"],
            symbol=cfg["price_symbol"],
            interval=cfg["price_interval"],
            start_ms=max(0, earliest_start_ms - HOUR_MS),
            end_ms=as_of_ms,
        )
        conn.close()
    except Exception as exc:  # noqa: BLE001
        manifest["issues"].append(f"evaluation_query_failed:{exc}")
        manifest["scorecard"] = storage.load_proposal_scorecard()
        write_json(audit_root / "proposal_ledger_manifest.json", manifest)
        return manifest

    for proposal in proposals:
        confidence_bucket = _confidence_bucket(float(proposal.get("confidence") or 0.0), cfg["confidence_buckets"])
        for horizon in cfg["horizons_hours"]:
            if proposal["evaluation_mode"] not in {"directional_long", "directional_short"}:
                outcome = {
                    "proposal_key": proposal["proposal_key"],
                    "horizon_hours": int(horizon),
                    "status": "not_generically_evaluable",
                    "target_timestamp_ms": int((proposal.get("entry_timestamp_ms") or as_of_ms) + (int(horizon) * HOUR_MS)),
                    "settled_timestamp_ms": None,
                    "realized_price": None,
                    "realized_return_bps": None,
                    "signed_return_bps": None,
                    "max_favorable_bps": None,
                    "max_adverse_bps": None,
                    "hit": None,
                    "confidence_bucket": confidence_bucket,
                    "outcome_label": None,
                    "notes": f"evaluation_mode={proposal['evaluation_mode']}",
                }
            else:
                window = [
                    row
                    for row in candles
                    if int(row["close_time_ms"]) >= int(proposal.get("entry_timestamp_ms") or 0)
                ]
                outcome = _directional_outcome(
                    proposal=proposal,
                    horizon_hours=int(horizon),
                    as_of_ms=as_of_ms,
                    candles=window,
                    confidence_bucket=confidence_bucket,
                )
            storage.upsert_proposal_outcome(
                proposal_key=proposal["proposal_key"],
                horizon_hours=outcome["horizon_hours"],
                status=outcome["status"],
                target_timestamp_ms=outcome["target_timestamp_ms"],
                settled_timestamp_ms=outcome["settled_timestamp_ms"],
                realized_price=outcome["realized_price"],
                realized_return_bps=outcome["realized_return_bps"],
                signed_return_bps=outcome["signed_return_bps"],
                max_favorable_bps=outcome["max_favorable_bps"],
                max_adverse_bps=outcome["max_adverse_bps"],
                hit=outcome["hit"],
                confidence_bucket=outcome["confidence_bucket"],
                outcome_label=outcome["outcome_label"],
                notes=outcome["notes"],
            )
            if outcome["status"] == "settled":
                manifest["settled_outcomes"].append(outcome)

    manifest["scorecard"] = storage.load_proposal_scorecard()
    write_json(audit_root / "proposal_ledger_manifest.json", manifest)
    return manifest
