from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .util import utc_timestamp


def _safe_load_json(path_value: str | None) -> Dict[str, Any]:
    if not path_value:
        return {}
    path = Path(path_value)
    if not path.exists() or not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _run_quality(storage, run_id: str, cache: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    token = str(run_id or "")
    if token in cache:
        return cache[token]
    payload: Dict[str, Any] = {}
    run_row = storage.load_run(token) if token else None
    if run_row:
        mandate_key = str(run_row.get("mandate_key") or "").strip()
        payload.update(
            {
                "mandate_key": mandate_key or None,
                "run_status": run_row.get("status"),
                "trigger_classification": run_row.get("trigger_classification"),
            }
        )
        if mandate_key:
            mandate = storage.load_mandate(mandate_key)
            if mandate:
                payload.update(
                    {
                        "mandate_status": mandate.get("status"),
                        "mandate_program_kind": mandate.get("program_kind"),
                        "mandate_title": mandate.get("title"),
                    }
                )
        evaluation = _safe_load_json(str(Path(str(run_row.get("run_dir") or "")) / "mandate_evaluation.json"))
        if evaluation:
            payload.update(
                {
                    "objective_answered": bool(evaluation.get("objective_answered")),
                    "completion_state": evaluation.get("completion_state"),
                    "uncertainty_delta": evaluation.get("uncertainty_delta"),
                    "decision_relevance": evaluation.get("decision_relevance"),
                    "artifact_usefulness": evaluation.get("artifact_usefulness"),
                    "residual_uncertainty": evaluation.get("residual_uncertainty"),
                    "committee_role_count": int(evaluation.get("committee_role_count") or 0),
                    "follow_up_round_count": int(evaluation.get("follow_up_round_count") or 0),
                    "analysis_request_count": int(evaluation.get("analysis_request_count") or 0),
                    "scenario_request_count": int(evaluation.get("scenario_request_count") or 0),
                    "queued_research_job_count": int(evaluation.get("queued_research_job_count") or 0),
                    "running_research_job_count": int(evaluation.get("running_research_job_count") or 0),
                    "unique_evidence_density": float(evaluation.get("unique_evidence_density") or 0.0),
                    "duplicate_finding_penalty": float(evaluation.get("duplicate_finding_penalty") or 0.0),
                }
            )
    cache[token] = payload
    return payload


def _mean(values: Iterable[float]) -> float:
    seq = [float(value) for value in values]
    if not seq:
        return 0.0
    return sum(seq) / len(seq)


def _round_metrics(item: Dict[str, Any]) -> Dict[str, Any]:
    rounded: Dict[str, Any] = {}
    for key, value in item.items():
        if isinstance(value, float):
            rounded[key] = round(value, 3)
        else:
            rounded[key] = value
    return rounded


def _analysis_metrics(output: Dict[str, Any]) -> Dict[str, Any]:
    request_kind = str(output.get("request_kind") or "analysis")
    status = str(output.get("status") or "unknown")
    return {
        "request_kind": request_kind,
        "report_status": status,
        "finding_count": len(output.get("key_findings", []) or []),
        "artifact_count": len(output.get("created_artifacts", []) or []),
        "source_count": len(output.get("cited_sources", []) or []),
        "methodology_count": len(output.get("methodology", []) or []),
        "follow_up_question_count": len(output.get("follow_up_questions", []) or []),
        "path_count": len(output.get("scenario_path_tree", []) or []),
        "trigger_count": len(output.get("scenario_triggers", []) or []),
        "missing_observable_count": len(output.get("scenario_missing_observables", []) or []),
        "completed_count": 1 if status == "completed" else 0,
        "insufficient_count": 1 if status == "insufficient" else 0,
        "deferred_count": 1 if status == "deferred" else 0,
    }


def _memory_metrics(output: Dict[str, Any]) -> Dict[str, Any]:
    pattern_count = len(output.get("pattern_memories", []) or [])
    failure_count = len(output.get("failure_mode_memories", []) or [])
    source_note_count = len(output.get("source_reliability_notes", []) or [])
    process_lesson_count = len(output.get("process_lessons", []) or [])
    analog_count = len(output.get("analog_links", []) or [])
    note_count = len(output.get("memory_notes", []) or [])
    docket_count = len(output.get("docket_updates", []) or [])
    hypothesis_action_count = len(output.get("hypothesis_actions", []) or [])
    return {
        "pattern_count": pattern_count,
        "failure_mode_count": failure_count,
        "source_note_count": source_note_count,
        "process_lesson_count": process_lesson_count,
        "analog_count": analog_count,
        "memory_note_count": note_count,
        "docket_count": docket_count,
        "hypothesis_action_count": hypothesis_action_count,
        "structured_memory_count": pattern_count + failure_count + source_note_count + process_lesson_count,
        "total_memory_writes": pattern_count
        + failure_count
        + source_note_count
        + process_lesson_count
        + analog_count
        + note_count
        + docket_count
        + hypothesis_action_count,
    }


def _execution_metrics(role_name: str, output: Dict[str, Any]) -> Dict[str, Any]:
    if role_name == "analysis_worker":
        return _analysis_metrics(output)
    if role_name == "memory_curator":
        return _memory_metrics(output)
    return {}


def _execution_row(row: Dict[str, Any], *, storage, run_cache: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    output = _safe_load_json(str(row.get("output_path") or ""))
    metrics = _execution_metrics(str(row.get("role_name") or ""), output)
    request_kind = metrics.get("request_kind")
    run_quality = _run_quality(storage, str(row.get("run_id") or ""), run_cache)
    return _round_metrics(
        {
            "execution_key": row.get("execution_key"),
            "run_id": row.get("run_id"),
            "case_key": row.get("case_key"),
            "role_name": row.get("role_name"),
            "created_at_utc": row.get("created_at_utc"),
            "prompt_sha256": row.get("prompt_sha256"),
            "output_sha256": row.get("output_sha256"),
            "model": row.get("model"),
            "duration_sec": float(row.get("duration_sec") or 0.0),
            "prompt_chars": int(row.get("prompt_chars") or 0),
            "command_count": int(row.get("command_count") or 0),
            "web_search_count": int(row.get("web_search_count") or 0),
            "request_kind": request_kind,
            "output_present": bool(output),
            **run_quality,
            **metrics,
        }
    )


def _aggregate_prompt_group(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    first = rows[0]
    request_kinds = sorted({str(item.get("request_kind") or "") for item in rows if item.get("request_kind")})
    report_statuses = sorted({str(item.get("report_status") or "") for item in rows if item.get("report_status")})
    completion_states = sorted({str(item.get("completion_state") or "") for item in rows if item.get("completion_state")})
    uncertainty_deltas = sorted({str(item.get("uncertainty_delta") or "") for item in rows if item.get("uncertainty_delta")})
    mandate_statuses = sorted({str(item.get("mandate_status") or "") for item in rows if item.get("mandate_status")})
    mandate_program_kinds = sorted({str(item.get("mandate_program_kind") or "") for item in rows if item.get("mandate_program_kind")})
    numeric_keys = {
        key
        for item in rows
        for key, value in item.items()
        if isinstance(value, (int, float)) and key not in {"prompt_chars"}
    }
    aggregated: Dict[str, Any] = {
        "prompt_sha256": first.get("prompt_sha256"),
        "role_name": first.get("role_name"),
        "model": first.get("model"),
        "executions": len(rows),
        "latest_created_at_utc": max(str(item.get("created_at_utc") or "") for item in rows),
        "request_kinds": request_kinds,
        "report_statuses": report_statuses,
        "completion_states": completion_states,
        "uncertainty_deltas": uncertainty_deltas,
        "mandate_statuses": mandate_statuses,
        "mandate_program_kinds": mandate_program_kinds,
        "avg_prompt_chars": _mean(float(item.get("prompt_chars") or 0) for item in rows),
        "output_present_rate": _mean(1.0 if item.get("output_present") else 0.0 for item in rows),
    }
    for key in sorted(numeric_keys):
        aggregated[f"avg_{key}"] = _mean(float(item.get(key) or 0.0) for item in rows)
    return _round_metrics(aggregated)


def build_role_program_scorecard(
    storage,
    *,
    role_name: str,
    limit: int = 128,
    request_kind: str | None = None,
    case_key: str | None = None,
) -> Dict[str, Any]:
    rows = storage.load_role_executions(role_name, limit=limit, case_key=case_key)
    run_cache: Dict[str, Dict[str, Any]] = {}
    execution_rows = [_execution_row(row, storage=storage, run_cache=run_cache) for row in rows]
    if request_kind:
        execution_rows = [row for row in execution_rows if str(row.get("request_kind") or "") == request_kind]
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in execution_rows:
        grouped[str(row.get("prompt_sha256") or "unknown")].append(row)
    by_prompt = [
        _aggregate_prompt_group(group_rows)
        for _prompt_sha, group_rows in grouped.items()
        if group_rows
    ]
    by_prompt.sort(
        key=lambda item: (
            str(item.get("latest_created_at_utc") or ""),
            int(item.get("executions") or 0),
        ),
        reverse=True,
    )
    recent_executions = sorted(
        execution_rows,
        key=lambda item: str(item.get("created_at_utc") or ""),
        reverse=True,
    )
    return {
        "generated_at_utc": utc_timestamp(),
        "role_name": role_name,
        "case_key": case_key,
        "request_kind_filter": request_kind,
        "execution_count": len(recent_executions),
        "prompt_count": len(by_prompt),
        "by_prompt": by_prompt,
        "recent_executions": recent_executions,
    }


def scorecard_rows(scorecard: Dict[str, Any], *, view: str = "prompts") -> List[Dict[str, Any]]:
    if view == "executions":
        return list(scorecard.get("recent_executions", []) or [])
    return list(scorecard.get("by_prompt", []) or [])
