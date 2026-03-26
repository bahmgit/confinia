from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .domain_profile import packet_domain_pack, replace_domain_text
from .util import ensure_dir, stable_key, utc_timestamp, write_json, write_text


DEFAULT_ACTORS: List[Dict[str, Any]] = [
    {"actor_key": "etf_allocator", "label": "ETF allocator", "style": "slow_flow", "description": "Creates steady directional demand or supply from allocation decisions."},
    {"actor_key": "perp_momentum", "label": "Perp momentum", "style": "fast_flow", "description": "Amplifies short-horizon continuation and liquidation dynamics."},
    {"actor_key": "options_dealer", "label": "Options dealer", "style": "hedging_flow", "description": "Transfers surface changes into hedging pressure and convexity effects."},
    {"actor_key": "basis_arb", "label": "Basis arbitrage", "style": "carry_flow", "description": "Responds to basis dislocations, funding, and cross-venue spreads."},
    {"actor_key": "macro_allocator", "label": "Macro allocator", "style": "cross_asset", "description": "Moves on rates, liquidity, and cross-asset narrative shifts."},
    {"actor_key": "risk_manager", "label": "Risk manager", "style": "constraint", "description": "Cuts or adds exposure when volatility, drawdown, or mandate thresholds change."},
]


def _top_active_sleeves(packet_view: Dict[str, Any], *, limit: int = 4) -> List[Dict[str, Any]]:
    deployment = (packet_view.get("deployment_preview_pack") or {}) if isinstance(packet_view, dict) else {}
    sleeves = list(deployment.get("active_sleeves") or [])
    out: List[Dict[str, Any]] = []
    for row in sleeves[: max(1, limit)]:
        out.append(
            {
                "sleeve_id": row.get("sleeve_id"),
                "candidate_id": row.get("candidate_id"),
                "recommended_side": row.get("recommended_side"),
                "weight": row.get("weight"),
                "predicate_summary": row.get("predicate_summary"),
                "operative_label": row.get("operative_label"),
                "hedge_overlay": ((row.get("instrument_expression") or {}).get("hedge_overlay")),
                "judge_prior_score": row.get("judge_prior_score"),
                "historical_reward_mean": row.get("historical_reward_mean"),
                "controller_score": row.get("controller_score"),
                "deployment_program": row.get("deployment_program"),
                "supervisory_program": row.get("supervisory_program"),
            }
        )
    return out


def _inventory_state(packet_view: Dict[str, Any]) -> Dict[str, Any]:
    positions = (packet_view.get("position_awareness_pack") or {}) if isinstance(packet_view, dict) else {}
    aggregate = (positions.get("aggregate") or {}) if isinstance(positions, dict) else {}
    position_backend = (positions.get("position_backend") or {}) if isinstance(positions, dict) else {}
    return {
        "decision_safe": aggregate.get("decision_safe"),
        "gross_delta": aggregate.get("gross_delta"),
        "net_delta": aggregate.get("net_delta"),
        "live_positions": list((position_backend.get("positions") or []))[:4],
    }


def _decision_lenses(packet_view: Dict[str, Any], *, case_payload: Dict[str, Any] | None) -> List[Dict[str, Any]]:
    alpha_lab = (packet_view.get("alpha_lab_pack") or {}) if isinstance(packet_view, dict) else {}
    deployment = (packet_view.get("deployment_preview_pack") or {}) if isinstance(packet_view, dict) else {}
    options = (packet_view.get("options_surface_pack") or {}) if isinstance(packet_view, dict) else {}
    macro = (packet_view.get("macro_pack") or {}) if isinstance(packet_view, dict) else {}
    positions = _inventory_state(packet_view)
    return [
        {
            "lens": "alpha_lab",
            "summary": f"{int(((alpha_lab.get('summary') or {}).get('ready_candidate_count') or 0))} ready candidates and {int(((alpha_lab.get('summary') or {}).get('promoted_sleeve_count') or 0))} promoted sleeves.",
        },
        {
            "lens": "deployment",
            "summary": f"Deployment mode {deployment.get('deployment_mode') or 'unknown'} with {int(((deployment.get('portfolio_blueprint') or {}).get('active_sleeve_count') or 0))} active sleeves.",
        },
        {
            "lens": "inventory",
            "summary": f"Decision safe {positions.get('decision_safe')}, net delta {positions.get('net_delta')}.",
        },
        {
            "lens": "options",
            "summary": f"{len(list(options.get('expiries') or []))} near expiries available; issues {', '.join(options.get('issues', [])) or 'none'}.",
        },
        {
            "lens": "macro",
            "summary": f"Macro regime {((macro.get('macro_db') or {}).get('regime_status') or 'unknown')}.",
        },
        {
            "lens": "case",
            "summary": f"{str((case_payload or {}).get('title') or 'No case title')} | {str((case_payload or {}).get('summary') or '').strip() or 'No case summary'}",
        },
    ]


def _intervention_menu(packet_view: Dict[str, Any]) -> List[Dict[str, Any]]:
    domain_pack = packet_domain_pack(packet_view)
    deployment = (packet_view.get("deployment_preview_pack") or {}) if isinstance(packet_view, dict) else {}
    execution = (deployment.get("execution_posture") or {}) if isinstance(deployment, dict) else {}
    inventory_targets = (deployment.get("inventory_targets") or {}) if isinstance(deployment, dict) else {}
    active_sleeves = list(deployment.get("active_sleeves") or [])
    interventions: List[Dict[str, Any]] = [
        {
            "action": "monitor",
            "summary": "Hold the current sleeve set and wait for trigger or regime changes.",
            "available": True,
        }
    ]
    if active_sleeves:
        interventions.append(
            {
                "action": "reweight_sleeves",
                "summary": "Reallocate across already active promoted/challenger sleeves.",
                "available": True,
            }
        )
    if bool(inventory_targets.get("management_only")):
        interventions.append(
            {
                "action": "trim_inventory",
                "summary": replace_domain_text(
                    "Reduce already-proven PRIMARY exposure while fresh sponsorship is blocked.",
                    domain_pack,
                ),
                "available": True,
            }
        )
    if bool(execution.get("hedge_friendly")):
        interventions.append(
            {
                "action": "overlay_hedge",
                "summary": "Prefer optional hedge overlays when scenario stress confirms.",
                "available": True,
            }
        )
    if bool(inventory_targets.get("fresh_add_allowed")):
        interventions.append(
            {
                "action": "sponsor_add",
                "summary": "Fresh directional adds are admissible if scenario conditions validate.",
                "available": True,
            }
        )
    return interventions


def _world_tensions(packet_view: Dict[str, Any]) -> List[Dict[str, Any]]:
    domain_pack = packet_domain_pack(packet_view)
    alpha_lab = (packet_view.get("alpha_lab_pack") or {}) if isinstance(packet_view, dict) else {}
    deployment = (packet_view.get("deployment_preview_pack") or {}) if isinstance(packet_view, dict) else {}
    gate = (((packet_view.get("freshness_and_lineage") or {}).get("primary_decision_gate") or {})) if isinstance(packet_view, dict) else {}
    macro = ((packet_view.get("macro_pack") or {}).get("macro_db") or {}) if isinstance(packet_view, dict) else {}
    tensions: List[Dict[str, Any]] = []
    if not bool(gate.get("fresh_directional_sponsorship_allowed")) and bool((deployment.get("inventory_targets") or {}).get("management_only")):
        tensions.append(
            {
                "label": "management_without_fresh_sponsorship",
                "summary": replace_domain_text(
                    "Fresh sponsorship is blocked, but the desk may still manage already-proven PRIMARY inventory.",
                    domain_pack,
                ),
            }
        )
    if int(((alpha_lab.get("summary") or {}).get("promoted_sleeve_count") or 0)) <= 0 and int(((alpha_lab.get("summary") or {}).get("challenger_sleeve_count") or 0)) > 0:
        tensions.append(
            {
                "label": "challenger_without_promoted_consensus",
                "summary": "The lab sees active challengers, but no promoted sleeve consensus yet.",
            }
        )
    if bool((deployment.get("execution_posture") or {}).get("macro_caution")):
        tensions.append(
            {
                "label": "macro_caution_vs_local_edge",
                "summary": f"Macro regime {macro.get('regime_status') or 'unknown'} is cautionary against otherwise local sleeve strength.",
            }
        )
    return tensions


def _unknowns(packet_view: Dict[str, Any], spec: Dict[str, Any]) -> List[str]:
    unknowns = [str(item).strip() for item in list(spec.get("watch_variables") or []) if str(item).strip()]
    options = (packet_view.get("options_surface_pack") or {}) if isinstance(packet_view, dict) else {}
    if list(options.get("issues") or []):
        unknowns.extend([f"options_issue:{item}" for item in list(options.get("issues") or [])[:4]])
    return list(dict.fromkeys(unknowns))


def request_kind(request: Dict[str, Any]) -> str:
    explicit = str(request.get("request_kind") or "").strip().lower()
    if explicit:
        return explicit
    if request.get("experiment_spec"):
        return "lab_research"
    if request.get("scenario_spec"):
        return "scenario_lab"
    return "analysis"


def is_scenario_request(request: Dict[str, Any]) -> bool:
    return request_kind(request) == "scenario_lab"


def normalize_scenario_spec(request: Dict[str, Any]) -> Dict[str, Any]:
    spec = dict(request.get("scenario_spec") or {})
    actors = spec.get("actor_set") or []
    actor_set = [str(item).strip() for item in actors if str(item).strip()]
    if not actor_set:
        actor_set = ["etf_allocator", "perp_momentum", "options_dealer", "basis_arb", "risk_manager"]
    perturbations = [str(item).strip() for item in (spec.get("perturbations") or []) if str(item).strip()]
    watch_variables = [str(item).strip() for item in (spec.get("watch_variables") or []) if str(item).strip()]
    success = [str(item).strip() for item in (spec.get("success_criteria") or []) if str(item).strip()]
    failure = [str(item).strip() for item in (spec.get("failure_criteria") or []) if str(item).strip()]
    return {
        "actor_set": actor_set,
        "perturbations": perturbations,
        "watch_variables": watch_variables,
        "success_criteria": success,
        "failure_criteria": failure,
        "horizon_label": str(spec.get("horizon_label") or "multi-step").strip() or "multi-step",
        "depth": str(spec.get("depth") or "standard").strip() or "standard",
        "context_key": str(spec.get("context_key") or request.get("context_key") or "").strip() or None,
    }


def build_market_world(
    *,
    request: Dict[str, Any],
    packet_view: Dict[str, Any],
    case_payload: Dict[str, Any] | None,
    context_spine: Dict[str, Any] | None,
) -> Dict[str, Any]:
    spec = normalize_scenario_spec(request)
    actor_lookup = {item["actor_key"]: item for item in DEFAULT_ACTORS}
    actors = [actor_lookup.get(key, {"actor_key": key, "label": key.replace("_", " "), "style": "custom", "description": "Custom actor"}) for key in spec["actor_set"]]
    market_state = packet_view.get("market_regime_pack", {}) or {}
    flow_state = packet_view.get("flow_microstructure_pack", {}) or {}
    options_state = packet_view.get("options_surface_pack", {}) or {}
    macro_state = packet_view.get("macro_pack", {}) or {}
    deployment_preview = packet_view.get("deployment_preview_pack", {}) or {}
    case_payload = case_payload or {}
    context_summary = (context_spine or {}).get("summary") or {}
    top_sleeves = _top_active_sleeves(packet_view)
    inventory_state = _inventory_state(packet_view)
    decision_lenses = _decision_lenses(packet_view, case_payload=case_payload)
    intervention_menu = _intervention_menu(packet_view)
    world_tensions = _world_tensions(packet_view)
    unknowns = _unknowns(packet_view, spec)
    return {
        "generated_at_utc": utc_timestamp(),
        "scenario_key": stable_key("scenario_world", request.get("title") or request.get("objective") or "scenario"),
        "request_kind": "scenario_lab",
        "request_title": request.get("title"),
        "request_objective": request.get("objective"),
        "context_key": spec.get("context_key") or request.get("context_key"),
        "thesis_anchor": {
            "hypothesis_key": request.get("hypothesis_key"),
            "case_key": case_payload.get("case_key"),
            "case_title": case_payload.get("title"),
            "case_summary": case_payload.get("summary"),
        },
        "actors": actors,
        "perturbations": spec["perturbations"],
        "watch_variables": spec["watch_variables"],
        "success_criteria": spec["success_criteria"],
        "failure_criteria": spec["failure_criteria"],
        "horizon_label": spec["horizon_label"],
        "depth": spec["depth"],
        "market_state": {
            "latest_trade": market_state.get("latest_trade"),
            "trade_windows": market_state.get("trade_windows"),
        },
        "flow_state": {
            "latest_orderbook": flow_state.get("latest_orderbook"),
            "microstructure_windows": flow_state.get("microstructure_windows"),
        },
        "options_state": {
            "underlying_price": options_state.get("underlying_price"),
            "expiries": (options_state.get("expiries") or [])[:3],
            "issues": options_state.get("issues", []),
        },
        "macro_state": macro_state,
        "deployment_state": {
            "deployment_mode": deployment_preview.get("deployment_mode"),
            "portfolio_blueprint": deployment_preview.get("portfolio_blueprint"),
            "execution_posture": deployment_preview.get("execution_posture"),
            "inventory_targets": deployment_preview.get("inventory_targets"),
        },
        "active_sleeves": top_sleeves,
        "inventory_state": inventory_state,
        "decision_lenses": decision_lenses,
        "intervention_menu": intervention_menu,
        "world_tensions": world_tensions,
        "unknowns": unknowns,
        "linked_hypotheses": case_payload.get("linked_hypotheses", []),
        "context_summary": context_summary,
    }


def prepare_scenario_workspace(
    *,
    analysis_root: Path,
    request: Dict[str, Any],
    packet_view: Dict[str, Any],
    forum_context: str,
    source_policy: Dict[str, Any],
    data_access: Dict[str, Any],
    case_payload: Dict[str, Any] | None,
    context_spine: Dict[str, Any] | None,
) -> Path:
    workspace_dir = ensure_dir(analysis_root / request["request_key"])
    scenario_world = build_market_world(
        request=request,
        packet_view=packet_view,
        case_payload=case_payload,
        context_spine=context_spine,
    )
    write_json(workspace_dir / "scenario_request.json", request)
    write_json(workspace_dir / "scenario_world.json", scenario_world)
    write_json(workspace_dir / "research_packet_view.json", packet_view)
    write_text(workspace_dir / "forum_context.md", forum_context)
    write_json(workspace_dir / "source_policy.json", source_policy)
    write_json(workspace_dir / "data_access.json", data_access)
    if case_payload is not None:
        write_json(workspace_dir / "case_dossier.json", case_payload)
    if context_spine is not None:
        write_json(workspace_dir / "context_spine.json", context_spine)
    write_text(
        workspace_dir / "README.md",
        "\n".join(
            [
                f"# Scenario Lab Workspace {request['request_key']}",
                "",
                "This workspace is the only writable surface for the scenario worker.",
                "",
                "Expected outputs:",
                "- scenario_report.json via Codex role output",
                "- scenario_report.md summary",
                "- optional supporting markdown/json/csv artifacts",
                "- events.jsonl and state.json written by the runtime after completion",
            ]
        ),
    )
    return workspace_dir


def scenario_events(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for idx, item in enumerate(report.get("scenario_path_tree", []), start=1):
        events.append(
            {
                "event_index": idx,
                "event_type": "scenario_step",
                "title": item.get("title") or f"path_{idx}",
                "summary": item.get("summary"),
                "actor": item.get("actor"),
                "signals": item.get("signals", []),
                "trigger_conditions": item.get("trigger_conditions", []),
            }
        )
    for idx, item in enumerate(report.get("scenario_triggers", []), start=1):
        events.append(
            {
                "event_index": len(events) + 1,
                "event_type": "scenario_trigger",
                "title": item.get("label") or f"trigger_{idx}",
                "summary": item.get("description"),
                "threshold": item.get("threshold"),
                "watch_variable": item.get("watch_variable"),
            }
        )
    return events


def render_scenario_report(
    report: Dict[str, Any],
    *,
    scenario_world: Dict[str, Any],
    events: Sequence[Dict[str, Any]],
) -> str:
    lines = [
        f"# Scenario Report {report.get('request_key') or scenario_world.get('scenario_key')}",
        "",
        f"- Title: {report.get('request_title')}",
        f"- Status: {report.get('status')}",
        f"- Summary: {report.get('summary')}",
        f"- Context key: {report.get('context_key') or scenario_world.get('context_key') or '-'}",
        "",
        "## World",
        f"- Actors: {', '.join(actor.get('label') or actor.get('actor_key') for actor in scenario_world.get('actors', []))}",
        f"- Horizon: {scenario_world.get('horizon_label')}",
        f"- Perturbations: {', '.join(scenario_world.get('perturbations', [])) or 'None'}",
        "",
        "## Decision Lenses",
    ]
    lenses = scenario_world.get("decision_lenses", [])
    if not lenses:
        lines.append("- None.")
    for item in lenses:
        lines.append(f"- {item.get('lens')}: {item.get('summary')}")
    lines.extend(["", "## Intervention Menu"])
    interventions = scenario_world.get("intervention_menu", [])
    if not interventions:
        lines.append("- None.")
    for item in interventions:
        lines.append(f"- {item.get('action')}: {item.get('summary')}")
    lines.extend(["", "## Tensions"])
    tensions = scenario_world.get("world_tensions", [])
    if not tensions:
        lines.append("- None.")
    for item in tensions:
        lines.append(f"- {item.get('label')}: {item.get('summary')}")
    lines.extend(["", "## Active Sleeves"])
    sleeves = scenario_world.get("active_sleeves", [])
    if not sleeves:
        lines.append("- None.")
    for item in sleeves:
        lines.append(
            f"- {item.get('operative_label') or item.get('sleeve_id')}: side {item.get('recommended_side')}, "
            f"weight {item.get('weight')}, hedge {item.get('hedge_overlay') or 'none'}"
        )
    lines.extend(["", "## Unknowns"])
    unknowns = scenario_world.get("unknowns", [])
    if not unknowns:
        lines.append("- None.")
    for item in unknowns:
        lines.append(f"- {item}")
    lines.extend(["", "## Path Tree"])
    paths = report.get("scenario_path_tree", [])
    if not paths:
        lines.append("- None.")
    for item in paths:
        lines.append(f"- {item.get('title')}: {item.get('summary')}")
        signals = ", ".join(item.get("signals", []))
        if signals:
            lines.append(f"  Signals: {signals}")
    lines.extend(["", "## Triggers"])
    triggers = report.get("scenario_triggers", [])
    if not triggers:
        lines.append("- None.")
    for item in triggers:
        lines.append(f"- {item.get('label')}: {item.get('description')}")
    lines.extend(["", "## Missing Observables"])
    missing = report.get("scenario_missing_observables", [])
    if not missing:
        lines.append("- None.")
    for item in missing:
        lines.append(f"- {item}")
    lines.extend(["", "## Event Log"])
    if not events:
        lines.append("- None.")
    for item in events:
        lines.append(f"- {item.get('event_type')}: {item.get('title')}")
        if item.get("summary"):
            lines.append(f"  {item.get('summary')}")
    lines.append("")
    return "\n".join(lines)


def write_events_jsonl(path: Path, events: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for item in events:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
