from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .util import canonical_json, excerpt, sha256_text, stable_key, utc_timestamp


CONTEXT_KIND_SET = {
    "case",
    "hypothesis",
    "context_family",
    "case_report",
    "analysis_report",
    "process_report",
    "research_job",
    "frontier_report",
    "frontier_publication",
    "process_publication",
    "proposal",
    "proposal_outcome",
    "forecast_contract",
    "indicator_request",
    "event",
    "pattern",
    "failure_mode",
    "analog",
    "source_note",
    "process_lesson",
    "scenario_run",
    "scenario_step",
    "scenario_trigger",
    "alpha_lab_run",
    "alpha_candidate",
    "alpha_sleeve",
    "alpha_research_run",
}


def context_node_key(kind: str, *parts: Any) -> str:
    return stable_key("context", kind, *(str(part) for part in parts if part not in (None, "")), max_slug_len=56)


def context_edge_key(src_node_key: str, dst_node_key: str, relation_type: str) -> str:
    return stable_key("context_edge", relation_type, src_node_key, dst_node_key, max_slug_len=56)


def flatten_context_text(value: Any) -> str:
    pieces: List[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"sha256", "path"}:
                continue
            pieces.append(str(key))
            text = flatten_context_text(item)
            if text:
                pieces.append(text)
    elif isinstance(value, (list, tuple)):
        for item in value:
            text = flatten_context_text(item)
            if text:
                pieces.append(text)
    elif value not in (None, ""):
        pieces.append(str(value))
    return " ".join(piece.strip() for piece in pieces if str(piece).strip())


def node_overview_text(overview: Dict[str, Any]) -> str:
    return flatten_context_text(overview)


def metadata_text(metadata: Dict[str, Any]) -> str:
    return flatten_context_text(metadata)


def _program_surface(program: Any) -> Dict[str, Any]:
    if not isinstance(program, dict):
        return {}
    signatures = dict(program.get("signatures") or {})
    return {
        "version": program.get("version"),
        "program_type": program.get("program_type"),
        "planner_type": ((program.get("planner_output") or {}).get("program_type")),
        "executor_type": ((program.get("executor_input") or {}).get("program_type")),
        "verifier_type": ((program.get("verifier_input") or {}).get("program_type")),
        "candidate_program_bundle_signature": program.get("candidate_program_bundle_signature"),
        "bundle_signature": signatures.get("bundle"),
        "planner_signature": signatures.get("planner_program"),
        "executor_signature": signatures.get("executor_program"),
        "verifier_signature": signatures.get("verifier_program"),
        "allowed_actions": list(program.get("allowed_actions") or [])[:8],
        "review_triggers": list(program.get("review_triggers") or [])[:8],
    }


def context_node_payload(
    *,
    node_key: str,
    kind: str,
    title: str,
    abstract_markdown: str,
    overview: Dict[str, Any],
    scope_kind: str,
    scope_key: str | None = None,
    parent_node_key: str | None = None,
    source_run_id: str | None = None,
    source_case_key: str | None = None,
    source_hypothesis_key: str | None = None,
    detail_artifact_path: Path | str | None = None,
    detail_artifact_sha256: str | None = None,
    status: str | None = None,
    importance: float | None = None,
    hotness: float | None = None,
    touch_count: int | None = None,
    last_touched_at_utc: str | None = None,
    created_at_utc: str | None = None,
    updated_at_utc: str | None = None,
    metadata: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if kind not in CONTEXT_KIND_SET:
        raise ValueError(f"unsupported context kind: {kind}")
    now = utc_timestamp()
    payload = {
        "node_key": node_key,
        "kind": kind,
        "scope_kind": scope_kind,
        "scope_key": scope_key,
        "parent_node_key": parent_node_key,
        "source_run_id": source_run_id,
        "source_case_key": source_case_key,
        "source_hypothesis_key": source_hypothesis_key,
        "title": title.strip(),
        "abstract_markdown": abstract_markdown.strip(),
        "overview": overview,
        "overview_text": node_overview_text(overview),
        "detail_artifact_path": str(detail_artifact_path) if detail_artifact_path is not None else None,
        "detail_artifact_sha256": detail_artifact_sha256,
        "status": status,
        "importance": float(importance or 0.0),
        "hotness": float(hotness or 0.0),
        "touch_count": int(touch_count or 0),
        "last_touched_at_utc": last_touched_at_utc,
        "created_at_utc": created_at_utc or now,
        "updated_at_utc": updated_at_utc or now,
        "metadata": metadata or {},
        "metadata_text": metadata_text(metadata or {}),
    }
    return payload


def context_edge_payload(
    *,
    src_node_key: str,
    dst_node_key: str,
    relation_type: str,
    weight: float | None = None,
    reason: str | None = None,
    source_run_id: str | None = None,
    created_at_utc: str | None = None,
) -> Dict[str, Any]:
    return {
        "edge_key": context_edge_key(src_node_key, dst_node_key, relation_type),
        "src_node_key": src_node_key,
        "dst_node_key": dst_node_key,
        "relation_type": relation_type,
        "weight": weight,
        "reason": reason,
        "source_run_id": source_run_id,
        "created_at_utc": created_at_utc or utc_timestamp(),
    }


def case_node(case_row: Dict[str, Any]) -> Dict[str, Any]:
    case_key = str(case_row["case_key"])
    title = str(case_row["title"])
    summary = str(case_row.get("summary") or "")
    return context_node_payload(
        node_key=context_node_key("case", case_key),
        kind="case",
        title=title,
        abstract_markdown=summary or title,
        overview={
            "case_key": case_key,
            "case_kind": case_row.get("case_kind"),
            "status": case_row.get("status"),
            "priority": case_row.get("priority"),
            "owner_role": case_row.get("owner_role"),
            "summary": summary,
            "scope": case_row.get("scope", {}),
            "source_event_types": case_row.get("source_event_types", []),
            "linked_hypotheses": case_row.get("linked_hypotheses", []),
        },
        scope_kind="case",
        scope_key=case_key,
        source_run_id=case_row.get("last_seen_run_id"),
        source_case_key=case_key,
        status=str(case_row.get("status") or ""),
        importance=float(case_row.get("priority") or 0.0),
        hotness=float(case_row.get("urgency") or 0.0),
        last_touched_at_utc=case_row.get("updated_at_utc"),
        created_at_utc=case_row.get("opened_at_utc"),
        updated_at_utc=case_row.get("updated_at_utc"),
        metadata={
            "case_thesis": case_row.get("case_thesis"),
            "last_decision": case_row.get("last_decision"),
            "next_wake_at_utc": case_row.get("next_wake_at_utc"),
            "closed_at_utc": case_row.get("closed_at_utc"),
        },
    )


def hypothesis_node(hypothesis_row: Dict[str, Any]) -> Dict[str, Any]:
    hypothesis_key = str(hypothesis_row["hypothesis_key"])
    thesis = str(hypothesis_row.get("thesis") or "")
    return context_node_payload(
        node_key=context_node_key("hypothesis", hypothesis_key),
        kind="hypothesis",
        title=str(hypothesis_row["title"]),
        abstract_markdown=excerpt(thesis, 280),
        overview={
            "hypothesis_key": hypothesis_key,
            "status": hypothesis_row.get("status"),
            "thesis": thesis,
            "venue_scope": hypothesis_row.get("venue_scope_json") or hypothesis_row.get("venue_scope", []),
            "expression_preferences": hypothesis_row.get("expression_preferences_json")
            or hypothesis_row.get("expression_preferences", []),
            "confidence": hypothesis_row.get("last_confidence"),
            "novelty": hypothesis_row.get("last_novelty"),
            "urgency": hypothesis_row.get("last_urgency"),
            "summary": hypothesis_row.get("last_summary"),
        },
        scope_kind="hypothesis",
        scope_key=hypothesis_key,
        source_run_id=hypothesis_row.get("last_seen_run_id"),
        source_hypothesis_key=hypothesis_key,
        status=str(hypothesis_row.get("status") or ""),
        importance=float(hypothesis_row.get("last_confidence") or 0.0),
        hotness=float(hypothesis_row.get("last_urgency") or 0.0),
        last_touched_at_utc=hypothesis_row.get("updated_at_utc"),
        updated_at_utc=hypothesis_row.get("updated_at_utc"),
        metadata={
            "support_votes": hypothesis_row.get("support_votes"),
            "oppose_votes": hypothesis_row.get("oppose_votes"),
            "watch_votes": hypothesis_row.get("watch_votes"),
            "next_review_at_utc": hypothesis_row.get("next_review_at_utc"),
            "supporting_evidence": hypothesis_row.get("supporting_evidence_json")
            or hypothesis_row.get("supporting_evidence", []),
            "counter_evidence": hypothesis_row.get("counter_evidence_json")
            or hypothesis_row.get("counter_evidence", []),
        },
    )


def case_report_node(report_row: Dict[str, Any]) -> Dict[str, Any]:
    case_key = str(report_row["case_key"])
    run_id = str(report_row["run_id"])
    return context_node_payload(
        node_key=context_node_key("case_report", case_key, run_id),
        kind="case_report",
        title=str(report_row["title"]),
        abstract_markdown=str(report_row.get("summary") or ""),
        overview={
            "case_key": case_key,
            "run_id": run_id,
            "case_kind": report_row.get("case_kind"),
            "status": report_row.get("status"),
            "summary": report_row.get("summary"),
        },
        scope_kind="case",
        scope_key=case_key,
        parent_node_key=context_node_key("case", case_key),
        source_run_id=run_id,
        source_case_key=case_key,
        detail_artifact_path=report_row.get("report_json_path"),
        status=str(report_row.get("status") or ""),
        importance=1.0,
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={"artifact_manifest": report_row.get("artifact_manifest", {})},
    )


def analysis_report_node(report_row: Dict[str, Any]) -> Dict[str, Any]:
    request_key = str(report_row["request_key"])
    request_kind = str(report_row.get("request_kind") or "analysis")
    context_key = str(report_row.get("context_key") or "")
    node_key_parts = ["analysis_report", request_kind, request_key]
    if context_key:
        node_key_parts.append(context_key)
    return context_node_payload(
        node_key=context_node_key(*node_key_parts),
        kind="analysis_report",
        title=str(report_row["request_title"]),
        abstract_markdown=str(report_row.get("summary") or ""),
        overview={
            "request_key": request_key,
            "request_kind": request_kind,
            "context_key": context_key or None,
            "hypothesis_key": report_row.get("hypothesis_key"),
            "status": report_row.get("status"),
            "summary": report_row.get("summary"),
            "methodology": report_row.get("methodology", []),
            "key_findings": report_row.get("key_findings", []),
            "follow_up_questions": report_row.get("follow_up_questions", []),
        },
        scope_kind="case" if report_row.get("case_key") else "run",
        scope_key=report_row.get("case_key") or report_row.get("run_id"),
        parent_node_key=context_node_key("case", report_row["case_key"]) if report_row.get("case_key") else None,
        source_run_id=report_row.get("run_id"),
        source_case_key=report_row.get("case_key"),
        source_hypothesis_key=report_row.get("hypothesis_key"),
        detail_artifact_path=report_row.get("report_json_path"),
        status=str(report_row.get("status") or ""),
        importance=float(1.0 if report_row.get("status") == "completed" else 0.4),
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={
            "cited_sources": report_row.get("cited_sources", []),
            "created_artifacts": report_row.get("created_artifacts", []),
            "scenario_world": report_row.get("scenario_world"),
            "scenario_path_tree": report_row.get("scenario_path_tree"),
            "scenario_triggers": report_row.get("scenario_triggers"),
            "scenario_missing_observables": report_row.get("scenario_missing_observables"),
        },
    )


def scenario_run_node(report_row: Dict[str, Any]) -> Dict[str, Any]:
    request_key = str(report_row["request_key"])
    context_key = str(report_row.get("context_key") or "")
    scope_kind = "case" if report_row.get("case_key") else ("hypothesis" if report_row.get("hypothesis_key") else "run")
    scope_key = report_row.get("case_key") or report_row.get("hypothesis_key") or report_row.get("run_id")
    return context_node_payload(
        node_key=context_node_key("scenario_run", request_key, context_key or scope_key or "global"),
        kind="scenario_run",
        title=str(report_row["request_title"]),
        abstract_markdown=str(report_row.get("summary") or ""),
        overview={
            "request_key": request_key,
            "context_key": context_key or None,
            "hypothesis_key": report_row.get("hypothesis_key"),
            "status": report_row.get("status"),
            "summary": report_row.get("summary"),
            "path_count": len(report_row.get("scenario_path_tree", []) or []),
            "trigger_count": len(report_row.get("scenario_triggers", []) or []),
            "missing_observables": report_row.get("scenario_missing_observables", []),
        },
        scope_kind=scope_kind,
        scope_key=scope_key,
        parent_node_key=context_node_key("analysis_report", "scenario_lab", request_key, context_key) if context_key else context_node_key("analysis_report", "scenario_lab", request_key),
        source_run_id=report_row.get("run_id"),
        source_case_key=report_row.get("case_key"),
        source_hypothesis_key=report_row.get("hypothesis_key"),
        detail_artifact_path=report_row.get("report_json_path"),
        status=str(report_row.get("status") or ""),
        importance=1.2 if report_row.get("status") == "completed" else 0.5,
        hotness=float(len(report_row.get("scenario_path_tree", []) or [])) + float(len(report_row.get("scenario_triggers", []) or [])) * 0.5,
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={
            "scenario_world": report_row.get("scenario_world", {}),
            "methodology": report_row.get("methodology", []),
            "key_findings": report_row.get("key_findings", []),
        },
    )


def scenario_step_node(report_row: Dict[str, Any], step_row: Dict[str, Any], step_index: int) -> Dict[str, Any]:
    request_key = str(report_row["request_key"])
    title = str(step_row.get("title") or f"scenario_step_{step_index}")
    scope_kind = "case" if report_row.get("case_key") else ("hypothesis" if report_row.get("hypothesis_key") else "run")
    scope_key = report_row.get("case_key") or report_row.get("hypothesis_key") or report_row.get("run_id")
    return context_node_payload(
        node_key=context_node_key("scenario_step", request_key, step_index, title),
        kind="scenario_step",
        title=title,
        abstract_markdown=str(step_row.get("summary") or title),
        overview={
            "step_index": step_index,
            "actor": step_row.get("actor"),
            "signals": step_row.get("signals", []),
            "trigger_conditions": step_row.get("trigger_conditions", []),
            "probability": step_row.get("probability"),
        },
        scope_kind=scope_kind,
        scope_key=scope_key,
        parent_node_key=context_node_key("scenario_run", request_key, str(report_row.get("context_key") or scope_key or "global")),
        source_run_id=report_row.get("run_id"),
        source_case_key=report_row.get("case_key"),
        source_hypothesis_key=report_row.get("hypothesis_key"),
        status=str(report_row.get("status") or ""),
        importance=float(step_row.get("probability") or 0.0),
        hotness=float(len(step_row.get("signals", []) or [])),
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={
            "description": step_row.get("description"),
            "watch_variables": step_row.get("watch_variables", []),
        },
    )


def scenario_trigger_node(report_row: Dict[str, Any], trigger_row: Dict[str, Any], trigger_index: int) -> Dict[str, Any]:
    request_key = str(report_row["request_key"])
    title = str(trigger_row.get("label") or f"scenario_trigger_{trigger_index}")
    scope_kind = "case" if report_row.get("case_key") else ("hypothesis" if report_row.get("hypothesis_key") else "run")
    scope_key = report_row.get("case_key") or report_row.get("hypothesis_key") or report_row.get("run_id")
    return context_node_payload(
        node_key=context_node_key("scenario_trigger", request_key, trigger_index, title),
        kind="scenario_trigger",
        title=title,
        abstract_markdown=str(trigger_row.get("description") or title),
        overview={
            "trigger_index": trigger_index,
            "watch_variable": trigger_row.get("watch_variable"),
            "threshold": trigger_row.get("threshold"),
            "signal_type": trigger_row.get("signal_type"),
        },
        scope_kind=scope_kind,
        scope_key=scope_key,
        parent_node_key=context_node_key("scenario_run", request_key, str(report_row.get("context_key") or scope_key or "global")),
        source_run_id=report_row.get("run_id"),
        source_case_key=report_row.get("case_key"),
        source_hypothesis_key=report_row.get("hypothesis_key"),
        status=str(report_row.get("status") or ""),
        importance=0.8,
        hotness=0.6,
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={
            "description": trigger_row.get("description"),
            "why_it_matters": trigger_row.get("why_it_matters"),
        },
    )


def process_report_node(report_row: Dict[str, Any]) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key("process_report", report_row["run_id"]),
        kind="process_report",
        title=f"Process report {report_row['run_id']}",
        abstract_markdown=str(report_row.get("summary") or ""),
        overview={
            "run_id": report_row["run_id"],
            "summary": report_row.get("summary"),
            "publication_candidates": report_row.get("publication_candidates"),
            "metrics": report_row.get("metrics", {}),
        },
        scope_kind="run",
        scope_key=report_row["run_id"],
        source_run_id=report_row["run_id"],
        detail_artifact_path=report_row.get("report_json_path"),
        status="completed",
        importance=0.9,
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={"findings": report_row.get("findings", [])},
    )


def publication_candidate_node(publication_row: Dict[str, Any], *, kind: str, parent_node_key: str | None = None) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key(kind, publication_row["publication_key"]),
        kind=kind,
        title=str(publication_row["title"]),
        abstract_markdown=str(publication_row.get("summary") or publication_row.get("body_markdown") or ""),
        overview={
            "publication_key": publication_row["publication_key"],
            "publication_lane": publication_row.get("publication_lane"),
            "publication_target": publication_row.get("publication_target"),
            "summary": publication_row.get("summary"),
            "tags": publication_row.get("tags", []),
        },
        scope_kind="run",
        scope_key=publication_row.get("run_id"),
        parent_node_key=parent_node_key,
        source_run_id=publication_row.get("source_run_id") or publication_row.get("run_id"),
        detail_artifact_path=publication_row.get("report_json_path"),
        status=str(publication_row.get("status") or "candidate"),
        importance=0.7,
        updated_at_utc=publication_row.get("created_at_utc"),
        created_at_utc=publication_row.get("created_at_utc"),
        metadata={
            "source_kind": publication_row.get("source_kind"),
            "source_role": publication_row.get("source_role"),
            "recommended_action": publication_row.get("recommended_action"),
            "evidence": publication_row.get("evidence", []),
            "body_markdown": publication_row.get("body_markdown"),
        },
    )


def research_job_node(job_row: Dict[str, Any]) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key("research_job", job_row["job_key"]),
        kind="research_job",
        title=str(job_row["title"]),
        abstract_markdown=str(job_row.get("summary") or job_row.get("objective") or ""),
        overview={
            "job_key": job_row["job_key"],
            "job_kind": job_row.get("job_kind"),
            "role_name": job_row.get("role_name"),
            "status": job_row.get("status"),
            "objective": job_row.get("objective"),
            "summary": job_row.get("summary"),
            "requested_by_roles": job_row.get("requested_by_roles", []),
        },
        scope_kind="case" if job_row.get("source_case_key") else "run",
        scope_key=job_row.get("source_case_key") or job_row.get("source_run_id"),
        parent_node_key=context_node_key("case", job_row["source_case_key"]) if job_row.get("source_case_key") else None,
        source_run_id=job_row.get("source_run_id"),
        source_case_key=job_row.get("source_case_key"),
        source_hypothesis_key=job_row.get("source_hypothesis_key"),
        detail_artifact_path=job_row.get("report_json_path"),
        status=str(job_row.get("status") or ""),
        importance=float(job_row.get("priority") or 0.0),
        hotness=float(job_row.get("priority") or 0.0),
        last_touched_at_utc=job_row.get("updated_at_utc"),
        created_at_utc=job_row.get("created_at_utc"),
        updated_at_utc=job_row.get("updated_at_utc"),
        metadata={
            "request": job_row.get("request", {}),
            "report_md_path": job_row.get("report_md_path"),
            "result_payload": job_row.get("result_payload", {}),
        },
    )


def frontier_report_node(report_row: Dict[str, Any]) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key("frontier_report", report_row["frontier_run_id"]),
        kind="frontier_report",
        title=f"Frontier {report_row['frontier_run_id']}",
        abstract_markdown=str(report_row.get("summary") or ""),
        overview={
            "frontier_run_id": report_row["frontier_run_id"],
            "source_run_id": report_row.get("source_run_id"),
            "trigger_classification": report_row.get("trigger_classification"),
            "status": report_row.get("status"),
            "summary": report_row.get("summary"),
            "open_questions": report_row.get("open_questions", []),
        },
        scope_kind="frontier",
        scope_key=report_row["frontier_run_id"],
        source_run_id=report_row.get("source_run_id"),
        detail_artifact_path=report_row.get("report_json_path"),
        status=str(report_row.get("status") or ""),
        importance=1.0,
        updated_at_utc=report_row.get("created_at_utc"),
        created_at_utc=report_row.get("created_at_utc"),
        metadata={
            "proposal_candidates": report_row.get("proposal_candidates", []),
            "candidate_hypotheses": report_row.get("candidate_hypotheses", []),
            "publication_candidates": report_row.get("publication_candidates", []),
            "indicator_requests": report_row.get("indicator_requests", []),
            "analysis_requests": report_row.get("analysis_requests", []),
            "operator_pings": report_row.get("operator_pings", []),
        },
    )


def proposal_node(proposal_row: Dict[str, Any]) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key("proposal", proposal_row["proposal_key"]),
        kind="proposal",
        title=f"{proposal_row['action']} {proposal_row['venue']}",
        abstract_markdown=str(proposal_row.get("summary") or proposal_row.get("thesis") or ""),
        overview={
            "proposal_key": proposal_row["proposal_key"],
            "run_id": proposal_row.get("run_id"),
            "case_key": proposal_row.get("case_key"),
            "hypothesis_key": proposal_row.get("hypothesis_key"),
            "action": proposal_row.get("action"),
            "venue": proposal_row.get("venue"),
            "expression": proposal_row.get("expression"),
            "confidence": proposal_row.get("confidence"),
            "novelty_score": proposal_row.get("novelty_score"),
            "summary": proposal_row.get("summary"),
        },
        scope_kind="case" if proposal_row.get("case_key") else "run",
        scope_key=proposal_row.get("case_key") or proposal_row.get("run_id"),
        parent_node_key=context_node_key("case", proposal_row["case_key"]) if proposal_row.get("case_key") else None,
        source_run_id=proposal_row.get("run_id"),
        source_case_key=proposal_row.get("case_key"),
        source_hypothesis_key=proposal_row.get("hypothesis_key"),
        status=str(proposal_row.get("latest_outcome_status") or "proposed"),
        importance=float(proposal_row.get("confidence") or 0.0),
        hotness=float(proposal_row.get("novelty_score") or 0.0),
        last_touched_at_utc=proposal_row.get("updated_at_utc"),
        created_at_utc=proposal_row.get("created_at_utc"),
        updated_at_utc=proposal_row.get("updated_at_utc"),
        metadata={
            "thesis": proposal_row.get("thesis"),
            "why_now": proposal_row.get("why_now"),
            "numeric_evidence_state": proposal_row.get("numeric_evidence_state"),
            "numeric_evidence_summary": proposal_row.get("numeric_evidence_summary"),
            "missing_context_warnings": proposal_row.get("missing_context_warnings", []),
        },
    )


def proposal_outcome_node(outcome_row: Dict[str, Any], proposal_row: Dict[str, Any] | None = None) -> Dict[str, Any]:
    proposal_key = str(outcome_row["proposal_key"])
    horizon_hours = int(outcome_row["horizon_hours"])
    title = f"Proposal outcome {proposal_key} @ {horizon_hours}h"
    summary = (
        f"status={outcome_row.get('status')} signed_return_bps={outcome_row.get('signed_return_bps')}"
    )
    return context_node_payload(
        node_key=context_node_key("proposal_outcome", proposal_key, horizon_hours),
        kind="proposal_outcome",
        title=title,
        abstract_markdown=summary,
        overview={
            "proposal_key": proposal_key,
            "horizon_hours": horizon_hours,
            "status": outcome_row.get("status"),
            "signed_return_bps": outcome_row.get("signed_return_bps"),
            "hit": outcome_row.get("hit"),
            "outcome_label": outcome_row.get("outcome_label"),
        },
        scope_kind="proposal",
        scope_key=proposal_key,
        parent_node_key=context_node_key("proposal", proposal_key),
        source_run_id=(proposal_row or {}).get("run_id"),
        source_case_key=(proposal_row or {}).get("case_key"),
        source_hypothesis_key=(proposal_row or {}).get("hypothesis_key"),
        status=str(outcome_row.get("status") or ""),
        importance=abs(float(outcome_row.get("signed_return_bps") or 0.0)) / 100.0,
        updated_at_utc=outcome_row.get("updated_at_utc"),
        created_at_utc=outcome_row.get("created_at_utc"),
        metadata={
            "target_timestamp_ms": outcome_row.get("target_timestamp_ms"),
            "settled_timestamp_ms": outcome_row.get("settled_timestamp_ms"),
            "realized_price": outcome_row.get("realized_price"),
            "max_favorable_bps": outcome_row.get("max_favorable_bps"),
            "max_adverse_bps": outcome_row.get("max_adverse_bps"),
            "notes": outcome_row.get("notes"),
        },
    )


def forecast_contract_node(contract_row: Dict[str, Any]) -> Dict[str, Any]:
    return context_node_payload(
        node_key=context_node_key("forecast_contract", contract_row["contract_key"]),
        kind="forecast_contract",
        title=str(contract_row["contract_kind"]),
        abstract_markdown=str(contract_row.get("question") or ""),
        overview={
            "contract_key": contract_row["contract_key"],
            "question": contract_row.get("question"),
            "prediction": contract_row.get("prediction"),
            "status": contract_row.get("status"),
            "owner_role": contract_row.get("owner_role"),
            "settlement_deadline_utc": contract_row.get("settlement_deadline_utc"),
            "settled_at_utc": contract_row.get("settled_at_utc"),
        },
        scope_kind="case" if contract_row.get("case_key") else "run",
        scope_key=contract_row.get("case_key") or contract_row.get("run_id"),
        parent_node_key=context_node_key("case", contract_row["case_key"]) if contract_row.get("case_key") else None,
        source_run_id=contract_row.get("run_id"),
        source_case_key=contract_row.get("case_key"),
        source_hypothesis_key=contract_row.get("hypothesis_key"),
        status=str(contract_row.get("status") or ""),
        importance=float(contract_row.get("confidence") or 0.0),
        updated_at_utc=contract_row.get("updated_at_utc"),
        created_at_utc=contract_row.get("created_at_utc"),
        metadata={
            "settlement_basis": contract_row.get("settlement_basis"),
            "linked_criteria": contract_row.get("linked_criteria", []),
            "settlement_rules": contract_row.get("settlement_rules", []),
            "settlement_outcome": contract_row.get("settlement_outcome"),
            "settlement_notes": contract_row.get("settlement_notes"),
            "settlement_payload": contract_row.get("settlement_payload", {}),
        },
    )


def indicator_request_node(request_row: Dict[str, Any]) -> Dict[str, Any]:
    request_key = str(request_row["request_key"])
    return context_node_payload(
        node_key=context_node_key("indicator_request", request_key),
        kind="indicator_request",
        title=str(request_row["title"]),
        abstract_markdown=str(request_row.get("objective") or ""),
        overview={
            "request_key": request_key,
            "status": request_row.get("status"),
            "requester_role": request_row.get("requester_role"),
            "hypothesis_key": request_row.get("hypothesis_key"),
            "owner_role": request_row.get("owner_role"),
            "ownership_mode": request_row.get("ownership_mode"),
            "priority": request_row.get("priority"),
        },
        scope_kind="run",
        scope_key=request_row.get("source_run_id"),
        source_run_id=request_row.get("source_run_id"),
        source_hypothesis_key=request_row.get("hypothesis_key"),
        status=str(request_row.get("status") or ""),
        importance=float(request_row.get("priority") or 0.0),
        updated_at_utc=request_row.get("updated_at_utc"),
        created_at_utc=request_row.get("approved_at_utc") or request_row.get("updated_at_utc"),
        metadata={
            "label_namespace": request_row.get("label_namespace"),
            "target_repo": request_row.get("target_repo"),
            "scope_markdown": request_row.get("scope_markdown"),
            "data_sources": request_row.get("data_sources", []),
            "validation_contract": request_row.get("validation_contract", []),
            "request_contract": request_row.get("request_contract", {}),
        },
    )


def event_node(event_row: Dict[str, Any]) -> Dict[str, Any]:
    event_id = str(event_row["id"])
    payload = event_row.get("payload")
    if payload is None:
        raw = event_row.get("payload_json")
        payload = json.loads(raw) if raw else {}
    case_key = event_row.get("case_key")
    return context_node_payload(
        node_key=context_node_key("event", event_id),
        kind="event",
        title=str(event_row.get("title") or event_row.get("event_type") or f"event:{event_id}"),
        abstract_markdown=str(event_row.get("body_markdown") or ""),
        overview={
            "event_id": int(event_row["id"]),
            "event_type": event_row.get("event_type"),
            "severity": event_row.get("severity"),
            "title": event_row.get("title"),
            "body_markdown": event_row.get("body_markdown"),
        },
        scope_kind="case" if case_key else "run",
        scope_key=case_key or event_row.get("run_id"),
        parent_node_key=context_node_key("case", case_key) if case_key else None,
        source_run_id=event_row.get("run_id"),
        source_case_key=case_key,
        status=str(event_row.get("severity") or ""),
        updated_at_utc=event_row.get("created_at_utc"),
        created_at_utc=event_row.get("created_at_utc"),
        metadata={"payload": payload},
    )


def memory_note_node(note_row: Dict[str, Any]) -> Dict[str, Any]:
    note_id = str(note_row["id"])
    scope = str(note_row.get("scope") or "global")
    hypothesis_key = note_row.get("hypothesis_key")
    scope_kind = "hypothesis" if scope == "hypothesis" and hypothesis_key else "memory"
    scope_key = hypothesis_key if scope_kind == "hypothesis" else scope
    return context_node_payload(
        node_key=context_node_key("pattern", "memory_note", note_id),
        kind="pattern",
        title=str(note_row["title"]),
        abstract_markdown=str(note_row.get("body_markdown") or ""),
        overview={
            "note_id": int(note_row["id"]),
            "scope": scope,
            "body_markdown": note_row.get("body_markdown"),
        },
        scope_kind=scope_kind,
        scope_key=scope_key,
        parent_node_key=context_node_key("hypothesis", hypothesis_key) if hypothesis_key else None,
        source_run_id=note_row.get("source_run_id"),
        source_hypothesis_key=hypothesis_key,
        status="active" if note_row.get("active") else "inactive",
        updated_at_utc=note_row.get("created_at_utc"),
        created_at_utc=note_row.get("created_at_utc"),
    )


def docket_item_node(item_row: Dict[str, Any]) -> Dict[str, Any]:
    item_id = str(item_row["id"])
    hypothesis_key = item_row.get("hypothesis_key")
    return context_node_payload(
        node_key=context_node_key("process_lesson", "docket", item_id),
        kind="process_lesson",
        title=str(item_row["title"]),
        abstract_markdown=str(item_row.get("body_markdown") or ""),
        overview={
            "docket_id": int(item_row["id"]),
            "priority": item_row.get("priority"),
            "status": item_row.get("status"),
            "due_at_utc": item_row.get("due_at_utc"),
        },
        scope_kind="hypothesis" if hypothesis_key else "memory",
        scope_key=hypothesis_key or "docket",
        parent_node_key=context_node_key("hypothesis", hypothesis_key) if hypothesis_key else None,
        source_run_id=item_row.get("source_run_id"),
        source_hypothesis_key=hypothesis_key,
        status=str(item_row.get("status") or ""),
        importance=float(item_row.get("priority") or 0.0),
        updated_at_utc=item_row.get("updated_at_utc"),
        created_at_utc=item_row.get("updated_at_utc"),
    )


def structured_memory_node(
    *,
    kind: str,
    title: str,
    body_markdown: str,
    source_run_id: str,
    scope_kind: str,
    scope_key: str | None = None,
    source_case_key: str | None = None,
    source_hypothesis_key: str | None = None,
    metadata: Dict[str, Any] | None = None,
    importance: float | None = None,
) -> Dict[str, Any]:
    scope_text = scope_key or scope_kind
    body_hash = sha256_text(canonical_json({"title": title, "body_markdown": body_markdown, "metadata": metadata or {}}))
    return context_node_payload(
        node_key=context_node_key(kind, scope_text, title, body_hash[:12]),
        kind=kind,
        title=title,
        abstract_markdown=body_markdown,
        overview={
            "title": title,
            "body_markdown": body_markdown,
        },
        scope_kind=scope_kind,
        scope_key=scope_key,
        parent_node_key=context_node_key("case", source_case_key) if source_case_key else (
            context_node_key("hypothesis", source_hypothesis_key) if source_hypothesis_key else None
        ),
        source_run_id=source_run_id,
        source_case_key=source_case_key,
        source_hypothesis_key=source_hypothesis_key,
        importance=importance,
        created_at_utc=utc_timestamp(),
        updated_at_utc=utc_timestamp(),
        metadata=metadata or {},
    )


def analog_edge(
    *,
    source_node_key: str,
    target_node_key: str,
    source_run_id: str,
    reason: str,
    weight: float | None = None,
) -> Dict[str, Any]:
    return context_edge_payload(
        src_node_key=source_node_key,
        dst_node_key=target_node_key,
        relation_type="same_regime_as",
        reason=reason,
        weight=weight,
        source_run_id=source_run_id,
    )


def alpha_lab_run_node(alpha_pack: Dict[str, Any]) -> Dict[str, Any]:
    run_key = str(alpha_pack.get("lab_run_key") or "latest")
    summary = dict(alpha_pack.get("summary") or {})
    return context_node_payload(
        node_key=context_node_key("alpha_lab_run", run_key),
        kind="alpha_lab_run",
        title=f"Alpha Lab Run | {run_key}",
        abstract_markdown=(
            f"Validation {alpha_pack.get('validation_state') or 'n/a'}, "
            f"{summary.get('candidate_count') or 0} candidates, "
            f"{summary.get('promoted_sleeve_count') or 0} promoted sleeves."
        ),
        overview={
            "lab_run_key": run_key,
            "validation_state": alpha_pack.get("validation_state"),
            "actionability": alpha_pack.get("actionability"),
            "as_of_utc": alpha_pack.get("as_of_utc"),
            "summary": summary,
        },
        scope_kind="alpha_lab",
        scope_key=run_key,
        source_run_id=run_key,
        status=str(alpha_pack.get("validation_state") or ""),
        importance=float((summary.get("promoted_sleeve_count") or 0) + (summary.get("challenger_sleeve_count") or 0)),
        hotness=float(summary.get("focus_count") or 0),
        updated_at_utc=utc_timestamp(),
        created_at_utc=utc_timestamp(),
        metadata={
            "evaluation_contract": alpha_pack.get("evaluation_contract"),
            "manifest": alpha_pack.get("manifest"),
            "current_context": alpha_pack.get("current_context"),
            "data_quality_snapshot": alpha_pack.get("data_quality_snapshot"),
        },
    )


def alpha_candidate_node(candidate_row: Dict[str, Any], *, parent_node_key: str | None = None) -> Dict[str, Any]:
    candidate_id = str(candidate_row.get("candidate_id") or candidate_row.get("candidate_key") or "")
    instrument_expression = dict(candidate_row.get("instrument_expression") or {})
    program_contract = _program_surface(candidate_row.get("program_contract"))
    return context_node_payload(
        node_key=context_node_key("alpha_candidate", candidate_id),
        kind="alpha_candidate",
        title=f"Alpha Candidate | {candidate_row.get('operative_label') or candidate_row.get('indicator_type') or candidate_id}",
        abstract_markdown=(
            f"{candidate_row.get('predicate_summary') or 'unconditional'} | "
            f"{float(candidate_row.get('expectancy_bps') or 0.0):.1f} bps expectancy over "
            f"{int(candidate_row.get('event_count') or 0)} events."
        ),
        overview={
            "candidate_id": candidate_id,
            "family_stream_id": candidate_row.get("family_stream_id"),
            "indicator_type": candidate_row.get("indicator_type"),
            "timeframe": candidate_row.get("timeframe"),
            "approach_side": candidate_row.get("approach_side"),
            "stop_distance_pct": candidate_row.get("stop_distance_pct"),
            "holding_hours": candidate_row.get("holding_hours"),
            "predicate_summary": candidate_row.get("predicate_summary"),
            "predicate": candidate_row.get("predicate"),
            "predicate_fields": candidate_row.get("predicate_fields", []),
            "instrument_expression": instrument_expression,
            "program_contract": program_contract,
            "status": candidate_row.get("status"),
            "expectancy_bps": candidate_row.get("expectancy_bps"),
            "recent_expectancy_bps": candidate_row.get("recent_expectancy_bps"),
            "edge_lift_bps": candidate_row.get("edge_lift_bps"),
            "support_ratio": candidate_row.get("support_ratio"),
            "judge_prior_score": candidate_row.get("judge_prior_score"),
            "historical_reward_mean": candidate_row.get("historical_reward_mean"),
            "historical_visit_count": candidate_row.get("historical_visit_count"),
            "controller_score": candidate_row.get("controller_score"),
        },
        scope_kind="alpha_lab",
        scope_key=str(candidate_row.get("family_stream_id") or candidate_id),
        parent_node_key=parent_node_key,
        source_run_id=str(candidate_row.get("source_run_id") or ""),
        status=str(candidate_row.get("status") or ""),
        importance=float(candidate_row.get("significance_score") or 0.0),
        hotness=float(candidate_row.get("support_ratio") or 0.0),
        updated_at_utc=utc_timestamp(),
        created_at_utc=utc_timestamp(),
        metadata={
            "drift_status": candidate_row.get("drift_status"),
            "tail_10_bps": candidate_row.get("tail_10_bps"),
            "win_rate": candidate_row.get("win_rate"),
            "recent_win_rate": candidate_row.get("recent_win_rate"),
            "search_depth": candidate_row.get("search_depth"),
            "search_iteration": candidate_row.get("search_iteration"),
            "search_parent_candidate_key": candidate_row.get("search_parent_candidate_key"),
            "search_node_key": candidate_row.get("search_node_key"),
            "judge_depth_score": candidate_row.get("judge_depth_score"),
            "judge_field_score": candidate_row.get("judge_field_score"),
            "judge_clause_score": candidate_row.get("judge_clause_score"),
            "exploration_bonus": candidate_row.get("exploration_bonus"),
            "hedge_overlay": instrument_expression.get("hedge_overlay"),
            "delta_mode": instrument_expression.get("delta_mode"),
            "program_bundle_signature": program_contract.get("bundle_signature"),
        },
    )


def alpha_sleeve_node(
    sleeve_row: Dict[str, Any],
    *,
    parent_node_key: str | None = None,
    deployment_book: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    sleeve_id = str(sleeve_row.get("sleeve_id") or "")
    expression = dict(sleeve_row.get("active_expression") or {})
    monitoring = dict(sleeve_row.get("monitoring_contract") or {})
    instrument_expression = dict(sleeve_row.get("instrument_expression") or {})
    deployment_program = _program_surface(sleeve_row.get("deployment_program"))
    verification_program = _program_surface(sleeve_row.get("verification_program"))
    deployment_book = dict(deployment_book or {})
    return context_node_payload(
        node_key=context_node_key("alpha_sleeve", sleeve_id),
        kind="alpha_sleeve",
        title=f"Alpha Sleeve | {expression.get('predicate_summary') or expression.get('indicator_type') or sleeve_id}",
        abstract_markdown=(
            f"{sleeve_row.get('promotion_state') or 'research'} | "
            f"{expression.get('predicate_summary') or 'unconditional'}"
        ),
        overview={
            "sleeve_id": sleeve_id,
            "candidate_id": sleeve_row.get("candidate_id"),
            "promotion_state": sleeve_row.get("promotion_state"),
            "mechanism": sleeve_row.get("mechanism"),
            "active_expression": expression,
            "instrument_expression": instrument_expression,
            "deployment_program": deployment_program,
            "verification_program": verification_program,
            "risk_envelope": sleeve_row.get("risk_envelope"),
            "monitoring_contract": monitoring,
            "judge_prior_score": monitoring.get("judge_prior_score"),
            "historical_reward_mean": monitoring.get("historical_reward_mean"),
            "historical_visit_count": monitoring.get("historical_visit_count"),
            "controller_score": monitoring.get("controller_score"),
            "deployment_book": deployment_book,
        },
        scope_kind="alpha_lab",
        scope_key=sleeve_id,
        parent_node_key=parent_node_key,
        source_run_id=str(sleeve_row.get("source_run_id") or ""),
        status=str(deployment_book.get("status") or sleeve_row.get("promotion_state") or ""),
        importance=1.0 if str(sleeve_row.get("promotion_state") or "") == "promoted" else 0.7,
        hotness=float((monitoring.get("significance_score") or 0.0)),
        updated_at_utc=utc_timestamp(),
        created_at_utc=utc_timestamp(),
        metadata={
            "edge_lift_bps": monitoring.get("edge_lift_bps"),
            "judge_prior_score": monitoring.get("judge_prior_score"),
            "historical_reward_mean": monitoring.get("historical_reward_mean"),
            "historical_visit_count": monitoring.get("historical_visit_count"),
            "controller_score": monitoring.get("controller_score"),
            "hedge_overlay": instrument_expression.get("hedge_overlay"),
            "delta_mode": instrument_expression.get("delta_mode"),
            "candidate_program_bundle_signature": deployment_program.get("bundle_signature")
            or deployment_program.get("candidate_program_bundle_signature"),
            "deployment_status": deployment_book.get("status"),
            "approval_class": deployment_book.get("approval_class"),
            "approved_by": deployment_book.get("approved_by"),
            "approved_at_utc": deployment_book.get("approved_at_utc"),
        },
    )


def alpha_research_run_node(research_row: Dict[str, Any], *, parent_node_key: str | None = None) -> Dict[str, Any]:
    research_key = str(research_row.get("research_key") or "latest")
    scoreboard = dict(research_row.get("scoreboard") or {})
    return context_node_payload(
        node_key=context_node_key("alpha_research_run", research_key),
        kind="alpha_research_run",
        title=f"Alpha Research | {research_row.get('request', {}).get('title') or research_key}",
        abstract_markdown=str(research_row.get("summary") or ""),
        overview={
            "research_key": research_key,
            "request": research_row.get("request"),
            "scoreboard": scoreboard,
            "research_charter": research_row.get("research_charter"),
            "program_boundary": research_row.get("program_boundary"),
            "loop_discipline": research_row.get("loop_discipline"),
            "promotions": research_row.get("promotions", []),
            "retirement_updates": research_row.get("retirement_updates", []),
            "rejected_candidates": research_row.get("rejected_candidates", []),
            "ablations": research_row.get("ablations", []),
        },
        scope_kind="alpha_lab",
        scope_key=research_key,
        parent_node_key=parent_node_key,
        source_run_id=str(research_row.get("source_job_key") or ""),
        status=str(research_row.get("validation_state") or ""),
        importance=float(len(research_row.get("promotions", []) or [])),
        hotness=float(scoreboard.get("focus_count") or 0),
        updated_at_utc=utc_timestamp(),
        created_at_utc=utc_timestamp(),
        metadata={
            "generated_at_utc": research_row.get("generated_at_utc"),
            "search_diagnostics": scoreboard.get("search_diagnostics"),
            "research_charter": research_row.get("research_charter"),
            "program_boundary": research_row.get("program_boundary"),
            "loop_discipline": research_row.get("loop_discipline"),
        },
    )
