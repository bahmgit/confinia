from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .domain_profile import domain_asset_label, packet_domain_pack
from .render import (
    render_dashboard_html,
    render_line_chart_svg,
    render_notebook,
    render_proposal_dossier,
    render_volume_chart_svg,
)
from .util import ensure_dir, write_json, write_text


def build_dashboard_dataset(packet: Dict[str, Any], chief_output: Dict[str, Any]) -> Dict[str, Any]:
    trade_bars = packet.get("market_regime_pack", {}).get("trade_bars", [])
    spread_bars = packet.get("flow_microstructure_pack", {}).get("spread_bars", [])
    latest_trade = packet.get("market_regime_pack", {}).get("latest_trade") or {}
    latest_orderbook = packet.get("flow_microstructure_pack", {}).get("latest_orderbook") or {}
    return {
        "generated_at_utc": packet["generated_at_utc"],
        "latest_trade": latest_trade,
        "latest_orderbook": latest_orderbook,
        "trade_bars": trade_bars,
        "spread_bars": spread_bars,
        "indicator_levels": packet.get("indicator_pack", {}).get("levels", []),
        "indicator_requests": packet.get("indicator_request_pack", {}),
        "options_surface": packet.get("options_surface_pack", {}),
        "macro_pack": packet.get("macro_pack", {}),
        "position_awareness": packet.get("position_awareness_pack", {}),
        "event_context": packet.get("event_context_pack", {}),
        "ranked_proposals": chief_output.get("ranked_proposals", []),
        "adjudications": chief_output.get("adjudications", []),
        "forecast_contracts": chief_output.get("forecast_contracts", []),
        "process_findings": chief_output.get("process_findings", []),
        "provisional_truth_summary": chief_output.get("provisional_truth_summary"),
    }


def _proposal_overlays(packet: Dict[str, Any]) -> List[Dict[str, Any]]:
    overlays = []
    for level in packet.get("indicator_pack", {}).get("levels", [])[:8]:
        overlays.append({"label": f"{level['indicator_type']} {level['timeframe']}", "value": level.get("price")})
    return overlays


def generate_artifacts(*, run_dir: Path, packet: Dict[str, Any], chief_output: Dict[str, Any]) -> Dict[str, Any]:
    asset_label = domain_asset_label(packet_domain_pack(packet))
    dashboard_dir = ensure_dir(run_dir / "dashboard")
    proposals_dir = ensure_dir(run_dir / "proposals")
    dataset = build_dashboard_dataset(packet, chief_output)
    data_path = dashboard_dir / "dashboard_data.json"
    write_json(data_path, dataset)

    trade_points = [
        (float(row["bucket_ms"]), float(row.get("close_px") or row.get("open_px") or 0.0))
        for row in dataset.get("trade_bars", [])
        if row.get("close_px") or row.get("open_px")
    ]
    spread_points = [
        (float(row["bucket_ms"]), float(row.get("avg_spread_bps") or 0.0))
        for row in dataset.get("spread_bars", [])
    ]
    options_points = [
        (float(idx), float(item.get("atm_iv_avg") or 0.0))
        for idx, item in enumerate(dataset.get("options_surface", {}).get("expiries", []), start=1)
        if item.get("atm_iv_avg") is not None
    ]
    chart_paths: List[Path] = []
    chart_specs = [
        (dashboard_dir / "price.svg", render_line_chart_svg(f"{asset_label} Price", trade_points, _proposal_overlays(packet))),
        (dashboard_dir / "volume.svg", render_volume_chart_svg("Trade Volume", dataset.get("trade_bars", []))),
        (dashboard_dir / "spread.svg", render_line_chart_svg("Spread Bps", spread_points)),
        (dashboard_dir / "options_iv.svg", render_line_chart_svg("ATM IV Term Structure", options_points)),
    ]
    for path, svg in chart_specs:
        write_text(path, svg)
        chart_paths.append(path)

    aggregate = packet.get("position_awareness_pack", {}).get("aggregate", {})
    packet_overview = {
        "symbol": packet["symbol"],
        "packet_timestamp_ms": packet["freshness_and_lineage"]["packet_timestamp_ms"],
        "position_ready": aggregate.get("ready"),
        "position_observation_ready": aggregate.get("observation_ready"),
        "position_execution_ready": aggregate.get("execution_ready"),
        "macro_snapshot_ms": packet.get("macro_pack", {}).get("macro_db", {}).get("snapshot_ms"),
        "latest_price": (packet.get("market_regime_pack", {}).get("latest_trade") or {}).get("price"),
    }
    dashboard_html = render_dashboard_html(
        title=f"Confinia Dashboard {packet['generated_at_utc']}",
        executive_summary=chief_output["executive_summary"],
        chart_files=chart_paths,
        proposals=chief_output.get("ranked_proposals", []),
        packet_overview=packet_overview,
        provisional_truth_summary=chief_output.get("provisional_truth_summary"),
        process_findings=chief_output.get("process_findings", []),
    )
    dashboard_path = dashboard_dir / "index.html"
    write_text(dashboard_path, dashboard_html)

    proposal_artifacts = []
    for rank, proposal in enumerate(chief_output.get("ranked_proposals", []), start=1):
        proposal_dir = ensure_dir(proposals_dir / f"proposal_{rank:02d}_{proposal['hypothesis_key']}")
        dossier_path = proposal_dir / "dossier.md"
        write_text(dossier_path, render_proposal_dossier(proposal, chart_paths, chief_output=chief_output))
        notebook_path = proposal_dir / "analysis.ipynb"
        write_json(notebook_path, render_notebook(run_dir / "research_packet.json", proposal, data_path))
        proposal_json_path = proposal_dir / "proposal.json"
        write_json(proposal_json_path, proposal)
        proposal_artifacts.append(
            {
                "rank": rank,
                "hypothesis_key": proposal["hypothesis_key"],
                "dossier_path": str(dossier_path),
                "notebook_path": str(notebook_path),
                "proposal_json_path": str(proposal_json_path),
            }
        )
    return {
        "dashboard_data_path": str(data_path),
        "dashboard_path": str(dashboard_path),
        "chart_paths": [str(path) for path in chart_paths],
        "proposal_artifacts": proposal_artifacts,
    }
