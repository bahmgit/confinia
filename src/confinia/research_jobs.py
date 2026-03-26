from __future__ import annotations

from functools import lru_cache
import signal
import time
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

from .analysis_lane import (
    build_workspace_manifest,
    collect_analysis_requests,
    collect_lab_research_requests,
    is_scenario_request,
    prepare_analysis_workspace,
    request_kind as analysis_request_kind,
    render_analysis_report,
    verify_created_artifacts,
)
from .home import current_alpha_lab_executable
from .process_leases import (
    cancel_process_leases,
    heartbeat_process_lease,
    load_process_leases,
    reap_orphaned_process_leases,
    register_process_lease,
    release_process_lease,
)
from .run_settlement import reconcile_run_after_async
from .scenario_lab import (
    prepare_scenario_workspace,
    render_scenario_report,
    scenario_events,
    write_events_jsonl,
)
from .mandate_program import MandateProgram, load_mandate_program
from .storage import Storage
from .truth_anchors import truth_anchor_from_packet
from .util import ensure_dir, excerpt, hash_file, load_json, stable_key, tail_text, utc_timestamp, write_json, write_text


class DaemonShutdownRequested(BaseException):
    pass


@lru_cache(maxsize=1)
def _cycle_api() -> Dict[str, Any]:
    from .cycle import (
        _analysis_data_access,
        _load_policy,
        _prompt_artifact_access,
        _prompt_limits,
        _record_role_execution,
        _role_approval_policy,
        _role_fallback_models,
        _role_model,
        _role_packet_view,
        _role_reasoning_effort,
        _role_sandbox_mode,
        _role_timeout_sec,
        _source_policy,
        _web_search_roles,
        artifact_root,
        state_db_path,
    )

    return {
        "analysis_data_access": _analysis_data_access,
        "load_policy": _load_policy,
        "prompt_artifact_access": _prompt_artifact_access,
        "prompt_limits": _prompt_limits,
        "record_role_execution": _record_role_execution,
        "role_approval_policy": _role_approval_policy,
        "role_fallback_models": _role_fallback_models,
        "role_model": _role_model,
        "role_packet_view": _role_packet_view,
        "role_reasoning_effort": _role_reasoning_effort,
        "role_sandbox_mode": _role_sandbox_mode,
        "role_timeout_sec": _role_timeout_sec,
        "source_policy": _source_policy,
        "web_search_roles": _web_search_roles,
        "artifact_root": artifact_root,
        "state_db_path": state_db_path,
    }


def _run_codex_role(*args: Any, **kwargs: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    from .agent_runtime import run_agent_role

    return run_agent_role(*args, **kwargs)


def _load_program_config(program_path: Path):
    from .config import load_program

    return load_program(program_path)


def research_job_root(program) -> Path:
    return ensure_dir(
        program.resolve_path(program.runtime.get("artifact_root", "var/confinia"))
        / str(program.research_jobs["job_subdir"])
    )


def _union_preserve(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _job_key(*parts: str) -> str:
    return stable_key(*parts, max_slug_len=48)


def _job_mandate_bundle(storage: Storage, job: Dict[str, Any]) -> Tuple[Dict[str, Any], MandateProgram | None, Tuple[Path, ...]]:
    mandate_key = str(job.get("mandate_key") or "").strip()
    if not mandate_key:
        return {}, None, ()
    mandate = storage.load_mandate(mandate_key)
    if mandate is None:
        return {"mandate_key": mandate_key}, None, ()
    program_path = str(mandate.get("program_path") or "").strip()
    if not program_path:
        return dict(mandate), None, ()
    try:
        mandate_program = load_mandate_program(Path(program_path))
    except Exception:
        return dict(mandate), None, ()
    return dict(mandate), mandate_program, (mandate_program.path,)


def _effective_research_jobs_cfg(
    *,
    storage: Storage | None,
    program,
    mandate_key: str | None = None,
) -> Dict[str, Any]:
    cfg = dict(getattr(program, "research_jobs", {}) or {})
    mandate_token = str(mandate_key or "").strip()
    if not mandate_token or storage is None:
        return cfg
    mandate = storage.load_mandate(mandate_token)
    if mandate is None:
        return cfg
    program_path = str(mandate.get("program_path") or "").strip()
    if not program_path:
        return cfg
    try:
        mandate_program = load_mandate_program(Path(program_path))
    except Exception:
        return cfg
    return {**cfg, **(mandate_program.research_jobs or {})}


def _research_job_summary_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "job_key": row["job_key"],
        "job_kind": row["job_kind"],
        "role_name": row["role_name"],
        "title": row["title"],
        "objective": row["objective"],
        "status": row["status"],
        "priority": row["priority"],
        "summary": row.get("summary"),
        "updated_at_utc": row.get("updated_at_utc"),
        "source_run_id": row.get("source_run_id"),
        "source_case_key": row.get("source_case_key"),
        "source_hypothesis_key": row.get("source_hypothesis_key"),
        "request_kind": ((row.get("request") or {}).get("request") or {}).get("request_kind")
        or ((row.get("request") or {}).get("request_kind"))
        or row.get("job_kind"),
        "requested_by_roles": row.get("requested_by_roles", []),
        "report_json_path": row.get("report_json_path"),
        "report_md_path": row.get("report_md_path"),
    }


def render_research_job_summary(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [_research_job_summary_row(row) for row in rows]


def _utc_age_seconds(timestamp: str | None) -> float | None:
    token = str(timestamp or "").strip()
    if not token:
        return None
    try:
        parsed = datetime.fromisoformat(token.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds())


def _job_excerpt_path(job: Dict[str, Any]) -> Path | None:
    job_dir = Path(str(job.get("job_dir") or "")).expanduser() if job.get("job_dir") else None
    status = str(job.get("status") or "")
    if status in {"completed", "failed", "cancelled"}:
        for raw in (job.get("report_md_path"), job.get("report_json_path")):
            if raw:
                path = Path(str(raw))
                if path.exists() and path.is_file():
                    return path
    if job_dir is None or not job_dir.exists():
        return None
    candidates = sorted(
        [
            path
            for pattern in ("*.stderr.txt", "*.jsonl", "*.trace_events.json", "*.md", "*.json")
            for path in job_dir.glob(pattern)
            if path.is_file()
        ],
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _job_excerpt(job: Dict[str, Any], *, max_chars: int) -> Tuple[str | None, str | None]:
    path = _job_excerpt_path(job)
    if path is None:
        summary = str(job.get("summary") or "").strip()
        return None, excerpt(summary, max_chars) if summary else None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return str(path), None
    return str(path), excerpt(tail_text(text, max_chars=max_chars), max_chars)


def _artifact_kind(path: Path) -> str:
    name = path.name
    if name.endswith(".stderr.txt"):
        return "stderr_txt"
    if name.endswith(".stdout.txt"):
        return "stdout_txt"
    if name.endswith(".jsonl"):
        return "jsonl"
    if name.endswith(".trace_events.json"):
        return "trace_events_json"
    if name.endswith(".md"):
        return "markdown"
    if name.endswith(".json"):
        return "json"
    return "artifact"


def _job_operator_paths(job: Dict[str, Any], lease: Dict[str, Any] | None) -> Tuple[List[Dict[str, Any]], str | None, str | None]:
    paths: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def add_path(label: str, raw_path: str | None, *, live: bool = False) -> None:
        token = str(raw_path or "").strip()
        if not token:
            return
        path = Path(token).expanduser()
        path_key = str(path.resolve()) if path.exists() else str(path)
        if path_key in seen:
            return
        seen.add(path_key)
        paths.append(
            {
                "label": label,
                "path": path_key,
                "kind": _artifact_kind(path),
                "live": bool(live),
                "exists": path.exists(),
            }
        )

    lease_payload = lease or {}
    add_path("jsonl_live", lease_payload.get("jsonl_live_path"), live=True)
    add_path("stderr_live", lease_payload.get("stderr_live_path"), live=True)
    add_path("stdout_live", lease_payload.get("stdout_live_path"), live=True)
    add_path("primary_output", lease_payload.get("primary_output_path"), live=True)
    add_path("report_markdown", job.get("report_md_path"))
    add_path("report_json", job.get("report_json_path"))

    job_dir = Path(str(job.get("job_dir") or "")).expanduser() if job.get("job_dir") else None
    if job_dir is not None and job_dir.exists():
        exclude_names = {
            "directive.md",
            "source_policy.json",
            "memory_digest.md",
            "context_digest.md",
            "context_spine.json",
            "case_dossier.json",
            "research_packet_view.json",
            "request.json",
        }
        discovered = sorted(
            [
                path
                for pattern in ("*.stderr.txt", "*.stdout.txt", "*.jsonl", "*.trace_events.json", "*.md", "*.json", "*/*.md", "*/*.json", "*/*.jsonl")
                for path in job_dir.glob(pattern)
                if path.is_file() and path.name not in exclude_names
            ],
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in discovered[:8]:
            add_path("artifact", str(path))

    primary = None
    primary_kind = None
    for preferred_label in ("jsonl_live", "stderr_live", "stdout_live", "primary_output", "report_markdown", "report_json", "artifact"):
        candidate = next((item for item in paths if item["label"] == preferred_label and item.get("exists")), None)
        if candidate is not None:
            primary = str(candidate["path"])
            primary_kind = str(candidate["kind"])
            break
    return paths, primary, primary_kind


def render_research_job_operator_text(payload: Dict[str, Any]) -> str:
    counts = payload.get("counts") or {}
    jobs = payload.get("jobs") or []
    lines = [
        "# Research Jobs",
        "",
        f"- queued={int(counts.get('queued') or 0)} running={int(counts.get('running') or 0)} completed={int(counts.get('completed') or 0)} failed={int(counts.get('failed') or 0)} cancelled={int(counts.get('cancelled') or 0)}",
    ]
    if not jobs:
        lines.append("- No matching jobs.")
        return "\n".join(lines)
    for row in jobs:
        lines.extend(
            [
                "",
                f"## {row.get('job_key')} [{row.get('status')}] {row.get('job_kind')}",
                f"- Title: {row.get('title')}",
                f"- Objective: {excerpt(str(row.get('objective') or ''), 220)}",
            ]
        )
        summary = str(row.get("summary") or "").strip()
        if summary:
            lines.append(f"- Summary: {excerpt(summary, 220)}")
        operator_view = row.get("operator_view") or {}
        if operator_view.get("primary_output_path"):
            lines.append(
                f"- Primary Output: {operator_view.get('primary_output_kind')} {operator_view.get('primary_output_path')}"
            )
        active_lease = row.get("active_lease") or {}
        if active_lease:
            lines.append(
                f"- Live Lease: pid={active_lease.get('pid')} heartbeat_age={active_lease.get('heartbeat_age_sec')}s stem={active_lease.get('artifact_stem')}"
            )
        inspect_paths = list(operator_view.get("inspect_paths") or [])[:5]
        if inspect_paths:
            lines.append("- Inspect Paths:")
            for item in inspect_paths:
                live_label = " live" if item.get("live") else ""
                lines.append(f"  - [{item.get('kind')}{live_label}] {item.get('path')}")
        recent_excerpt = str(row.get("recent_excerpt") or "").strip()
        if recent_excerpt:
            lines.extend(["- Recent Excerpt:", recent_excerpt])
    return "\n".join(lines)


def research_job_runtime_payload(
    storage: Storage,
    *,
    lease_root: Path,
    limit: int = 20,
    statuses: Sequence[str] | None = None,
    job_key: str | None = None,
    tail_chars: int = 800,
) -> Dict[str, Any]:
    rows = [storage.load_research_job(job_key)] if job_key else storage.load_recent_research_jobs(limit=limit, statuses=statuses)
    jobs = [row for row in rows if row]
    lease_index: Dict[str, Dict[str, Any]] = {}
    for lease in load_process_leases(lease_root):
        if str(lease.get("owner_kind") or "") != "research_job":
            continue
        owner_key = str(lease.get("owner_key") or "").strip()
        if owner_key:
            lease_index[owner_key] = lease
    rendered: List[Dict[str, Any]] = []
    for row in jobs:
        summary = _research_job_summary_row(row)
        excerpt_path, excerpt_text = _job_excerpt(row, max_chars=tail_chars)
        job_lease = lease_index.get(str(row.get("job_key") or ""))
        heartbeat_age = _utc_age_seconds(str(row.get("heartbeat_at_utc") or ""))
        lease_age = _utc_age_seconds(str((job_lease or {}).get("heartbeat_at_utc") or ""))
        inspect_paths, primary_output_path, primary_output_kind = _job_operator_paths(row, job_lease)
        rendered.append(
            {
                **summary,
                "mandate_key": row.get("mandate_key"),
                "owner_daemon": row.get("owner_daemon"),
                "job_dir": row.get("job_dir"),
                "heartbeat_at_utc": row.get("heartbeat_at_utc"),
                "heartbeat_age_sec": round(heartbeat_age, 3) if heartbeat_age is not None else None,
                "recent_excerpt_path": excerpt_path,
                "recent_excerpt": excerpt_text,
                "operator_view": {
                    "mode": (
                        "live"
                        if job_lease
                        else "completed"
                        if str(row.get("status") or "") in {"completed", "failed", "cancelled"}
                        else "pending"
                    ),
                    "primary_output_path": primary_output_path,
                    "primary_output_kind": primary_output_kind,
                    "inspect_paths": inspect_paths,
                },
                "active_lease": {
                    "lease_key": job_lease.get("lease_key"),
                    "pid": job_lease.get("pid"),
                    "heartbeat_at_utc": job_lease.get("heartbeat_at_utc"),
                    "heartbeat_age_sec": round(lease_age, 3) if lease_age is not None else None,
                    "artifact_stem": job_lease.get("artifact_stem"),
                    "command": job_lease.get("command"),
                    "run_dir": job_lease.get("run_dir"),
                }
                if job_lease
                else None,
            }
        )
    return {
        "counts": storage.load_research_job_counts(),
        "active_job_keys": storage.load_active_research_job_keys(),
        "jobs": rendered,
    }


def cancel_runtime_research_job(storage: Storage, *, lease_root: Path, job_key: str, summary: str) -> Dict[str, Any]:
    row = storage.load_research_job(job_key)
    if row is None:
        raise RuntimeError(f"unknown research job: {job_key}")
    cancelled_leases = cancel_process_leases(lease_root, owner_kind="research_job", owner_key=job_key)
    storage.cancel_research_job(job_key, summary)
    updated = storage.load_research_job(job_key) or row
    return {
        "job": _research_job_summary_row(updated),
        "status": updated.get("status"),
        "cancelled_leases": cancelled_leases,
    }


def _record_job_event(
    storage: Storage,
    *,
    run_id: str | None,
    case_key: str | None,
    event_type: str,
    title: str,
    body_markdown: str,
    payload: Dict[str, Any],
    severity: str = "normal",
) -> None:
    storage.record_event(
        run_id=run_id,
        event_type=event_type,
        severity=severity,
        title=title,
        body_markdown=body_markdown,
        payload=payload,
        case_key=case_key,
    )


def _apply_async_expert_report(
    storage: Storage,
    *,
    run_id: str,
    case_key: str,
    role_name: str,
    report: Dict[str, Any],
    truth_anchor: Dict[str, Any] | None = None,
) -> List[str]:
    linked: List[str] = []
    round_name = "async_external_research"
    for observation in report.get("observations", []):
        storage.add_forum_post(
            run_id=run_id,
            round_name=round_name,
            role=role_name,
            post_type="observation",
            hypothesis_key=None,
            title=observation["title"],
            body_markdown=observation["body_markdown"],
            confidence=observation.get("confidence"),
            novelty=observation.get("novelty"),
            urgency=observation.get("urgency"),
            cited_sources=observation.get("cited_sources", []),
            questions=observation.get("questions", []),
            case_key=case_key,
        )
    for candidate in report.get("candidate_hypotheses", []):
        hypothesis_key = storage.upsert_hypothesis(
            run_id=run_id,
            title=candidate["title"],
            thesis=candidate["thesis"],
            venue_scope=candidate.get("venue_scope", []),
            expression_preferences=candidate.get("expression_preferences", []),
            confidence=float(candidate.get("confidence", 0.0)),
            novelty=float(candidate.get("novelty", 0.0)),
            urgency=float(candidate.get("urgency", 0.0)),
            support=candidate.get("supporting_evidence", []),
            counter=candidate.get("counter_evidence", []),
            next_review_at_utc=candidate.get("next_review_at_utc"),
            status="watch" if not candidate.get("should_escalate_now") else "proposal",
            truth_anchor=truth_anchor,
        )
        linked.append(hypothesis_key)
        storage.add_forum_post(
            run_id=run_id,
            round_name=round_name,
            role=role_name,
            post_type="hypothesis",
            hypothesis_key=hypothesis_key,
            title=candidate["title"],
            body_markdown=candidate["thesis"] + "\n\nWhy now: " + candidate["why_now"],
            confidence=candidate.get("confidence"),
            novelty=candidate.get("novelty"),
            urgency=candidate.get("urgency"),
            cited_sources=candidate.get("cited_sources", []),
            questions=candidate.get("follow_up_questions", []),
            case_key=case_key,
        )
    for request in report.get("indicator_requests", []):
        storage.add_forum_post(
            run_id=run_id,
            round_name=round_name,
            role=role_name,
            post_type="indicator_request",
            hypothesis_key=request.get("hypothesis_key"),
            title=request["title"],
            body_markdown=request["objective"] + "\n\nScope: " + request["scope_markdown"],
            confidence=request.get("confidence"),
            novelty=request.get("novelty"),
            urgency=request.get("urgency"),
            cited_sources=request.get("cited_sources", []),
            questions=request.get("questions", []),
            case_key=case_key,
        )
    for request in report.get("analysis_requests", []):
        storage.add_forum_post(
            run_id=run_id,
            round_name=round_name,
            role=role_name,
            post_type="analysis_request",
            hypothesis_key=request.get("hypothesis_key"),
            title=request["title"],
            body_markdown=request["objective"] + "\n\nScope: " + request["scope_markdown"],
            confidence=None,
            novelty=None,
            urgency=float(request.get("priority", 1)),
            cited_sources=request.get("cited_sources", []),
            questions=list(request.get("preferred_methods", [])),
            case_key=case_key,
        )
    return _union_preserve(linked)


def queue_case_external_research_job(
    *,
    storage: Storage,
    program,
    policy: Dict[str, Any],
    run_id: str,
    case: Dict[str, Any],
    run_dir: Path,
    packet: Dict[str, Any],
    directive_text: str,
    trigger_report: Dict[str, Any],
    memory_digest: str,
    forum_context: str,
    case_payload: Dict[str, Any],
    context_spine: Dict[str, Any] | None = None,
    mandate_key: str | None = None,
) -> Dict[str, Any] | None:
    cfg = getattr(program, "research_jobs", {})
    if not bool(cfg.get("enabled", False)) or not bool(cfg.get("queue_external_research", True)):
        return None
    cycle = _cycle_api()
    job_key = _job_key("external_research", run_id, case["case_key"])
    job_dir = ensure_dir(research_job_root(program) / job_key)
    existing = storage.load_research_job(job_key)
    packet_view = cycle["role_packet_view"](packet, "external_research_desk")
    source_policy = cycle["source_policy"](policy)
    write_text(job_dir / "directive.md", directive_text)
    write_json(job_dir / "source_policy.json", source_policy)
    write_json(job_dir / "research_packet_view.json", packet_view)
    write_text(job_dir / "forum_context.md", forum_context)
    write_text(job_dir / "memory_digest.md", memory_digest)
    write_text(job_dir / "context_digest.md", storage.render_context_digest(scope_kind="case", scope_key=case["case_key"], limit=12))
    write_json(job_dir / "case_dossier.json", case_payload)
    if context_spine is not None:
        write_json(job_dir / "context_spine.json", context_spine)
    write_json(job_dir / "trigger_report.json", trigger_report)
    request_payload = {
        "job_key": job_key,
        "job_kind": "external_research",
        "role_name": "external_research_desk",
        "source_run_id": run_id,
        "mandate_key": mandate_key,
        "source_case_key": case["case_key"],
        "title": f"Async external research: {case['title']}",
        "objective": "Challenge and contextualize the current case with external research without blocking the live desk.",
        "job_dir": str(job_dir),
    }
    truth_anchor = truth_anchor_from_packet(packet)
    row = storage.ensure_research_job(
        job_key=job_key,
        mandate_key=mandate_key,
        source_run_id=run_id,
        source_case_key=case["case_key"],
        source_hypothesis_key=None,
        job_kind="external_research",
        role_name="external_research_desk",
        title=request_payload["title"],
        objective=request_payload["objective"],
        priority=int(case.get("priority", 1)),
        requested_by_roles=["research_editor", "chief_strategist"],
        request_payload=request_payload,
        job_dir=job_dir,
        truth_anchor=truth_anchor,
    )
    if existing is None or existing.get("status") not in {"queued", "running", "completed"}:
        _record_job_event(
            storage,
            run_id=run_id,
            case_key=case["case_key"],
            event_type="research_job_queued",
            title=f"Queued async external research for {case['title']}",
            body_markdown=request_payload["objective"],
            payload={"job_key": job_key, "job_kind": "external_research", "role_name": "external_research_desk"},
        )
    return row


def queue_case_analysis_jobs(
    *,
    storage: Storage,
    program,
    data_sources,
    policy: Dict[str, Any],
    run_id: str,
    case_key: str | None,
    run_dir: Path,
    packet: Dict[str, Any],
    directive_text: str,
    forum_context: str,
    scout_round1: Dict[str, Dict[str, Any]],
    case_payload: Dict[str, Any] | None = None,
    context_spine: Dict[str, Any] | None = None,
    mandate_key: str | None = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not bool(program.analysis.get("enabled", True)):
        return [], {"enabled": False, "requests": [], "execution_mode": "disabled"}
    if not bool(program.analysis.get("auto_run", True)):
        return [], {"enabled": True, "auto_run": False, "requests": [], "execution_mode": "manual"}
    cfg = _effective_research_jobs_cfg(storage=storage, program=program, mandate_key=mandate_key)
    if not bool(cfg.get("enabled", False)) or not bool(cfg.get("queue_analysis", True)):
        return [], {"enabled": True, "execution_mode": "inline_disabled", "requests": []}

    requests = collect_analysis_requests(
        scout_round1,
        max_requests=int(program.analysis.get("max_requests_per_case", program.analysis.get("max_requests_per_cycle", 0))),
    )
    if not requests:
        return [], {"enabled": True, "execution_mode": "queued", "requests": []}

    cycle = _cycle_api()
    source_policy = cycle["source_policy"](policy)
    data_access = cycle["analysis_data_access"](data_sources)
    memory_digest = storage.render_memory_digest(
        storage.load_memory_snapshot(
            max_hypotheses=12,
            max_posts=24,
            max_notes=16,
            max_docket=12,
        )
    )
    queued_rows: List[Dict[str, Any]] = []
    manifest: Dict[str, Any] = {"enabled": True, "execution_mode": "queued", "requests": []}
    truth_anchor = truth_anchor_from_packet(packet)
    for request in requests:
        job_kind = "scenario_lab" if is_scenario_request(request) else "analysis"
        request["request_kind"] = analysis_request_kind(request)
        job_key = _job_key(job_kind, case_key or run_id, request["request_key"])
        job_dir = ensure_dir(research_job_root(program) / job_key)
        packet_view = cycle["role_packet_view"](packet, "analysis_worker")
        if job_kind == "scenario_lab":
            workspace_dir = prepare_scenario_workspace(
                analysis_root=job_dir,
                request=request,
                packet_view=packet_view,
                forum_context=forum_context,
                source_policy=source_policy,
                data_access=data_access,
                case_payload=case_payload,
                context_spine=context_spine,
            )
        else:
            workspace_dir = prepare_analysis_workspace(
                analysis_root=job_dir,
                request=request,
                packet_view=packet_view,
                forum_context=forum_context,
                source_policy=source_policy,
                data_access=data_access,
            )
            if case_payload is not None:
                write_json(workspace_dir / "case_dossier.json", case_payload)
            if context_spine is not None:
                write_json(workspace_dir / "context_spine.json", context_spine)
        write_text(job_dir / "directive.md", directive_text)
        write_text(job_dir / "memory_digest.md", memory_digest)
        write_text(
            job_dir / "context_digest.md",
            storage.render_context_digest(
                scope_kind="case" if case_key else None,
                scope_key=case_key,
                query_text=request.get("title"),
                limit=12,
            ),
        )
        request_payload = {
            "job_key": job_key,
            "job_kind": job_kind,
            "role_name": "analysis_worker",
            "source_run_id": run_id,
            "mandate_key": mandate_key,
            "source_case_key": case_key,
            "request": request,
            "workspace_dir": str(workspace_dir),
            "job_dir": str(job_dir),
        }
        existing = storage.load_research_job(job_key)
        row = storage.ensure_research_job(
            job_key=job_key,
            mandate_key=mandate_key,
            source_run_id=run_id,
            source_case_key=case_key,
            source_hypothesis_key=request.get("hypothesis_key"),
            job_kind=job_kind,
            role_name="analysis_worker",
            title=request["title"],
            objective=request["objective"],
            priority=int(request.get("priority", 1)),
            requested_by_roles=request.get("requested_by_roles", []),
            request_payload=request_payload,
            job_dir=job_dir,
            truth_anchor=truth_anchor,
        )
        if existing is None or existing.get("status") not in {"queued", "running", "completed"}:
            _record_job_event(
                storage,
                run_id=run_id,
                case_key=case_key,
                event_type="research_job_queued",
                title=f"Queued async {job_kind.replace('_', ' ')}: {request['title']}",
                body_markdown=request["objective"],
                payload={
                    "job_key": job_key,
                    "job_kind": job_kind,
                    "request_key": request["request_key"],
                    "requested_by_roles": request.get("requested_by_roles", []),
                },
            )
        queued_rows.append(row)
        manifest["requests"].append({"request": request, "job": _research_job_summary_row(row)})
    return queued_rows, manifest


def queue_lab_research_jobs(
    *,
    storage: Storage,
    program,
    run_id: str,
    case_key: str | None,
    reports: Dict[str, Dict[str, Any]],
    source_role: str,
    mandate_key: str | None = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cfg = _effective_research_jobs_cfg(storage=storage, program=program, mandate_key=mandate_key)
    if not bool(cfg.get("enabled", False)) or not bool(cfg.get("queue_lab_research", True)):
        return [], {"enabled": False, "execution_mode": "disabled", "requests": []}
    requests = collect_lab_research_requests(
        reports,
        max_requests=int(cfg.get("max_lab_research_jobs", program.analysis.get("max_requests_per_case", 2))),
    )
    if not requests:
        return [], {"enabled": True, "execution_mode": "queued", "requests": []}
    queued_rows: List[Dict[str, Any]] = []
    manifest: Dict[str, Any] = {"enabled": True, "execution_mode": "queued", "requests": []}
    for request in requests:
        job_key = _job_key("lab_research", case_key or run_id, request["request_key"])
        job_dir = ensure_dir(research_job_root(program) / job_key)
        request_payload = {
            "job_key": job_key,
            "job_kind": "lab_research",
            "role_name": "lab_research_worker",
            "source_run_id": run_id,
            "mandate_key": mandate_key,
            "source_case_key": case_key,
            "request": request,
            "job_dir": str(job_dir),
        }
        write_json(job_dir / "lab_research_request.json", request_payload)
        existing = storage.load_research_job(job_key)
        row = storage.ensure_research_job(
            job_key=job_key,
            mandate_key=mandate_key,
            source_run_id=run_id,
            source_case_key=case_key,
            source_hypothesis_key=request.get("hypothesis_key"),
            job_kind="lab_research",
            role_name="lab_research_worker",
            title=request["title"],
            objective=request["objective"],
            priority=int(request.get("priority", 1)),
            requested_by_roles=request.get("requested_by_roles", []) or [source_role],
            request_payload=request_payload,
            job_dir=job_dir,
            truth_anchor=(storage.load_run(run_id) or {}).get("truth_anchor"),
        )
        if existing is None or existing.get("status") not in {"queued", "running", "completed"}:
            _record_job_event(
                storage,
                run_id=run_id,
                case_key=case_key,
                event_type="research_job_queued",
                title=f"Queued lab research: {request['title']}",
                body_markdown=request["objective"],
                payload={
                    "job_key": job_key,
                    "job_kind": "lab_research",
                    "request_key": request["request_key"],
                    "requested_by_roles": request.get("requested_by_roles", []) or [source_role],
                },
            )
        queued_rows.append(row)
        manifest["requests"].append({"request": request, "job": _research_job_summary_row(row)})
    return queued_rows, manifest


def _job_heartbeat_callback(state_db: Path, health_path: Path, job_key: str, health: Dict[str, Any]) -> None:
    def callback(update: Dict[str, Any]) -> None:
        storage = Storage(state_db)
        try:
            storage.heartbeat_research_job(job_key, summary=f"running {update.get('role_name')}")
        finally:
            storage.close()
        health["current_stage"] = f"running:{update.get('role_name')}"
        health["last_progress_at_utc"] = update.get("updated_at_utc")
        write_json(health_path, {**health, "updated_at_utc": utc_timestamp()})

    return callback


def _run_external_research_job(
    *,
    storage: Storage,
    program,
    policy: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    schema_paths: Dict[str, Path],
    job: Dict[str, Any],
    lease_root: Path,
    health: Dict[str, Any],
    state_db: Path,
    health_path: Path,
) -> None:
    cycle = _cycle_api()
    job_dir = Path(job["job_dir"]).resolve()
    request = job.get("request") or {}
    source_run_id = str(job["source_run_id"])
    case_key = str(job.get("source_case_key") or "")
    mandate_payload, mandate_program, task_program_paths = _job_mandate_bundle(storage, job)
    web_roles = cycle["web_search_roles"](policy)
    output, meta = _run_codex_role(
        program=program,
        repo_root=program.root,
        role_name="external_research_desk",
        artifact_stem="external_research_desk",
        system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
        role_prompt_path=role_prompt_paths["external_research_desk"],
        research_program_path=program.constitution_prompt_path(),
        task_program_paths=task_program_paths,
        schema_path=schema_paths["expert"],
        model=cycle["role_model"](policy, "external_research_desk"),
        fallback_models=cycle["role_fallback_models"](policy, "external_research_desk"),
        reasoning_effort=cycle["role_reasoning_effort"](policy, "external_research_desk"),
        approval_policy=cycle["role_approval_policy"](policy, "external_research_desk"),
        sandbox_mode=cycle["role_sandbox_mode"](policy, "external_research_desk"),
        web_search_enabled="external_research_desk" in web_roles,
        js_repl_node_path=policy.get("js_repl_node_path"),
        run_dir=job_dir,
        context_sections=[
            ("MANDATE JSON", mandate_payload),
            ("PHASE JSON", {"round": "async_external_research", "role": "external_research_desk", "mode": "research_job", "case_key": case_key, "mission": request.get("objective")}),
            ("OPERATOR DIRECTIVE", Path(job_dir / "directive.md").read_text(encoding="utf-8")),
            ("SOURCE POLICY JSON", load_json(job_dir / "source_policy.json")),
            ("ARTIFACT ACCESS JSON", cycle["prompt_artifact_access"](run_dir=job_dir, packet_path=job_dir / "research_packet_view.json", forum_context_path=job_dir / "forum_context.md", memory_digest_path=job_dir / "memory_digest.md", case_dir=job_dir, extra_artifacts={"case_dossier_json": job_dir / "case_dossier.json", "context_spine_json": job_dir / "context_spine.json", "context_digest_md": job_dir / "context_digest.md", "trigger_report_json": job_dir / "trigger_report.json"})),
            ("CASE DOSSIER JSON", load_json(job_dir / "case_dossier.json")),
            ("CONTEXT DIGEST MARKDOWN", Path(job_dir / "context_digest.md").read_text(encoding="utf-8")),
            ("RESEARCH PACKET JSON", load_json(job_dir / "research_packet_view.json")),
            ("MEMORY DIGEST MARKDOWN", Path(job_dir / "memory_digest.md").read_text(encoding="utf-8")),
            ("FORUM CONTEXT MARKDOWN", Path(job_dir / "forum_context.md").read_text(encoding="utf-8")),
            ("TRIGGER REPORT JSON", load_json(job_dir / "trigger_report.json")),
        ],
        prompt_limits=cycle["prompt_limits"](
            policy,
            int(program.prompting.get("operator_directive_chars", 6000)),
            "external_research_desk",
            mandate_program,
        ),
        timeout_sec=0
        if bool(program.research_jobs["disable_timeouts"])
        else cycle["role_timeout_sec"](policy, "external_research_desk", mandate_program),
        lease_root=lease_root,
        process_owner={"kind": "research_job", "key": job["job_key"]},
        heartbeat_sec=int(program.research_jobs["heartbeat_sec"]),
        heartbeat_callback=_job_heartbeat_callback(state_db, health_path, job["job_key"], health),
    )
    report_json_path = Path(meta["artifacts"]["output_path"])
    report_md_path = job_dir / "external_research_report.md"
    write_text(
        report_md_path,
        "\n".join(
            [
                f"# Async External Research {job['job_key']}",
                "",
                f"- Title: {job['title']}",
                f"- Summary: {output.get('summary', '')}",
                "",
                "## Observations",
                *[f"- {item['title']}: {item['body_markdown']}" for item in output.get("observations", [])],
            ]
        ),
    )
    cycle["record_role_execution"](storage=storage, run_id=source_run_id, role_name="external_research_desk", metadata=meta, case_key=case_key or None)
    linked_hypotheses = _apply_async_expert_report(
        storage,
        run_id=source_run_id,
        case_key=case_key,
        role_name="external_research_desk",
        report=output,
        truth_anchor=job.get("truth_anchor"),
    )
    for hypothesis_key in linked_hypotheses:
        storage.nudge_hypothesis(hypothesis_key)
    if case_key:
        storage.nudge_case(case_key)
    storage.complete_research_job(
        job_key=job["job_key"],
        summary=str(output.get("summary") or ""),
        result_payload=output,
        cited_sources=output.get("cited_sources", []),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        truth_anchor=job.get("truth_anchor"),
    )
    _record_job_event(
        storage,
        run_id=source_run_id,
        case_key=case_key or None,
        event_type="research_job_completed",
        title=f"Async external research completed: {job['title']}",
        body_markdown=str(output.get("summary") or ""),
        payload={"job_key": job["job_key"], "job_kind": "external_research", "linked_hypotheses": linked_hypotheses},
    )


def _run_analysis_job(
    *,
    storage: Storage,
    program,
    policy: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    schema_paths: Dict[str, Path],
    job: Dict[str, Any],
    lease_root: Path,
    health: Dict[str, Any],
    state_db: Path,
    health_path: Path,
) -> None:
    cycle = _cycle_api()
    job_dir = Path(job["job_dir"]).resolve()
    request = (job.get("request") or {}).get("request") or {}
    source_run_id = str(job["source_run_id"])
    case_key = job.get("source_case_key")
    mandate_payload, mandate_program, task_program_paths = _job_mandate_bundle(storage, job)
    workspace_dir = Path((job.get("request") or {}).get("workspace_dir") or job_dir / request["request_key"]).resolve()
    artifact_access = cycle["prompt_artifact_access"](
        run_dir=job_dir,
        packet_path=workspace_dir / "research_packet_view.json",
        forum_context_path=workspace_dir / "forum_context.md",
        memory_digest_path=job_dir / "memory_digest.md",
        workspace_dir=workspace_dir,
        extra_artifacts={
            "analysis_request_json": workspace_dir / "analysis_request.json",
            "research_packet_view_json": workspace_dir / "research_packet_view.json",
            "source_policy_json": workspace_dir / "source_policy.json",
            "data_access_json": workspace_dir / "data_access.json",
            "case_dossier_json": workspace_dir / "case_dossier.json",
            "context_spine_json": workspace_dir / "context_spine.json",
            "context_digest_md": job_dir / "context_digest.md",
        },
    )
    web_roles = cycle["web_search_roles"](policy)
    output, meta = _run_codex_role(
        program=program,
        repo_root=workspace_dir,
        role_name="analysis_worker",
        artifact_stem=f"analysis__{request['request_key']}",
        system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
        role_prompt_path=role_prompt_paths["analysis_worker"],
        research_program_path=program.constitution_prompt_path(),
        role_program_paths=(program.role_program_map().get("analysis_worker", ()) if callable(getattr(program, "role_program_map", None)) else ()),
        task_program_paths=task_program_paths,
        schema_path=schema_paths["analysis"],
        model=cycle["role_model"](policy, "analysis_worker"),
        fallback_models=cycle["role_fallback_models"](policy, "analysis_worker"),
        reasoning_effort=cycle["role_reasoning_effort"](policy, "analysis_worker"),
        approval_policy=cycle["role_approval_policy"](policy, "analysis_worker"),
        sandbox_mode=cycle["role_sandbox_mode"](policy, "analysis_worker"),
        web_search_enabled="analysis_worker" in web_roles,
        js_repl_node_path=policy.get("js_repl_node_path"),
        run_dir=job_dir,
        context_sections=[
            ("MANDATE JSON", mandate_payload),
            ("PHASE JSON", {"round": "analysis_async", "role": "analysis_worker", "mission": "Perform long-running read-only research computation without blocking the live desk."}),
            ("OPERATOR DIRECTIVE", Path(job_dir / "directive.md").read_text(encoding="utf-8")),
            ("SOURCE POLICY JSON", load_json(workspace_dir / "source_policy.json")),
            ("ANALYSIS REQUEST JSON", load_json(workspace_dir / "analysis_request.json")),
            ("ANALYSIS WORKSPACE JSON", {"workspace_dir": str(workspace_dir), "writable_scope": str(workspace_dir)}),
            ("ARTIFACT ACCESS JSON", artifact_access),
            ("CONTEXT DIGEST MARKDOWN", Path(job_dir / "context_digest.md").read_text(encoding="utf-8")),
            ("RESEARCH PACKET JSON", load_json(workspace_dir / "research_packet_view.json")),
            ("FORUM CONTEXT MARKDOWN", Path(workspace_dir / "forum_context.md").read_text(encoding="utf-8")),
            ("MEMORY DIGEST MARKDOWN", Path(job_dir / "memory_digest.md").read_text(encoding="utf-8")),
        ],
        prompt_limits=cycle["prompt_limits"](
            policy,
            int(program.prompting.get("operator_directive_chars", 6000)),
            "analysis_worker",
            mandate_program,
        ),
        timeout_sec=0
        if bool(program.research_jobs["disable_timeouts"])
        else cycle["role_timeout_sec"](policy, "analysis_worker", mandate_program),
        lease_root=lease_root,
        process_owner={"kind": "research_job", "key": job["job_key"]},
        heartbeat_sec=int(program.research_jobs["heartbeat_sec"]),
        heartbeat_callback=_job_heartbeat_callback(state_db, health_path, job["job_key"], health),
    )
    verified_artifacts = verify_created_artifacts(output, workspace_dir)
    report_md_path = workspace_dir / "report.md"
    write_text(report_md_path, render_analysis_report(output, verified_artifacts))
    workspace_manifest = build_workspace_manifest(workspace_dir)
    workspace_manifest_path = workspace_dir / "workspace_manifest.json"
    write_json(workspace_manifest_path, workspace_manifest)
    workspace_manifest_sha256 = hash_file(workspace_manifest_path)
    report_json_path = Path(meta["artifacts"]["output_path"])
    storage.record_analysis_report(
        run_id=source_run_id,
        mandate_key=job.get("mandate_key"),
        request_key=output["request_key"],
        request_title=output["request_title"],
        hypothesis_key=output.get("hypothesis_key"),
        request_kind=str(output.get("request_kind") or request.get("request_kind") or "analysis"),
        context_key=output.get("context_key") or request.get("context_key"),
        status=output["status"],
        summary=output["summary"],
        methodology=output.get("methodology", []),
        key_findings=output.get("key_findings", []),
        follow_up_questions=output.get("follow_up_questions", []),
        cited_sources=output.get("cited_sources", []),
        created_artifacts=verified_artifacts,
        scenario_world=output.get("scenario_world"),
        scenario_path_tree=output.get("scenario_path_tree"),
        scenario_triggers=output.get("scenario_triggers"),
        scenario_missing_observables=output.get("scenario_missing_observables"),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        workspace_dir=workspace_dir,
        case_key=case_key,
        truth_anchor=job.get("truth_anchor"),
    )
    cycle["record_role_execution"](
        storage=storage,
        run_id=source_run_id,
        role_name="analysis_worker",
        metadata=meta,
        hypothesis_key=output.get("hypothesis_key"),
        workspace_dir=workspace_dir,
        workspace_manifest_path=workspace_manifest_path,
        workspace_manifest_sha256=workspace_manifest_sha256,
        case_key=case_key,
    )
    body_lines = [output["summary"], "", "Key findings:"]
    for item in output.get("key_findings", []):
        body_lines.append(f"- {item}")
    storage.add_forum_post(
        run_id=source_run_id,
        round_name="analysis_async",
        role="analysis_worker",
        post_type="analysis_report",
        hypothesis_key=output.get("hypothesis_key"),
        title=output["request_title"],
        body_markdown="\n".join(body_lines),
        confidence=None,
        novelty=None,
        urgency=float(request.get("priority", 1)),
        cited_sources=output.get("cited_sources", []),
        questions=output.get("follow_up_questions", []),
        case_key=case_key,
    )
    storage.complete_research_job(
        job_key=job["job_key"],
        summary=output["summary"],
        result_payload={**output, "created_artifacts": verified_artifacts},
        cited_sources=output.get("cited_sources", []),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        truth_anchor=job.get("truth_anchor"),
    )
    _record_job_event(
        storage,
        run_id=source_run_id,
        case_key=case_key,
        event_type="analysis_completed",
        title=f"Async analysis completed: {output['request_title']}",
        body_markdown=output["summary"],
        payload={
            "job_key": job["job_key"],
            "request_key": output["request_key"],
            "status": output["status"],
            "artifact_count": len(verified_artifacts),
        },
    )
    if case_key:
        storage.nudge_case(case_key)
    if output.get("hypothesis_key"):
        storage.nudge_hypothesis(str(output["hypothesis_key"]))


def _run_scenario_job(
    *,
    storage: Storage,
    program,
    policy: Dict[str, Any],
    role_prompt_paths: Dict[str, Path],
    schema_paths: Dict[str, Path],
    job: Dict[str, Any],
    lease_root: Path,
    health: Dict[str, Any],
    state_db: Path,
    health_path: Path,
) -> None:
    cycle = _cycle_api()
    job_dir = Path(job["job_dir"]).resolve()
    request = (job.get("request") or {}).get("request") or {}
    source_run_id = str(job["source_run_id"])
    case_key = job.get("source_case_key")
    mandate_payload, mandate_program, task_program_paths = _job_mandate_bundle(storage, job)
    workspace_dir = Path((job.get("request") or {}).get("workspace_dir") or job_dir / request["request_key"]).resolve()
    artifact_access = cycle["prompt_artifact_access"](
        run_dir=job_dir,
        packet_path=workspace_dir / "research_packet_view.json",
        forum_context_path=workspace_dir / "forum_context.md",
        memory_digest_path=job_dir / "memory_digest.md",
        workspace_dir=workspace_dir,
        extra_artifacts={
            "scenario_request_json": workspace_dir / "scenario_request.json",
            "scenario_world_json": workspace_dir / "scenario_world.json",
            "case_dossier_json": workspace_dir / "case_dossier.json",
            "context_spine_json": workspace_dir / "context_spine.json",
            "context_digest_md": job_dir / "context_digest.md",
            "source_policy_json": workspace_dir / "source_policy.json",
            "data_access_json": workspace_dir / "data_access.json",
        },
    )
    web_roles = cycle["web_search_roles"](policy)
    output, meta = _run_codex_role(
        program=program,
        repo_root=workspace_dir,
        role_name="analysis_worker",
        artifact_stem=f"scenario__{request['request_key']}",
        system_prompt_path=program.resolve_path(program.prompting["system_prompt_path"]),
        role_prompt_path=role_prompt_paths["analysis_worker"],
        research_program_path=program.constitution_prompt_path(),
        role_program_paths=(program.role_program_map().get("analysis_worker", ()) if callable(getattr(program, "role_program_map", None)) else ()),
        task_program_paths=task_program_paths,
        schema_path=schema_paths["analysis"],
        model=cycle["role_model"](policy, "analysis_worker"),
        fallback_models=cycle["role_fallback_models"](policy, "analysis_worker"),
        reasoning_effort=cycle["role_reasoning_effort"](policy, "analysis_worker"),
        approval_policy=cycle["role_approval_policy"](policy, "analysis_worker"),
        sandbox_mode=cycle["role_sandbox_mode"](policy, "analysis_worker"),
        web_search_enabled="analysis_worker" in web_roles,
        js_repl_node_path=policy.get("js_repl_node_path"),
        run_dir=job_dir,
        context_sections=[
            ("MANDATE JSON", mandate_payload),
            (
                "PHASE JSON",
                {
                    "round": "scenario_async",
                    "role": "analysis_worker",
                    "mission": "Run a bounded scenario lab over the provided market world, returning only the path tree, triggers, and decision-relevant implications.",
                },
            ),
            ("OPERATOR DIRECTIVE", Path(job_dir / "directive.md").read_text(encoding="utf-8")),
            ("SOURCE POLICY JSON", load_json(workspace_dir / "source_policy.json")),
            ("SCENARIO REQUEST JSON", load_json(workspace_dir / "scenario_request.json")),
            ("SCENARIO WORLD JSON", load_json(workspace_dir / "scenario_world.json")),
            ("ANALYSIS WORKSPACE JSON", {"workspace_dir": str(workspace_dir), "writable_scope": str(workspace_dir)}),
            ("ARTIFACT ACCESS JSON", artifact_access),
            ("CONTEXT DIGEST MARKDOWN", Path(job_dir / "context_digest.md").read_text(encoding="utf-8")),
            ("RESEARCH PACKET JSON", load_json(workspace_dir / "research_packet_view.json")),
            ("FORUM CONTEXT MARKDOWN", Path(workspace_dir / "forum_context.md").read_text(encoding="utf-8")),
            ("MEMORY DIGEST MARKDOWN", Path(job_dir / "memory_digest.md").read_text(encoding="utf-8")),
        ],
        prompt_limits=cycle["prompt_limits"](
            policy,
            int(program.prompting.get("operator_directive_chars", 6000)),
            "analysis_worker",
            mandate_program,
        ),
        timeout_sec=0
        if bool(program.research_jobs["disable_timeouts"])
        else cycle["role_timeout_sec"](policy, "analysis_worker", mandate_program),
        lease_root=lease_root,
        process_owner={"kind": "research_job", "key": job["job_key"]},
        heartbeat_sec=int(program.research_jobs["heartbeat_sec"]),
        heartbeat_callback=_job_heartbeat_callback(state_db, health_path, job["job_key"], health),
    )
    scenario_world = output.get("scenario_world") or load_json(workspace_dir / "scenario_world.json")
    events = scenario_events(output)
    report_md_path = workspace_dir / "scenario_report.md"
    write_text(report_md_path, render_scenario_report(output, scenario_world=scenario_world, events=events))
    events_path = workspace_dir / "events.jsonl"
    write_events_jsonl(events_path, events)
    write_json(workspace_dir / "state.json", {"generated_at_utc": utc_timestamp(), "event_count": len(events), "request_key": output.get("request_key")})
    workspace_manifest = build_workspace_manifest(workspace_dir)
    workspace_manifest_path = workspace_dir / "workspace_manifest.json"
    write_json(workspace_manifest_path, workspace_manifest)
    workspace_manifest_sha256 = hash_file(workspace_manifest_path)
    report_json_path = Path(meta["artifacts"]["output_path"])
    storage.record_analysis_report(
        run_id=source_run_id,
        mandate_key=job.get("mandate_key"),
        request_key=output["request_key"],
        request_title=output["request_title"],
        hypothesis_key=output.get("hypothesis_key"),
        request_kind="scenario_lab",
        context_key=output.get("context_key") or request.get("context_key"),
        status=output["status"],
        summary=output["summary"],
        methodology=output.get("methodology", []),
        key_findings=output.get("key_findings", []),
        follow_up_questions=output.get("follow_up_questions", []),
        cited_sources=output.get("cited_sources", []),
        created_artifacts=[
            *verify_created_artifacts(output, workspace_dir),
            {
                "relative_path": "events.jsonl",
                "artifact_kind": "json",
                "description": "Scenario event log",
                "path": str(events_path),
                "sha256": hash_file(events_path),
            },
        ],
        scenario_world=scenario_world,
        scenario_path_tree=output.get("scenario_path_tree", []),
        scenario_triggers=output.get("scenario_triggers", []),
        scenario_missing_observables=output.get("scenario_missing_observables", []),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        workspace_dir=workspace_dir,
        case_key=case_key,
        truth_anchor=job.get("truth_anchor"),
    )
    cycle["record_role_execution"](
        storage=storage,
        run_id=source_run_id,
        role_name="analysis_worker",
        metadata=meta,
        hypothesis_key=output.get("hypothesis_key"),
        workspace_dir=workspace_dir,
        workspace_manifest_path=workspace_manifest_path,
        workspace_manifest_sha256=workspace_manifest_sha256,
        case_key=case_key,
    )
    storage.add_forum_post(
        run_id=source_run_id,
        round_name="scenario_async",
        role="analysis_worker",
        post_type="analysis_report",
        hypothesis_key=output.get("hypothesis_key"),
        title=output["request_title"],
        body_markdown=output["summary"],
        confidence=None,
        novelty=None,
        urgency=float(request.get("priority", 1)),
        cited_sources=output.get("cited_sources", []),
        questions=output.get("scenario_missing_observables", []),
        case_key=case_key,
    )
    storage.complete_research_job(
        job_key=job["job_key"],
        summary=output["summary"],
        result_payload={**output, "scenario_world": scenario_world, "event_count": len(events)},
        cited_sources=output.get("cited_sources", []),
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        truth_anchor=job.get("truth_anchor"),
    )
    _record_job_event(
        storage,
        run_id=source_run_id,
        case_key=case_key,
        event_type="scenario_completed",
        title=f"Scenario lab completed: {output['request_title']}",
        body_markdown=output["summary"],
        payload={
            "job_key": job["job_key"],
            "request_key": output["request_key"],
            "trigger_count": len(output.get("scenario_triggers", [])),
            "path_count": len(output.get("scenario_path_tree", [])),
        },
    )
    if case_key:
        storage.nudge_case(case_key)
    if output.get("hypothesis_key"):
        storage.nudge_hypothesis(str(output["hypothesis_key"]))


def _alpha_lab_executable(program) -> Path:
    cfg = getattr(program, "research_jobs", {})
    raw = cfg.get("alpha_lab_executable")
    if raw:
        return program.resolve_path(str(raw))
    return current_alpha_lab_executable().resolve()


def _alpha_lab_config_path(program) -> Path:
    cfg = getattr(program, "research_jobs", {})
    raw = cfg.get("alpha_lab_config_path")
    if raw:
        return program.resolve_path(str(raw))
    return (program.root / "alpha-lab" / "config" / "alpha_lab.toml").resolve()


def _alpha_lab_runtime_root(program) -> Path:
    cfg = getattr(program, "research_jobs", {})
    raw = cfg.get("alpha_lab_runtime_root")
    if raw:
        return program.resolve_path(str(raw))
    return (program.root / "alpha-lab" / "service_runtime").resolve()


def _alpha_lab_venv_dir(program) -> Path:
    cfg = getattr(program, "research_jobs", {})
    raw = cfg.get("alpha_lab_venv_dir")
    if raw:
        return program.resolve_path(str(raw))
    return _alpha_lab_executable(program).resolve().parent.parent


def _alpha_lab_subprocess_env(program) -> Dict[str, str]:
    alpha_root = (program.root / "alpha-lab").resolve()
    config_path = _alpha_lab_config_path(program)
    runtime_root = _alpha_lab_runtime_root(program)
    env = dict(os.environ)
    env.setdefault("ALPHA_LAB_ROOT", str(alpha_root))
    env.setdefault("ALPHA_LAB_CONFIG", str(config_path))
    env.setdefault("ALPHA_LAB_RUNTIME_ROOT", str(runtime_root))
    env.setdefault("ALPHA_LAB_VENV_DIR", str(_alpha_lab_venv_dir(program)))
    env.setdefault("HF_HOME", str((runtime_root / "cache" / "huggingface").resolve()))
    env.setdefault("PIP_CACHE_DIR", str((runtime_root / "cache" / "pip").resolve()))
    env.setdefault("XDG_CACHE_HOME", str((runtime_root / "cache" / "xdg").resolve()))
    env.setdefault("JAX_PLATFORMS", "cpu")
    for path in (
        runtime_root,
        runtime_root / "runtime",
        runtime_root / "logs",
        runtime_root / "state",
        runtime_root / "published",
        runtime_root / "artifacts",
        runtime_root / "cache",
        Path(env["HF_HOME"]),
        Path(env["PIP_CACHE_DIR"]),
        Path(env["XDG_CACHE_HOME"]),
    ):
        ensure_dir(path)
    return env


def _run_lab_research_job(
    *,
    storage: Storage,
    program,
    job: Dict[str, Any],
    health: Dict[str, Any],
    state_db: Path,
    health_path: Path,
) -> None:
    import json
    import subprocess

    def _format_lab_item(item: Mapping[str, Any]) -> str:
        model_variant = str(item.get("model_variant") or "").strip()
        if model_variant:
            return model_variant
        parts: list[str] = []
        for value in (
            item.get("indicator_type"),
            item.get("timeframe"),
            item.get("approach_side"),
        ):
            text = str(value or "").strip()
            if text:
                parts.append(text)
        holding_hours = item.get("holding_hours")
        if holding_hours not in (None, ""):
            parts.append(f"{holding_hours}h")
        stop_distance_pct = item.get("stop_distance_pct")
        if stop_distance_pct not in (None, ""):
            parts.append(f"stop={stop_distance_pct}%")
        if parts:
            return " | ".join(parts)
        candidate_key = str(item.get("candidate_key") or "").strip()
        if candidate_key:
            return candidate_key
        return "candidate"

    def _format_ablation_question(item: Mapping[str, Any]) -> str:
        feature_profile = str(item.get("feature_profile") or "").strip()
        if feature_profile:
            return feature_profile
        dimension = str(item.get("dimension") or "").strip()
        value = item.get("value")
        if dimension and value not in (None, ""):
            return f"{dimension}={value}"
        summary = str(item.get("summary") or "").strip()
        if summary:
            return summary
        return "ablation"

    job_dir = Path(job["job_dir"]).resolve()
    request_wrapper = job.get("request") or {}
    request = dict(request_wrapper.get("request") or {})
    source_run_id = str(job["source_run_id"])
    case_key = job.get("source_case_key")
    request["source_job_key"] = job["job_key"]
    request_json_path = job_dir / "request.json"
    report_json_path = job_dir / "lab_research_report.json"
    report_md_path = job_dir / "lab_research_report.md"
    stdout_path = job_dir / "lab_research_worker.stdout.txt"
    stderr_path = job_dir / "lab_research_worker.stderr.txt"
    write_json(request_json_path, request)
    executable = _alpha_lab_executable(program)
    config_path = _alpha_lab_config_path(program)
    if not executable.exists():
        raise RuntimeError(f"alpha lab executable missing: {executable}")
    if not config_path.exists():
        raise RuntimeError(f"alpha lab config missing: {config_path}")
    cmd = [
        str(executable),
        "research-run",
        "--config",
        str(config_path),
        "--request-json",
        str(request_json_path),
        "--output-json",
        str(report_json_path),
    ]
    stdout_handle = stdout_path.open("w", encoding="utf-8")
    stderr_handle = stderr_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdout=stdout_handle,
        stderr=stderr_handle,
        text=True,
        env=_alpha_lab_subprocess_env(program),
        start_new_session=True,
    )
    lease_key = register_process_lease(
        lease_root=lease_root,
        owner_kind="research_job",
        owner_key=str(job["job_key"]),
        role_name="lab_research_worker",
        artifact_stem="lab_research_worker",
        pid=int(proc.pid),
        cmd=cmd,
        run_dir=job_dir,
    )
    heartbeat_process_lease(
        lease_root,
        lease_key,
        extra={
            "pid": int(proc.pid),
            "stdout_live_path": str(stdout_path),
            "stderr_live_path": str(stderr_path),
            "primary_output_path": str(stderr_path),
            "request_json_path": str(request_json_path),
            "report_json_path": str(report_json_path),
            "report_md_path": str(report_md_path),
        },
    )
    callback = _job_heartbeat_callback(state_db, health_path, job["job_key"], health)
    try:
        while True:
            return_code = proc.poll()
            if return_code is not None:
                break
            heartbeat_process_lease(
                lease_root,
                lease_key,
                extra={
                    "pid": int(proc.pid),
                    "stdout_live_path": str(stdout_path),
                    "stderr_live_path": str(stderr_path),
                    "primary_output_path": str(stderr_path),
                    "request_json_path": str(request_json_path),
                    "report_json_path": str(report_json_path),
                    "report_md_path": str(report_md_path),
                },
            )
            callback({"role_name": "lab_research_worker", "updated_at_utc": utc_timestamp()})
            time.sleep(max(5, int(program.research_jobs["heartbeat_sec"])))
        stdout_handle.flush()
        stderr_handle.flush()
        stdout_text = stdout_path.read_text(encoding="utf-8", errors="replace")
        stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            error_text = stderr_text.strip() or stdout_text.strip() or f"alpha lab exited with code {proc.returncode}"
            raise RuntimeError(error_text)
    finally:
        stdout_handle.close()
        stderr_handle.close()
        release_process_lease(lease_root, lease_key)
    output = load_json(report_json_path)
    summary = str(output.get("summary") or "")
    markdown_lines = [
        f"# Alpha Lab Research {output.get('research_key', job['job_key'])}",
        "",
        f"- Title: {job['title']}",
        f"- Summary: {summary}",
        "",
        "## Promotions",
    ]
    promotions = output.get("promotions", [])
    if not promotions:
        markdown_lines.append("- None.")
    for item in promotions[:8]:
        label = _format_lab_item(item)
        target_kind = str(item.get("target_kind") or item.get("status") or "candidate_family")
        horizon_hours = item.get("horizon_hours")
        horizon_label = f" {horizon_hours}h" if horizon_hours not in (None, "") else ""
        feature_profile = str(
            item.get("feature_profile") or item.get("reason") or item.get("drift_status") or "n/a"
        )
        markdown_lines.append(
            f"- {label} | {target_kind}{horizon_label} | "
            f"{feature_profile} | improvement={item.get('improvement_fraction')}"
        )
    markdown_lines.extend(["", "## Retirement Updates"])
    retirements = output.get("retirement_updates", [])
    if not retirements:
        markdown_lines.append("- None.")
    for item in retirements[:8]:
        label = _format_lab_item(item)
        status = str(item.get("status") or "unknown")
        markdown_lines.append(f"- {label} [{status}] streak={item.get('retirement_streak')}")
    write_text(report_md_path, "\n".join(markdown_lines) + "\n")
    storage.add_forum_post(
        run_id=source_run_id,
        round_name="lab_research_async",
        role="lab_research_worker",
        post_type="numeric_experiment",
        hypothesis_key=request.get("hypothesis_key"),
        title=job["title"],
        body_markdown=summary,
        confidence=None,
        novelty=None,
        urgency=float(request.get("priority", 1)),
        cited_sources=[],
        questions=[_format_ablation_question(item) for item in output.get("ablations", [])[:4]],
        case_key=case_key,
    )
    storage.complete_research_job(
        job_key=job["job_key"],
        summary=summary,
        result_payload=output,
        cited_sources=[],
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        truth_anchor=job.get("truth_anchor"),
    )
    _record_job_event(
        storage,
        run_id=source_run_id,
        case_key=case_key,
        event_type="lab_research_completed",
        title=f"Alpha lab research completed: {job['title']}",
        body_markdown=summary,
        payload={
            "job_key": job["job_key"],
            "research_key": output.get("research_key"),
            "promotion_count": len(promotions),
            "retirement_count": len(retirements),
        },
    )
    if case_key:
        storage.nudge_case(case_key)
    if request.get("hypothesis_key"):
        storage.nudge_hypothesis(str(request["hypothesis_key"]))


def research_job_daemon(program_path: Path, *, max_runtime_seconds: int | None = None) -> None:
    cycle = _cycle_api()
    program = _load_program_config(program_path)
    cfg = program.research_jobs
    if not bool(cfg.get("enabled", False)):
        return
    policy = cycle["load_policy"](program.resolve_path(program.prompting["policy_path"]))
    role_prompt_paths = program.role_prompt_map()
    schema_paths = program.schema_map()
    storage = Storage(cycle["state_db_path"](program))
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    health_path = program.resolve_path(cfg.get("health_path", "var/health/hl_confinia_research_jobs_health.json"))
    poll_sec = max(5, int(cfg.get("poll_sec", 20)))
    worker_id = f"research_job_daemon:{int(time.time())}"
    health: Dict[str, Any] = {
        "component": "confinia_research_jobs",
        "status": "ok",
        "state": "starting",
        "current_job_key": None,
        "current_stage": None,
        "job_counts": storage.load_research_job_counts(),
        "last_error": None,
        "last_progress_at_utc": None,
    }

    def flush() -> None:
        payload = {k: v for k, v in health.items() if k != "health_path"}
        payload["updated_at_utc"] = utc_timestamp()
        write_json(health_path, payload)

    previous_handlers: Dict[int, Any] = {}

    def handle_shutdown(signum: int, _frame: Any) -> None:
        name = signal.Signals(signum).name
        raise DaemonShutdownRequested(f"research job daemon interrupted by {name}")

    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.signal(signum, handle_shutdown)
        reset_count = storage.reset_running_research_jobs("research job daemon restarted before completion")
        reaped = reap_orphaned_process_leases(
            lease_root,
            active_run_ids=storage.load_active_run_ids(),
            active_job_keys=[],
            owner_kinds=("research_job",),
        )
        if reset_count or reaped:
            _record_job_event(
                storage,
                run_id=None,
                case_key=None,
                event_type="research_job_reconciled",
                title="Reconciled async research jobs on startup",
                body_markdown=f"reset_jobs={reset_count} reaped_processes={len(reaped)}",
                payload={"reset_jobs": reset_count, "reaped_processes": reaped},
            )
        flush()
        started = time.monotonic()
        try:
            while True:
                elapsed = time.monotonic() - started
                if max_runtime_seconds is not None and elapsed >= max_runtime_seconds:
                    break
                health["state"] = "polling"
                health["job_counts"] = storage.load_research_job_counts()
                flush()
                reap_orphaned_process_leases(
                    lease_root,
                    active_run_ids=storage.load_active_run_ids(),
                    active_job_keys=storage.load_active_research_job_keys(),
                    owner_kinds=("research_job",),
                )
                job = storage.claim_next_research_job(worker_id=worker_id)
                if job is None:
                    health["state"] = "idle"
                    health["current_job_key"] = None
                    health["current_stage"] = None
                    health["job_counts"] = storage.load_research_job_counts()
                    if int(health["job_counts"].get("queued", 0)) <= 0 and int(health["job_counts"].get("running", 0)) <= 0:
                        health["status"] = "ok"
                        health["last_error"] = None
                        health["last_progress_at_utc"] = utc_timestamp()
                    flush()
                    sleep_budget = poll_sec
                    if max_runtime_seconds is not None:
                        sleep_budget = min(poll_sec, max(0.0, max_runtime_seconds - elapsed))
                    if sleep_budget <= 0:
                        break
                    time.sleep(sleep_budget)
                    continue
                health["state"] = "running"
                health["current_job_key"] = job["job_key"]
                health["current_stage"] = f"running:{job['role_name']}"
                health["job_counts"] = storage.load_research_job_counts()
                health["last_progress_at_utc"] = utc_timestamp()
                flush()
                _record_job_event(
                    storage,
                    run_id=job.get("source_run_id"),
                    case_key=job.get("source_case_key"),
                    event_type="research_job_started",
                    title=f"Async research job started: {job['title']}",
                    body_markdown=job["objective"],
                    payload={"job_key": job["job_key"], "job_kind": job["job_kind"], "role_name": job["role_name"]},
                )
                try:
                    if job["job_kind"] == "external_research":
                        _run_external_research_job(
                            storage=storage,
                            program=program,
                            policy=policy,
                            role_prompt_paths=role_prompt_paths,
                            schema_paths=schema_paths,
                            job=job,
                            lease_root=lease_root,
                            health=health,
                            state_db=cycle["state_db_path"](program),
                            health_path=health_path,
                        )
                    elif job["job_kind"] == "analysis":
                        _run_analysis_job(
                            storage=storage,
                            program=program,
                            policy=policy,
                            role_prompt_paths=role_prompt_paths,
                            schema_paths=schema_paths,
                            job=job,
                            lease_root=lease_root,
                            health=health,
                            state_db=cycle["state_db_path"](program),
                            health_path=health_path,
                        )
                    elif job["job_kind"] == "scenario_lab":
                        _run_scenario_job(
                            storage=storage,
                            program=program,
                            policy=policy,
                            role_prompt_paths=role_prompt_paths,
                            schema_paths=schema_paths,
                            job=job,
                            lease_root=lease_root,
                            health=health,
                            state_db=cycle["state_db_path"](program),
                            health_path=health_path,
                        )
                    elif job["job_kind"] == "lab_research":
                        _run_lab_research_job(
                            storage=storage,
                            program=program,
                            job=job,
                            health=health,
                            state_db=cycle["state_db_path"](program),
                            health_path=health_path,
                        )
                    else:
                        raise RuntimeError(f"unsupported research job kind: {job['job_kind']}")
                except DaemonShutdownRequested as exc:
                    reset_count = storage.reset_running_research_jobs(str(exc))
                    reaped = reap_orphaned_process_leases(
                        lease_root,
                        active_run_ids=storage.load_active_run_ids(),
                        active_job_keys=[],
                        owner_kinds=("research_job",),
                    )
                    _record_job_event(
                        storage,
                        run_id=job.get("source_run_id"),
                        case_key=job.get("source_case_key"),
                        event_type="research_job_reconciled",
                        title="Async research daemon interrupted cleanly",
                        body_markdown=str(exc),
                        payload={
                            "job_key": job["job_key"],
                            "reset_jobs": reset_count,
                            "reaped_processes": reaped,
                        },
                        severity="warning",
                    )
                    health["status"] = "ok"
                    health["last_error"] = None
                    break
                except Exception as exc:  # noqa: BLE001
                    storage.fail_research_job(job["job_key"], str(exc), truth_anchor=job.get("truth_anchor"))
                    _record_job_event(
                        storage,
                        run_id=job.get("source_run_id"),
                        case_key=job.get("source_case_key"),
                        event_type="research_job_failed",
                        title=f"Async research job failed: {job['title']}",
                        body_markdown=str(exc),
                        payload={"job_key": job["job_key"], "job_kind": job["job_kind"], "role_name": job["role_name"]},
                        severity="elevated",
                    )
                    health["status"] = "degraded"
                    health["last_error"] = str(exc)
                else:
                    health["status"] = "ok"
                    health["last_error"] = None
                finally:
                    health["current_job_key"] = None
                    health["current_stage"] = None
                    health["state"] = "idle"
                    health["job_counts"] = storage.load_research_job_counts()
                    health["last_progress_at_utc"] = utc_timestamp()
                    flush()
                    source_run_id = str(job.get("source_run_id") or "").strip()
                    if source_run_id:
                        try:
                            reconcile_run_after_async(
                                runtime_program_path=program_path,
                                run_id=source_run_id,
                            )
                        except Exception:
                            pass
        except DaemonShutdownRequested as exc:
            health["state"] = "stopping"
            health["last_error"] = None
            health["job_counts"] = storage.load_research_job_counts()
            health["last_progress_at_utc"] = utc_timestamp()
            flush()
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
        storage.close()
