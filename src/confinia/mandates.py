from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .config import load_program
from .desk import artifact_root, cycle, state_db_path
from .mandate_program import MandateProgram, load_mandate_program
from .process_leases import load_process_leases
from .storage import Storage
from .util import load_json, stable_key, utc_timestamp

_CANONICAL_RUN_ARTIFACTS = {
    "chief_json_path": "chief_strategist.json",
    "brief_md_path": "brief.md",
    "process_report_json_path": "process_report.json",
    "process_report_md_path": "process_report.md",
    "mandate_evaluation_json_path": "mandate_evaluation.json",
    "run_manifest_json_path": "run_manifest.json",
}


def _default_mandate_program_path(program) -> Path:
    path = program.default_mandate_program_path()
    if path is None:
        raise RuntimeError("runtime config missing prompting.default_mandate_program_path")
    return path


def create_mandate(
    *,
    runtime_program_path: Path,
    mandate_program_path: Path,
    requested_by: str | None = None,
) -> Dict[str, Any]:
    program = load_program(runtime_program_path)
    mandate_program = load_mandate_program(mandate_program_path)
    storage = Storage(state_db_path(program))
    try:
        return storage.create_mandate(
            mandate_key=mandate_program.mandate_key,
            program_path=mandate_program.path,
            program_sha256=mandate_program.sha256,
            program_kind=mandate_program.program_kind,
            title=mandate_program.title,
            objective=mandate_program.objective,
            request_payload=mandate_program.request_payload(),
            source_case_keys=mandate_program.source_case_keys,
            source_hypothesis_keys=mandate_program.source_hypothesis_keys,
            requested_by=requested_by,
            status="queued",
        )
    finally:
        storage.close()


def list_mandates(runtime_program_path: Path, *, statuses: List[str] | None = None, limit: int = 32) -> List[Dict[str, Any]]:
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        return storage.list_mandates(statuses=statuses, limit=limit)
    finally:
        storage.close()


def run_mandate(
    *,
    runtime_program_path: Path,
    data_sources_path: Path,
    mandate_program_path: Path | None = None,
    directive_override: str | None = None,
    run_id_prefix: str = "mandate",
    force: bool = False,
    mandate_key: str | None = None,
    requested_by: str | None = None,
    progress_hook=None,
) -> Path:
    program = load_program(runtime_program_path)
    mandate_path = mandate_program_path or _default_mandate_program_path(program)
    mandate_program = load_mandate_program(mandate_path)
    target_mandate_key = mandate_key or stable_key(
        mandate_program.program_kind,
        mandate_program.title,
        utc_timestamp(),
        max_slug_len=48,
    )
    storage = Storage(state_db_path(program))
    try:
        storage.create_mandate(
            mandate_key=target_mandate_key,
            program_path=mandate_program.path,
            program_sha256=mandate_program.sha256,
            program_kind=mandate_program.program_kind,
            title=mandate_program.title,
            objective=mandate_program.objective,
            request_payload=mandate_program.request_payload(),
            source_case_keys=mandate_program.source_case_keys,
            source_hypothesis_keys=mandate_program.source_hypothesis_keys,
            requested_by=requested_by,
            status="running",
        )
    finally:
        storage.close()
    try:
        run_dir = cycle(
            runtime_program_path,
            data_sources_path,
            directive_override,
            run_id_prefix,
            force=force,
            progress_hook=progress_hook,
            mandate_program=mandate_program,
            mandate_key=target_mandate_key,
        )
    except Exception as exc:
        storage = Storage(state_db_path(program))
        try:
            storage.update_mandate_status(target_mandate_key, status="blocked", summary=str(exc), completed=False)
        finally:
            storage.close()
        raise
    storage = Storage(state_db_path(program))
    try:
        run_row = storage.load_run(run_dir.name)
        decision = str(run_row["chief_decision"]) if run_row and run_row.get("chief_decision") is not None else None
        run_id = str(run_row["run_id"]) if run_row and run_row.get("run_id") else run_dir.name
        resolved_run_dir = Path(str(run_row["run_dir"])).resolve() if run_row and run_row.get("run_dir") else run_dir
        evaluation = _load_mandate_evaluation(run_dir)
        completion_state = str(
            evaluation.get("completion_state")
            or ("completed" if run_row and str(run_row.get("status") or "") in {"completed", "sleep"} else "blocked")
        )
        summary = str(
            evaluation.get("executive_summary")
            or evaluation.get("summary")
            or (run_row.get("summary") if run_row else None)
            or mandate_program.objective
        )
        storage.update_mandate_status(
            target_mandate_key,
            status=completion_state,
            summary=summary,
            completed=completion_state == "completed",
        )
        if run_id is not None:
            storage.record_mandate_run(
                mandate_key=target_mandate_key,
                run_id=run_id,
                status=completion_state,
                decision=decision,
                summary=summary,
            )
    finally:
        storage.close()
    return resolved_run_dir


def resume_mandate(
    *,
    runtime_program_path: Path,
    data_sources_path: Path,
    mandate_key: str,
    directive_override: str | None = None,
    run_id_prefix: str = "mandate",
    force: bool = False,
    progress_hook=None,
) -> Path:
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        mandate = storage.load_mandate(mandate_key)
    finally:
        storage.close()
    if mandate is None:
        raise RuntimeError(f"unknown mandate: {mandate_key}")
    program_path = Path(str(mandate["program_path"])).resolve()
    return run_mandate(
        runtime_program_path=runtime_program_path,
        data_sources_path=data_sources_path,
        mandate_program_path=program_path,
        directive_override=directive_override,
        run_id_prefix=run_id_prefix,
        force=force,
        mandate_key=mandate_key,
        requested_by=mandate.get("requested_by"),
        progress_hook=progress_hook,
    )


def mandate_site_summary(runtime_program_path: Path) -> Dict[str, Any]:
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        mandates = storage.list_mandates(limit=12)
    finally:
        storage.close()
    return {
        "artifact_root": str(artifact_root(program)),
        "mandates": mandates,
    }


def canonical_run_artifacts(run_dir: Path) -> Dict[str, str | None]:
    resolved_run_dir = Path(run_dir).resolve()
    artifacts: Dict[str, str | None] = {}
    for key, relative_path in _CANONICAL_RUN_ARTIFACTS.items():
        path = resolved_run_dir / relative_path
        artifacts[key] = str(path) if path.exists() else None
    return artifacts


def load_run_status(
    *,
    runtime_program_path: Path,
    run_id: str,
) -> Dict[str, Any]:
    token = str(run_id or "").strip()
    if not token:
        raise RuntimeError("run_id is required")
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        run_row = storage.load_run(token)
        if run_row is None:
            raise RuntimeError(f"unknown run: {token}")
        case_reports = storage.load_run_case_reports(token)
        events = storage.load_run_events(token)
    finally:
        storage.close()

    raw_run_dir = str(run_row.get("run_dir") or "").strip()
    run_dir = Path(raw_run_dir).resolve() if raw_run_dir else (artifact_root(program) / token).resolve()
    artifacts = canonical_run_artifacts(run_dir)
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    live_roles = [
        {
            "role_name": str(lease.get("role_name") or ""),
            "artifact_stem": str(lease.get("artifact_stem") or ""),
            "heartbeat_at_utc": lease.get("heartbeat_at_utc"),
            "started_at_utc": lease.get("started_at_utc"),
            "pid": int(lease.get("pid") or 0) if str(lease.get("pid") or "").strip() else None,
        }
        for lease in load_process_leases(lease_root)
        if str(lease.get("owner_kind") or "") == "run" and str(lease.get("owner_key") or "") == token
    ]
    live_roles.sort(
        key=lambda row: (
            str(row.get("heartbeat_at_utc") or ""),
            str(row.get("started_at_utc") or ""),
            str(row.get("role_name") or ""),
        ),
        reverse=True,
    )
    latest_event = events[-1] if events else None
    case_report_paths: List[str] = []
    primary_case_report_path: str | None = None
    for row in case_reports:
        report_md = str(row.get("report_md_path") or "").strip()
        if not report_md:
            continue
        report_path = Path(report_md).resolve()
        if not report_path.exists():
            continue
        report_text = str(report_path)
        case_report_paths.append(report_text)
        if primary_case_report_path is None:
            primary_case_report_path = report_text
    if primary_case_report_path is None and run_dir.exists():
        discovered = sorted(str(path.resolve()) for path in run_dir.glob("cases/*/case_report.md"))
        if discovered:
            case_report_paths = discovered
            primary_case_report_path = discovered[0]

    return {
        "run_id": token,
        "mandate_key": run_row.get("mandate_key"),
        "status": run_row.get("status"),
        "started_at_utc": run_row.get("started_at_utc"),
        "completed_at_utc": run_row.get("completed_at_utc"),
        "chief_decision": run_row.get("chief_decision"),
        "recommended_sleep_seconds": run_row.get("recommended_sleep_seconds"),
        "summary": run_row.get("summary"),
        "run_dir": str(run_dir),
        "active": str(run_row.get("status") or "") in {"starting", "running"},
        "live_roles": live_roles,
        "current_role_name": live_roles[0]["role_name"] if live_roles else None,
        "current_role_artifact_stem": live_roles[0]["artifact_stem"] if live_roles else None,
        "current_role_heartbeat_at_utc": live_roles[0]["heartbeat_at_utc"] if live_roles else None,
        "latest_event": latest_event,
        "artifacts": artifacts,
        "case_report_count": len(case_report_paths),
        "primary_case_report_path": primary_case_report_path,
        "case_report_paths": case_report_paths,
    }


def load_run_roles(
    *,
    runtime_program_path: Path,
    run_id: str,
    limit: int = 32,
) -> Dict[str, Any]:
    token = str(run_id or "").strip()
    if not token:
        raise RuntimeError("run_id is required")
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        run_row = storage.load_run(token)
        if run_row is None:
            raise RuntimeError(f"unknown run: {token}")
        executions = storage.load_run_role_executions(token)
    finally:
        storage.close()

    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    live_roles = [
        {
            "role_name": str(lease.get("role_name") or ""),
            "artifact_stem": str(lease.get("artifact_stem") or ""),
            "heartbeat_at_utc": lease.get("heartbeat_at_utc"),
            "started_at_utc": lease.get("started_at_utc"),
            "pid": int(lease.get("pid") or 0) if str(lease.get("pid") or "").strip() else None,
            "command": list(lease.get("command") or []),
            "lease_key": str(lease.get("lease_key") or ""),
        }
        for lease in load_process_leases(lease_root)
        if str(lease.get("owner_kind") or "") == "run" and str(lease.get("owner_key") or "") == token
    ]
    live_roles.sort(
        key=lambda row: (
            str(row.get("heartbeat_at_utc") or ""),
            str(row.get("started_at_utc") or ""),
            str(row.get("role_name") or ""),
        ),
        reverse=True,
    )

    executed_roles = [
        {
            "role_name": str(row.get("role_name") or ""),
            "case_key": row.get("case_key"),
            "artifact_stem": str(row.get("artifact_stem") or ""),
            "created_at_utc": row.get("created_at_utc"),
            "duration_sec": float(row.get("duration_sec") or 0.0),
            "model": row.get("model"),
            "reasoning_effort": row.get("reasoning_effort"),
            "runtime_profile": row.get("runtime_profile"),
            "command_count": int(row.get("command_count") or 0),
            "web_search_count": int(row.get("web_search_count") or 0),
            "thread_id": row.get("thread_id"),
            "output_path": row.get("output_path"),
        }
        for row in executions
    ]
    total_executed = len(executed_roles)
    if limit > 0 and total_executed > limit:
        executed_roles = executed_roles[-limit:]
    unique_role_names: List[str] = []
    seen_roles: set[str] = set()
    for row in executions:
        role_name = str(row.get("role_name") or "").strip()
        if role_name and role_name not in seen_roles:
            seen_roles.add(role_name)
            unique_role_names.append(role_name)
    return {
        "run_id": token,
        "mandate_key": run_row.get("mandate_key"),
        "status": run_row.get("status"),
        "started_at_utc": run_row.get("started_at_utc"),
        "completed_at_utc": run_row.get("completed_at_utc"),
        "current_role_name": live_roles[0]["role_name"] if live_roles else None,
        "live_roles": live_roles,
        "live_role_count": len(live_roles),
        "executed_roles": executed_roles,
        "executed_role_count": total_executed,
        "returned_role_count": len(executed_roles),
        "unique_role_names": unique_role_names,
        "unique_role_count": len(unique_role_names),
    }


def _load_mandate_evaluation(run_dir: Path | None) -> Dict[str, Any]:
    if run_dir is None:
        return {}
    path = run_dir / "mandate_evaluation.json"
    if not path.exists():
        return {}
    payload = load_json(path)
    return payload if isinstance(payload, dict) else {}
