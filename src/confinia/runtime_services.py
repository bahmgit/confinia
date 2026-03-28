from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .agent_runtime import runtime_health
from .config import load_data_sources, load_program
from .cycle import state_db_path
from .db import connect_read_only
from .guardian import _service_health
from .positions import fetch_position_backend
from .providers import normalize_data_provider
from .process_leases import load_process_leases
from .service_manager import default_managed_service, service_manager_identity
from .storage import Storage
from .util import excerpt, utc_timestamp

_LAUNCHD_PID_RE = re.compile(r"\bpid\s*=\s*(\d+)")
_PGREP_RESEARCH_JOB_PATTERNS = (
    "confinia.cli service-process research-jobs --program",
)


def _parse_utc_timestamp(value: str | None) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def stale_active_runs(
    runtime_program_path: Path,
    *,
    stale_after_sec: int = 180,
) -> List[Dict[str, Any]]:
    program = load_program(runtime_program_path)
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    now = time.time()
    lease_owner_keys = {
        str(item.get("owner_key") or "")
        for item in load_process_leases(lease_root)
        if str(item.get("owner_kind") or "") == "run"
    }
    storage = Storage(state_db_path(program))
    try:
        rows = storage.load_active_runs()
    finally:
        storage.close()
    stale: List[Dict[str, Any]] = []
    for row in rows:
        run_id = str(row.get("run_id") or "").strip()
        if not run_id or run_id in lease_owner_keys:
            continue
        started_ts = _parse_utc_timestamp(row.get("started_at_utc"))
        age_sec = max(0.0, now - started_ts) if started_ts is not None else float(stale_after_sec)
        run_dir = Path(str(row.get("run_dir") or "")).resolve() if row.get("run_dir") else None
        artifact_age_sec = age_sec
        if run_dir is not None and run_dir.exists():
            artifact_age_sec = max(0.0, now - run_dir.stat().st_mtime)
        if age_sec < float(stale_after_sec) or artifact_age_sec < float(stale_after_sec):
            continue
        stale.append(
            {
                "run_id": run_id,
                "mandate_key": row.get("mandate_key"),
                "status": row.get("status"),
                "started_at_utc": row.get("started_at_utc"),
                "run_dir": str(run_dir) if run_dir is not None else None,
                "age_sec": round(age_sec, 1),
                "artifact_age_sec": round(artifact_age_sec, 1),
                "issue": "active_run_without_live_role_leases",
            }
        )
    return stale


def live_run_snapshots(runtime_program_path: Path) -> List[Dict[str, Any]]:
    program = load_program(runtime_program_path)
    lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
    storage = Storage(state_db_path(program))
    try:
        rows = storage.load_active_runs()
    finally:
        storage.close()
    run_rows = {str(row.get("run_id") or ""): row for row in rows if str(row.get("run_id") or "").strip()}
    live: Dict[str, List[Dict[str, Any]]] = {}
    for lease in load_process_leases(lease_root):
        if str(lease.get("owner_kind") or "") != "run":
            continue
        run_id = str(lease.get("owner_key") or "").strip()
        if run_id not in run_rows:
            continue
        live.setdefault(run_id, []).append(lease)
    snapshots: List[Dict[str, Any]] = []
    for run_id, leases in live.items():
        leases.sort(
            key=lambda row: (
                str(row.get("heartbeat_at_utc") or ""),
                str(row.get("started_at_utc") or ""),
                str(row.get("role_name") or ""),
            ),
            reverse=True,
        )
        current = leases[0]
        row = run_rows[run_id]
        snapshots.append(
            {
                "run_id": run_id,
                "mandate_key": row.get("mandate_key"),
                "status": row.get("status"),
                "started_at_utc": row.get("started_at_utc"),
                "run_dir": row.get("run_dir"),
                "current_role_name": current.get("role_name"),
                "current_role_artifact_stem": current.get("artifact_stem"),
                "current_role_heartbeat_at_utc": current.get("heartbeat_at_utc"),
                "active_role_count": len(leases),
            }
        )
    snapshots.sort(
        key=lambda row: (
            str(row.get("current_role_heartbeat_at_utc") or ""),
            str(row.get("started_at_utc") or ""),
            str(row.get("run_id") or ""),
        ),
        reverse=True,
    )
    return snapshots


def repair_stale_active_runs(
    runtime_program_path: Path,
    *,
    stale_after_sec: int = 180,
) -> List[Dict[str, Any]]:
    stale = stale_active_runs(runtime_program_path, stale_after_sec=stale_after_sec)
    if not stale:
        return []
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        for row in stale:
            run_id = str(row.get("run_id") or "")
            if not run_id:
                continue
            summary = "stale active run without live role leases"
            storage.record_run_failure(run_id, summary)
            mandate_key = str(row.get("mandate_key") or "").strip()
            if mandate_key:
                storage.update_mandate_status(mandate_key, status="blocked", summary=summary, completed=False)
            storage.record_event(
                run_id=run_id,
                event_type="stale_run_repaired",
                severity="elevated",
                title="Repaired stale active run",
                body_markdown=summary,
                payload=row,
            )
    finally:
        storage.close()
    return stale


def _launchd_snapshot(label: str, *, domain: str | None = None) -> Dict[str, Any]:
    token = str(label or "").strip()
    if not token:
        return {"loaded": False, "pid": None, "issue": "missing_label"}
    launchd_domain = str(domain or f"gui/{os.getuid()}").strip()
    target = f"{launchd_domain}/{token}"
    proc = subprocess.run(
        ["launchctl", "print", target],
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        return {"loaded": False, "pid": None, "issue": excerpt(output.strip() or "launchctl print failed", 240)}
    match = _LAUNCHD_PID_RE.search(output)
    return {
        "loaded": True,
        "active": True,
        "pid": int(match.group(1)) if match else None,
        "issue": None,
    }


def _systemd_snapshot(unit_name: str) -> Dict[str, Any]:
    token = str(unit_name or "").strip()
    if not token:
        return {"loaded": False, "active": False, "pid": None, "issue": "missing_unit"}
    proc = subprocess.run(
        ["systemctl", "--user", "show", token, "--property=LoadState,ActiveState,SubState,MainPID", "--no-page"],
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        return {"loaded": False, "active": False, "pid": None, "issue": excerpt(output.strip() or "systemctl show failed", 240)}
    state: Dict[str, str] = {}
    for raw_line in (proc.stdout or "").splitlines():
        key, sep, value = raw_line.partition("=")
        if not sep:
            continue
        state[key.strip()] = value.strip()
    loaded = state.get("LoadState") == "loaded"
    active = state.get("ActiveState") == "active"
    pid = int(state["MainPID"]) if str(state.get("MainPID") or "").isdigit() and int(state["MainPID"]) > 0 else None
    issue = None if loaded else (state.get("LoadState") or "unloaded")
    if loaded and not active:
        issue = state.get("SubState") or state.get("ActiveState") or "inactive"
    return {
        "loaded": loaded,
        "active": active,
        "pid": pid,
        "issue": issue,
        "load_state": state.get("LoadState"),
        "active_state": state.get("ActiveState"),
        "sub_state": state.get("SubState"),
    }


def _service_manager_snapshot(service: Dict[str, Any]) -> Dict[str, Any]:
    if not any(str(service.get(key) or "").strip() for key in ("service_manager", "service_label", "launchd_label", "systemd_unit")):
        return {
            "loaded": None,
            "active": None,
            "pid": None,
            "issue": None,
            "manager": None,
            "label": None,
            "unit": None,
        }
    identity = service_manager_identity(service)
    if identity["manager"] == "launchd":
        snapshot = _launchd_snapshot(identity["label"], domain=str(service.get("launchd_domain") or f"gui/{os.getuid()}"))
    elif identity["manager"] == "systemd-user":
        snapshot = _systemd_snapshot(identity["unit"])
    else:
        snapshot = {
            "loaded": None,
            "active": None,
            "pid": None,
            "issue": "manual_backend",
        }
    return {
        **snapshot,
        "manager": identity["manager"],
        "label": identity["label"],
        "unit": identity["unit"],
    }


def _manual_research_worker_running(program_path: Path) -> bool:
    for prefix in _PGREP_RESEARCH_JOB_PATTERNS:
        proc = subprocess.run(
            ["pgrep", "-f", f"{prefix} {program_path}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return True
    return False


def guardian_service_snapshot(program, *, include_queue: bool = False) -> Dict[str, Any]:
    services = []
    if not bool(program.guardian.get("enabled", True)):
        return {
            "generated_at_utc": utc_timestamp(),
            "services": [],
            "agent_runtime": runtime_health(program),
        }
    for raw in list(program.guardian.get("services", []) or []):
        service = dict(raw)
        if service.get("enabled") is False:
            continue
        managed_service = default_managed_service(program, service)
        managed = any(str(managed_service.get(key) or "").strip() for key in ("service_manager", "service_label", "launchd_label", "systemd_unit"))
        identity = service_manager_identity(managed_service) if managed else {"manager": None, "label": None, "unit": None}
        name = str(service.get("name") or identity["label"] or "service").strip()
        ok, payload, issue = _service_health(service, root=program.root)
        service_runtime = _service_manager_snapshot(managed_service)
        services.append(
            {
                "name": name,
                "ok": ok,
                "issue": None if ok else issue,
                "health": payload,
                "manager": identity["manager"],
                "service_runtime": service_runtime,
                "launchd": service_runtime if identity["manager"] == "launchd" else {"loaded": None, "active": None, "pid": None, "issue": None},
                "allow_restart": bool(service.get("allow_restart", True)),
            }
        )
    payload: Dict[str, Any] = {
        "generated_at_utc": utc_timestamp(),
        "services": services,
        "agent_runtime": runtime_health(program),
    }
    if include_queue:
        storage = Storage(state_db_path(program))
        try:
            payload["research_jobs"] = {
                "counts": storage.load_research_job_counts(),
                "active": storage.load_recent_research_jobs(limit=8, statuses=["queued", "running"]),
            }
        finally:
            storage.close()
    return payload


def research_worker_status(program, *, runtime_program_path: Path | None = None) -> Dict[str, Any]:
    target_name = "confinia_research_jobs"
    snapshot = guardian_service_snapshot(program, include_queue=True)
    service_row = next((row for row in snapshot["services"] if row["name"] == target_name), None)
    runtime_path = Path(runtime_program_path).resolve() if runtime_program_path is not None else None
    service_runtime = ((service_row or {}).get("service_runtime") or {})
    service_ready = bool(
        service_row
        and service_row.get("ok")
        and (
            service_runtime.get("active") is True
            or service_runtime.get("loaded") is True
        )
    )
    manual = _manual_research_worker_running(runtime_path) if runtime_path is not None and not service_ready else False
    return {
        "generated_at_utc": snapshot["generated_at_utc"],
        "service": service_row,
        "manual_worker_running": manual,
        "queue": snapshot.get("research_jobs", {}),
        "ready": bool(
            service_ready
            or manual
        ),
    }


def _resolve_source_path(root: Path, raw_path: str) -> Path:
    path = Path(str(raw_path).strip()).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (root / path).resolve()


def _probe_json_file(path: Path) -> tuple[bool, str | None]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return False, excerpt(str(exc).strip() or "invalid_json", 240)
    if not isinstance(payload, dict):
        return False, "payload_not_object"
    return True, None


def _probe_read_only_source(name: str, source_cfg: Dict[str, Any], *, root: Path) -> Dict[str, Any]:
    provider = normalize_data_provider(name, source_cfg)
    required = bool(source_cfg.get("required", False) or name in {"market_core", "market_indicator"})
    enabled = bool(source_cfg.get("enabled", True))
    row = {
        "name": name,
        "provider": provider,
        "required": required,
    }
    if not enabled:
        return {**row, "ok": True, "status": "disabled", "issue": None}
    if provider.startswith("postgres_"):
        token = str(source_cfg.get("dsn_secret_ref") or source_cfg.get("dsn_env") or "").strip()
        if not token:
            return {**row, "ok": False, "status": "missing_config", "issue": "missing_dsn_reference"}
        try:
            conn = connect_read_only(source_cfg)
        except Exception as exc:  # noqa: BLE001
            return {**row, "ok": False, "status": "unavailable", "issue": excerpt(str(exc).strip() or "connect_failed", 240)}
        try:
            return {**row, "ok": True, "status": "ready", "issue": None}
        finally:
            conn.close()
    path_key = "snapshot_json_path"
    raw_path = str(source_cfg.get(path_key) or "").strip()
    if not raw_path:
        return {**row, "ok": False, "status": "missing_config", "issue": f"missing_{path_key}"}
    path = _resolve_source_path(root, raw_path)
    if not path.exists():
        return {**row, "ok": False, "status": "missing", "issue": str(path)}
    ok, issue = _probe_json_file(path)
    return {**row, "ok": ok, "status": "ready" if ok else "invalid", "issue": issue}


def _probe_alpha_lab_source(data_sources) -> Dict[str, Any]:
    cfg = dict(data_sources.alpha_lab)
    required = bool(cfg.get("required", False))
    enabled = bool(cfg.get("enabled", True))
    row = {"name": "alpha_lab", "provider": normalize_data_provider("alpha_lab", cfg), "required": required}
    if not enabled:
        return {**row, "ok": True, "status": "disabled", "issue": None}
    latest_raw = str(cfg.get("latest_json_path") or "").strip()
    if not latest_raw:
        return {**row, "ok": False, "status": "missing_config", "issue": "missing_latest_json_path"}
    latest_path = _resolve_source_path(data_sources.root, latest_raw)
    if not latest_path.exists():
        return {**row, "ok": False, "status": "missing", "issue": str(latest_path)}
    ok, issue = _probe_json_file(latest_path)
    if not ok:
        return {**row, "ok": False, "status": "invalid", "issue": issue}
    health_raw = str(cfg.get("health_json_path") or "").strip()
    if health_raw:
        health_path = _resolve_source_path(data_sources.root, health_raw)
        if not health_path.exists():
            return {**row, "ok": False, "status": "missing", "issue": str(health_path)}
        health_ok, health_issue = _probe_json_file(health_path)
        if not health_ok:
            return {**row, "ok": False, "status": "invalid", "issue": health_issue}
    return {**row, "ok": True, "status": "ready", "issue": None}


def _probe_position_source(data_sources) -> Dict[str, Any]:
    cfg = dict(data_sources.position_backend)
    provider = normalize_data_provider("position_backend", cfg)
    required = bool(cfg.get("required", False))
    enabled = bool(cfg.get("enabled", True))
    row = {"name": "position_backend", "provider": provider, "required": required}
    if not enabled:
        return {**row, "ok": True, "status": "disabled", "issue": None}
    payload = fetch_position_backend(cfg, root=data_sources.root)
    if payload.get("available"):
        return {**row, "ok": True, "status": "ready", "issue": None}
    issues = "; ".join(str(item) for item in list(payload.get("issues") or []) if str(item).strip()) or "unavailable"
    return {**row, "ok": False, "status": "unavailable", "issue": excerpt(issues, 240)}


def data_source_probe_snapshot(program) -> List[Dict[str, Any]]:
    raw_path = str((program.notifier or {}).get("data_sources_path") or "ops/confinia/config/data_sources.toml")
    data_sources_path = Path(raw_path)
    if not data_sources_path.is_absolute():
        data_sources_path = program.resolve_path(raw_path)
    try:
        data_sources = load_data_sources(data_sources_path)
    except Exception as exc:  # noqa: BLE001
        return [{"name": "data_sources", "ok": False, "issue": excerpt(str(exc).strip() or "load_failed", 240)}]
    probes = [
        _probe_read_only_source("market_core", data_sources.market_core, root=data_sources.root),
        _probe_read_only_source("market_indicator", data_sources.market_indicator, root=data_sources.root),
    ]
    probes.append(_probe_read_only_source("macro", data_sources.macro, root=data_sources.root))
    probes.append(_probe_read_only_source("options", data_sources.options, root=data_sources.root))
    probes.append(_probe_alpha_lab_source(data_sources))
    probes.append(_probe_position_source(data_sources))
    return probes


def ensure_research_worker(
    *,
    runtime_program_path: Path,
    require_queue: bool = True,
    reason_run_id: str | None = None,
) -> Dict[str, Any]:
    program = load_program(runtime_program_path)
    status = research_worker_status(program, runtime_program_path=runtime_program_path)
    counts = ((status.get("queue") or {}).get("counts") or {})
    queued = int(counts.get("queued") or 0)
    running = int(counts.get("running") or 0)
    if require_queue and queued <= 0 and running > 0:
        return {**status, "mode": "already_running"}
    if require_queue and queued <= 0 and running <= 0:
        return {**status, "mode": "no_work"}
    if status.get("ready"):
        return {**status, "mode": "already_healthy"}
    if _manual_research_worker_running(runtime_program_path):
        return {**status, "manual_worker_running": True, "ready": True, "mode": "manual_worker_running"}

    log_path = program.resolve_path("var/logs/confinia_research_jobs_fallback.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_handle = log_path.open("a", encoding="utf-8")
    max_runtime = max(300, int(program.research_jobs["fallback_max_runtime_seconds"]))
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confinia.cli",
            "service-process",
            "research-jobs",
            "--program",
            str(runtime_program_path),
            "--max-runtime-seconds",
            str(max_runtime),
        ],
        cwd=str(program.root),
        stdout=log_handle,
        stderr=log_handle,
        start_new_session=True,
        env=os.environ.copy(),
    )
    return {
        **status,
        "ready": True,
        "mode": "fallback_spawned",
        "reason_run_id": reason_run_id,
        "fallback_pid": proc.pid,
        "fallback_log_path": str(log_path),
    }


def doctor_snapshot(runtime_program_path: Path) -> Dict[str, Any]:
    program = load_program(runtime_program_path)
    services = guardian_service_snapshot(program, include_queue=True)
    issues: List[str] = []
    notes: List[str] = []
    live_runs = live_run_snapshots(runtime_program_path)
    suppress_stale_desk_issue = bool(live_runs)
    runtime_state = services.get("agent_runtime") or {}
    if not runtime_state.get("ok", False):
        for row in runtime_state.get("profiles", []) or []:
            if row.get("ok") or not row.get("required"):
                continue
            issues.append(f"agent_runtime:{row.get('profile_name')}:{row.get('issue') or 'unhealthy'}")
    for row in services["services"]:
        if row.get("ok"):
            continue
        if (
            suppress_stale_desk_issue
            and str(row.get("name") or "") == "confinia"
            and str(row.get("issue") or "").startswith("stale:")
        ):
            first_live = live_runs[0]
            notes.append(
                f"service:confinia:paused_for_live_run:{first_live.get('run_id')}:{first_live.get('current_role_name') or 'unknown_role'}"
            )
            continue
        issues.append(f"service:{row['name']}:{row.get('issue') or 'unhealthy'}")
    data_source_probes = data_source_probe_snapshot(program)
    for row in data_source_probes:
        if row.get("ok"):
            continue
        token = f"data_source:{row['name']}:{row.get('status') or 'unhealthy'}:{row.get('issue') or 'unhealthy'}"
        if row.get("required"):
            issues.append(token)
        else:
            notes.append(token)
    research = research_worker_status(program, runtime_program_path=runtime_program_path)
    queue_counts = ((research.get("queue") or {}).get("counts") or {})
    if int(queue_counts.get("queued") or 0) > 0 and not research.get("ready"):
        issues.append("research_jobs:queued_without_worker")
    mandates_waiting = []
    storage = Storage(state_db_path(program))
    try:
        for row in storage.list_mandates(statuses=["waiting_research"], limit=16):
            mandates_waiting.append({"mandate_key": row["mandate_key"], "title": row["title"], "status": row["status"]})
    finally:
        storage.close()
    stale_runs = stale_active_runs(runtime_program_path)
    for row in stale_runs:
        issues.append(f"runs:{row['run_id']}:{row['issue']}")
    return {
        "generated_at_utc": utc_timestamp(),
        "issues": issues,
        "notes": notes,
        "ok": not issues,
        "services": services["services"],
        "agent_runtime": runtime_state,
        "data_source_probes": data_source_probes,
        "research_worker": research,
        "waiting_research_mandates": mandates_waiting,
        "stale_active_runs": stale_runs,
        "live_runs": live_runs,
    }
