from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .candidate_engine import build_live_registry, derive_event_observations, score_candidate_families, simulate_policies
from .config import canonical_trigger_state
from .config import AlphaLabConfig
from .features import build_policy_input_set
from .store import AlphaLabStore
from .util import atomic_write_json, stable_key, utc_timestamp


def _unique_texts(values: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _normalize_request(
    request_payload: dict[str, Any],
    *,
    config: AlphaLabConfig,
    default_as_of_ms: int | None = None,
) -> dict[str, Any]:
    spec = dict(request_payload.get("experiment_spec") or {})
    indicator_types = _unique_texts(spec.get("indicator_types", []))
    timeframes = _unique_texts(spec.get("timeframes", []))
    approach_sides = _unique_texts(spec.get("approach_sides", []))
    stop_distances_pct = [float(item) for item in spec.get("stop_distances_pct", config.experiment["default_stop_grid"])]
    holding_hours = [int(item) for item in spec.get("holding_hours", config.experiment["default_holding_hours"])]
    return {
        "request_key": str(request_payload.get("request_key") or stable_key(request_payload.get("title"), request_payload.get("objective"), spec)),
        "title": str(request_payload.get("title") or "Alpha lab research"),
        "objective": str(request_payload.get("objective") or "Search for promotable event-conditioned strategy sleeves."),
        "source_job_key": request_payload.get("source_job_key"),
        "as_of_ms": int(spec.get("as_of_ms", default_as_of_ms or datetime.now(timezone.utc).timestamp() * 1000)),
        "indicator_types": indicator_types,
        "timeframes": timeframes,
        "approach_sides": approach_sides,
        "stop_distances_pct": stop_distances_pct,
        "holding_hours": holding_hours,
        "min_event_count": int(spec.get("min_event_count", max(6, int(config.policy["min_events_per_family"]) // 2))),
        "min_significance_score": float(spec.get("min_significance_score", config.policy["medium_significance_threshold"])),
        "max_candidates": int(spec.get("max_candidates", config.experiment["default_indicator_limit"])),
        "top_ablations": int(spec.get("top_ablations", 8)),
    }


def _research_charter(config: AlphaLabConfig) -> dict[str, Any]:
    charter = dict(config.research_charter)
    title = str(charter.get("title") or "Continuous Alpha Research").strip()
    objective = str(
        charter.get("objective")
        or "Continuously discover and validate event-conditioned strategy sleeves under deterministic replay."
    ).strip()
    event_universe = str(
        charter.get("event_universe")
        or "Configured event anchors define the event universe; conditional predicates define the strategy."
    ).strip()
    mutable_surface = [
        str(item).strip()
        for item in list(charter.get("mutable_surface") or [])
        if str(item).strip()
    ] or ["predicate_program", "stop_distance_pct", "holding_hours"]
    return {
        "title": title,
        "objective": objective,
        "event_universe": event_universe,
        "mutable_surface": mutable_surface,
        "truth_arbiter": str(charter.get("truth_arbiter") or "deterministic_replay").strip(),
        "simplicity_bias": str(charter.get("simplicity_bias") or "Prefer simpler sleeves when empirical quality is comparable.").strip(),
        "keep_rule": str(charter.get("keep_rule") or "Keep only empirically validated candidates.").strip(),
        "discard_rule": str(charter.get("discard_rule") or "Discard rejected or dominated branches, but retain them in memory.").strip(),
        "memory_rule": str(charter.get("memory_rule") or "Promotions, retirements, ablations, and rejected branches should compound memory.").strip(),
    }


def _program_boundary() -> dict[str, Any]:
    return {
        "planner": "typed_event_rule_program",
        "executor": "deterministic_replay_executor",
        "verifier": "promotion_and_drift_verifier",
    }


def _loop_discipline(
    *,
    candidates: list[dict[str, Any]],
    promotions: list[dict[str, Any]],
    retirements: list[dict[str, Any]],
    rejected_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    keep_candidates = [row for row in candidates if str(row.get("status") or "") == "ready"]
    monitor_candidates = [row for row in candidates if str(row.get("status") or "") == "monitor"]
    return {
        "considered_candidate_count": len(candidates),
        "keep_candidate_count": len(keep_candidates),
        "monitor_candidate_count": len(monitor_candidates),
        "promotion_count": len(promotions),
        "retirement_count": len(retirements),
        "discard_candidate_count": len(rejected_candidates),
        "kept_candidate_keys": [str(row.get("candidate_key") or "") for row in keep_candidates[:12] if str(row.get("candidate_key") or "").strip()],
        "discarded_candidate_keys": [str(row.get("candidate_key") or "") for row in rejected_candidates[:12] if str(row.get("candidate_key") or "").strip()],
    }


def _matches_filter(row: dict[str, Any], request: dict[str, Any]) -> bool:
    if request["indicator_types"] and str(row.get("indicator_type")) not in request["indicator_types"]:
        return False
    if request["timeframes"] and str(row.get("timeframe")) not in request["timeframes"]:
        return False
    if request["approach_sides"] and str(row.get("approach_side")) not in request["approach_sides"]:
        return False
    if request["stop_distances_pct"] and float(row.get("stop_distance_pct") or 0.0) not in request["stop_distances_pct"]:
        return False
    if request["holding_hours"] and int(row.get("holding_hours") or 0) not in request["holding_hours"]:
        return False
    return True


def _candidate_key(row: dict[str, Any]) -> str:
    return str(row.get("candidate_key") or row.get("family_key") or "")


def _candidate_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidate_key": _candidate_key(row),
        "family_stream_id": row.get("family_stream_id"),
        "indicator_type": row.get("indicator_type"),
        "timeframe": row.get("timeframe"),
        "approach_side": row.get("approach_side"),
        "stop_distance_pct": row.get("stop_distance_pct"),
        "holding_hours": row.get("holding_hours"),
        "status": row.get("status"),
        "event_count": row.get("event_count"),
        "expectancy_bps": row.get("expectancy_bps"),
        "recent_expectancy_bps": row.get("recent_expectancy_bps"),
        "win_rate": row.get("win_rate"),
        "tail_10_bps": row.get("tail_10_bps"),
        "significance_score": row.get("significance_score"),
        "drift_status": row.get("drift_status"),
        "predicate_summary": row.get("predicate_summary"),
        "predicate_clause_count": row.get("predicate_clause_count"),
        "predicate_fields": list(row.get("predicate_fields") or []),
        "support_ratio": row.get("support_ratio"),
        "edge_lift_bps": row.get("edge_lift_bps"),
        "recent_lift_bps": row.get("recent_lift_bps"),
        "search_depth": row.get("search_depth"),
        "search_pressure_score": row.get("search_pressure_score"),
        "search_node_key": row.get("search_node_key"),
        "historical_reward_mean": row.get("historical_reward_mean"),
        "historical_visit_count": row.get("historical_visit_count"),
        "best_historical_reward": row.get("best_historical_reward"),
        "judge_prior_score": row.get("judge_prior_score"),
        "judge_depth_score": row.get("judge_depth_score"),
        "judge_field_score": row.get("judge_field_score"),
        "judge_clause_score": row.get("judge_clause_score"),
        "exploration_bonus": row.get("exploration_bonus"),
        "controller_score": row.get("controller_score"),
    }


def _promotion_rows(
    candidates: list[dict[str, Any]],
    *,
    previous_candidates: dict[str, dict[str, Any]],
    request: dict[str, Any],
) -> list[dict[str, Any]]:
    promoted: list[dict[str, Any]] = []
    for row in candidates:
        if int(row.get("event_count") or 0) < int(request["min_event_count"]):
            continue
        if float(row.get("significance_score") or 0.0) < float(request["min_significance_score"]):
            continue
        if str(row.get("status")) != "ready":
            continue
        candidate_key = _candidate_key(row)
        previous = previous_candidates.get(candidate_key) or {}
        promoted.append(
            {
                **_candidate_summary(row),
                "promoted": True,
                "retired": False,
                "reason": (
                    "new_ready_candidate"
                    if not previous
                    else ("upgraded_from_monitor" if str(previous.get("status")) != "ready" else "reconfirmed_ready_candidate")
                ),
            }
        )
    promoted.sort(
        key=lambda item: (
            -float(item.get("significance_score") or 0.0),
            -float(item.get("recent_expectancy_bps") or 0.0),
            -int(item.get("event_count") or 0),
        )
    )
    return promoted[: max(1, int(request["max_candidates"]))]


def _retirement_rows(
    candidates: list[dict[str, Any]],
    *,
    previous_candidates: dict[str, dict[str, Any]],
    request: dict[str, Any],
) -> list[dict[str, Any]]:
    current_by_key = {_candidate_key(row): row for row in candidates}
    retirements: list[dict[str, Any]] = []
    for candidate_key, previous in previous_candidates.items():
        current = current_by_key.get(candidate_key)
        if current is None:
            retirements.append(
                {
                    **{k: previous.get(k) for k in ("candidate_key", "family_stream_id", "indicator_type", "timeframe", "approach_side", "stop_distance_pct", "holding_hours", "event_count", "expectancy_bps", "recent_expectancy_bps", "win_rate", "tail_10_bps", "significance_score", "drift_status", "predicate_summary", "predicate_clause_count", "support_ratio", "edge_lift_bps", "recent_lift_bps")},
                    "promoted": False,
                    "retired": True,
                    "reason": "candidate_missing_in_current_window",
                }
            )
            continue
        if (
            str(current.get("status")) == "ignore"
            or float(current.get("recent_expectancy_bps") or 0.0) <= 0.0
            or str(current.get("drift_status")) == "broken"
        ):
            retirements.append(
                {
                    **_candidate_summary(current),
                    "promoted": False,
                    "retired": True,
                    "reason": "degraded_or_broken",
                }
            )
    retirements.sort(
        key=lambda item: (
            float(item.get("recent_expectancy_bps") or 0.0),
            float(item.get("expectancy_bps") or 0.0),
        )
    )
    return retirements[: max(1, int(request["max_candidates"]))]


def _build_ablations(
    candidates: list[dict[str, Any]],
    *,
    request: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    dimensions = ("indicator_type", "timeframe", "approach_side", "stop_distance_pct", "holding_hours", "predicate_clause_count")
    for dimension in dimensions:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in candidates:
            grouped.setdefault(str(row.get(dimension)), []).append(row)
        for value, group in grouped.items():
            count = len(group)
            if count <= 0:
                continue
            avg_expectancy = sum(float(item.get("expectancy_bps") or 0.0) for item in group) / count
            avg_recent = sum(float(item.get("recent_expectancy_bps") or 0.0) for item in group) / count
            avg_significance = sum(float(item.get("significance_score") or 0.0) for item in group) / count
            ready_count = sum(1 for item in group if str(item.get("status")) == "ready")
            rows.append(
                {
                    "dimension": dimension,
                    "value": value,
                    "candidate_count": count,
                    "ready_candidate_count": ready_count,
                    "avg_expectancy_bps": avg_expectancy,
                    "avg_recent_expectancy_bps": avg_recent,
                    "avg_significance_score": avg_significance,
                    "summary": (
                        f"{dimension}={value} averages {avg_expectancy:.1f} bps expectancy "
                        f"({avg_recent:.1f} recent) across {count} candidates."
                    ),
                }
            )
    predicate_fields: dict[str, list[dict[str, Any]]] = {}
    for row in candidates:
        for clause in list((row.get("predicate") or {}).get("clauses") or []):
            predicate_fields.setdefault(str(clause.get("field") or ""), []).append(row)
    for field, group in predicate_fields.items():
        count = len(group)
        if count <= 0:
            continue
        avg_expectancy = sum(float(item.get("expectancy_bps") or 0.0) for item in group) / count
        avg_recent = sum(float(item.get("recent_expectancy_bps") or 0.0) for item in group) / count
        avg_significance = sum(float(item.get("significance_score") or 0.0) for item in group) / count
        ready_count = sum(1 for item in group if str(item.get("status")) == "ready")
        rows.append(
            {
                "dimension": "predicate_field",
                "value": field,
                "candidate_count": count,
                "ready_candidate_count": ready_count,
                "avg_expectancy_bps": avg_expectancy,
                "avg_recent_expectancy_bps": avg_recent,
                "avg_significance_score": avg_significance,
                "summary": (
                    f"predicate_field={field} averages {avg_expectancy:.1f} bps expectancy "
                    f"({avg_recent:.1f} recent) across {count} candidates."
                ),
            }
        )
    rows.sort(
        key=lambda item: (
            -float(item.get("avg_significance_score") or 0.0),
            -float(item.get("avg_recent_expectancy_bps") or 0.0),
            -int(item.get("ready_candidate_count") or 0),
        )
    )
    return rows[: max(1, int(request["top_ablations"]))]


def _scoreboard(
    *,
    request: dict[str, Any],
    family_summary: dict[str, Any],
    live_registry: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    research_charter: dict[str, Any],
    loop_discipline: dict[str, Any],
) -> dict[str, Any]:
    focus = [row for row in live_registry if canonical_trigger_state(row.get("trigger_state")) in {"setup", "trigger"}]
    return {
        "request_key": request["request_key"],
        "as_of_ms": request["as_of_ms"],
        "validation_state": family_summary.get("validation_state"),
        "evaluated_event_count": family_summary.get("evaluated_event_count", 0),
        "evaluation_count": family_summary.get("evaluation_count", 0),
        "family_count": family_summary.get("family_count", 0),
        "ready_family_count": family_summary.get("ready_family_count", 0),
        "candidate_count": len(candidates),
        "focus_count": len(focus),
        "research_charter": research_charter,
        "loop_discipline": loop_discipline,
        "top_candidates": [_candidate_summary(row) for row in candidates[:8]],
        "top_focus": [
            {
                "registry_key": row.get("registry_key"),
                "level_id": row.get("level_id"),
                "indicator_type": row.get("indicator_type"),
                "timeframe": row.get("timeframe"),
                "trigger_state": row.get("trigger_state"),
                "significance_band": row.get("significance_band"),
                "predicate_summary": row.get("predicate_summary"),
                "proximity_bps": row.get("proximity_bps"),
            }
            for row in focus[:6]
        ],
    }


def _summary_text(
    *,
    promotions: list[dict[str, Any]],
    retirements: list[dict[str, Any]],
    scoreboard: dict[str, Any],
) -> str:
    discipline = dict(scoreboard.get("loop_discipline") or {})
    if promotions:
        top = promotions[0]
        return (
            f"{len(promotions)} event-conditioned candidates earned promotion. "
            f"Strongest: {top['indicator_type']} {top['timeframe']} {top['approach_side']} "
            f"{top.get('predicate_summary') or 'unconditional'} "
            f"with {top['expectancy_bps']:.1f} bps expectancy across {top['event_count']} events. "
            f"Loop kept {discipline.get('keep_candidate_count', 0)} and discarded {discipline.get('discard_candidate_count', 0)} branches."
        )
    if retirements:
        top = retirements[0]
        return (
            f"No new event-conditioned candidates earned promotion. {len(retirements)} candidates degraded; "
            f"weakest tracked candidate is {top['indicator_type']} {top['timeframe']} {top['approach_side']} "
            f"{top.get('predicate_summary') or 'unconditional'} with recent expectancy "
            f"{float(top.get('recent_expectancy_bps') or 0.0):.1f} bps. "
            f"Loop discarded {discipline.get('discard_candidate_count', 0)} branches."
        )
    return (
        "No event-conditioned candidate cleared the current readiness bar. "
        f"{scoreboard.get('ready_family_count', 0)} candidates are ready overall, "
        f"with {scoreboard.get('focus_count', 0)} currently active live focuses. "
        f"Loop discarded {discipline.get('discard_candidate_count', 0)} branches."
    )


def build_research_result(
    *,
    config: AlphaLabConfig,
    store: AlphaLabStore,
    request_payload: dict[str, Any],
    family_summary: dict[str, Any],
    live_registry: list[dict[str, Any]],
    as_of_ms: int,
    as_of_utc: str,
    output_path: Path | None = None,
) -> dict[str, Any]:
    request = _normalize_request(request_payload, config=config, default_as_of_ms=as_of_ms)
    families = [row for row in family_summary.get("candidate_families", []) if _matches_filter(row, request)]
    families.sort(
        key=lambda row: (
            str(row.get("status")) != "ready",
            -float(row.get("significance_score") or 0.0),
            -float(row.get("recent_expectancy_bps") or 0.0),
            -int(row.get("event_count") or 0),
            int(row.get("predicate_clause_count") or 0),
        )
    )
    families = families[: max(1, int(request["max_candidates"]))]
    previous_payload = store.latest_research_run() or {}
    previous_candidates = {
        str(row.get("candidate_key")): dict(row)
        for row in list(previous_payload.get("candidates") or [])
    }
    promotions = _promotion_rows(families, previous_candidates=previous_candidates, request=request)
    retirements = _retirement_rows(families, previous_candidates=previous_candidates, request=request)
    ablations = _build_ablations(families, request=request)
    research_charter = _research_charter(config)
    rejected_candidates = [
        row
        for row in list(family_summary.get("rejected_candidates") or [])
        if _matches_filter(row, request)
    ][: max(4, min(16, int(request["max_candidates"])))]
    loop_discipline = _loop_discipline(
        candidates=families,
        promotions=promotions,
        retirements=retirements,
        rejected_candidates=rejected_candidates,
    )
    scoreboard = _scoreboard(
        request=request,
        family_summary=family_summary,
        live_registry=live_registry,
        candidates=families,
        research_charter=research_charter,
        loop_discipline=loop_discipline,
    )
    scoreboard["rejected_candidate_count"] = len(rejected_candidates)
    scoreboard["top_rejected_candidates"] = [
        {
            "candidate_key": row.get("candidate_key"),
            "indicator_type": row.get("indicator_type"),
            "timeframe": row.get("timeframe"),
            "approach_side": row.get("approach_side"),
            "predicate_summary": row.get("predicate_summary"),
            "reason": row.get("reason"),
            "edge_lift_bps": row.get("edge_lift_bps"),
            "recent_expectancy_bps": row.get("recent_expectancy_bps"),
            "search_depth": row.get("search_depth"),
        }
        for row in rejected_candidates[:8]
    ]
    scoreboard["search_diagnostics"] = dict(family_summary.get("search_diagnostics") or {})
    summary = _summary_text(promotions=promotions, retirements=retirements, scoreboard=scoreboard)
    research_key = stable_key("alpha_lab_research", request["request_key"], as_of_ms, len(families))
    result = {
        "generated_at_utc": utc_timestamp(),
        "research_key": research_key,
        "request": request,
        "summary": summary,
        "validation_state": family_summary.get("validation_state"),
        "policy_run_as_of_ms": as_of_ms,
        "policy_run_as_of_utc": as_of_utc,
        "research_charter": research_charter,
        "program_boundary": _program_boundary(),
        "loop_discipline": loop_discipline,
        "promotions": promotions,
        "retirement_updates": retirements,
        "ablations": ablations,
        "rejected_candidates": rejected_candidates,
        "scoreboard": scoreboard,
    }
    resolved_output_path = output_path
    if resolved_output_path is None:
        resolved_output_path = config.resolve_path(str(config.runtime["runtime_root"])) / "published" / "latest_research.json"
    atomic_write_json(resolved_output_path, result)
    store.record_research_run(
        research_key=research_key,
        request_key=request["request_key"],
        source_job_key=request.get("source_job_key"),
        summary=summary,
        request_payload=request,
        scoreboard=scoreboard,
        latest_json_path=str(resolved_output_path),
        candidates=[
            {
                **_candidate_summary(row),
                "predicate": dict(row.get("predicate") or {}),
                "promoted": any(item["candidate_key"] == _candidate_key(row) for item in promotions),
                "retired": any(item["candidate_key"] == _candidate_key(row) for item in retirements),
            }
            for row in families
        ],
    )
    result["artifact_path"] = str(resolved_output_path)
    return result


def run_lab_research(
    *,
    config: AlphaLabConfig,
    store: AlphaLabStore,
    request_payload: dict[str, Any],
    output_path: Path | None = None,
) -> dict[str, Any]:
    request = _normalize_request(request_payload, config=config)
    inputs = build_policy_input_set(config=config, as_of_ms=request["as_of_ms"])
    derive_event_observations(inputs)
    evaluations = simulate_policies(inputs, config)
    controller = store.load_search_controller(
        max_candidate_rows=int(config.search_controller["judge_max_candidate_rows"])
    )
    family_summary = score_candidate_families(evaluations, config, controller=controller)
    live_registry = build_live_registry(inputs=inputs, family_summary=family_summary, config=config)
    return build_research_result(
        config=config,
        store=store,
        request_payload=request_payload,
        family_summary=family_summary,
        live_registry=live_registry,
        as_of_ms=inputs.as_of_ms,
        as_of_utc=inputs.as_of_utc,
        output_path=output_path,
    )
