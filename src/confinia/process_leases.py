from __future__ import annotations

import json
import os
import signal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .util import ensure_dir, stable_key, utc_timestamp, write_json


def _lease_path(lease_root: Path, lease_key: str) -> Path:
    return ensure_dir(lease_root) / f"{lease_key}.json"


def register_process_lease(
    *,
    lease_root: Path,
    owner_kind: str,
    owner_key: str,
    role_name: str,
    artifact_stem: str,
    pid: int,
    cmd: Sequence[str],
    run_dir: Path,
) -> str:
    lease_key = stable_key(owner_kind, owner_key, role_name, artifact_stem, str(pid), max_slug_len=48)
    write_json(
        _lease_path(lease_root, lease_key),
        {
            "lease_key": lease_key,
            "owner_kind": owner_kind,
            "owner_key": owner_key,
            "role_name": role_name,
            "artifact_stem": artifact_stem,
            "pid": int(pid),
            "command": list(cmd),
            "run_dir": str(run_dir),
            "started_at_utc": utc_timestamp(),
            "heartbeat_at_utc": utc_timestamp(),
        },
    )
    return lease_key


def heartbeat_process_lease(lease_root: Path, lease_key: str, *, extra: Dict[str, Any] | None = None) -> None:
    path = _lease_path(lease_root, lease_key)
    if not path.exists():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        payload = {"lease_key": lease_key}
    payload["heartbeat_at_utc"] = utc_timestamp()
    if extra:
        payload.update(extra)
    write_json(path, payload)


def release_process_lease(lease_root: Path, lease_key: str) -> None:
    path = _lease_path(lease_root, lease_key)
    if path.exists():
        path.unlink()


def load_process_leases(lease_root: Path) -> List[Dict[str, Any]]:
    root = ensure_dir(lease_root)
    leases: List[Dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(payload, dict):
            payload["lease_path"] = str(path)
            leases.append(payload)
    return leases


def _kill_process_group(pid: int) -> str:
    try:
        os.killpg(int(pid), signal.SIGKILL)
        return "killed"
    except ProcessLookupError:
        return "missing"


def cancel_process_leases(
    lease_root: Path,
    *,
    owner_kind: str,
    owner_key: str,
) -> List[Dict[str, Any]]:
    cancelled: List[Dict[str, Any]] = []
    for lease in load_process_leases(lease_root):
        if str(lease.get("owner_kind") or "") != str(owner_kind):
            continue
        if str(lease.get("owner_key") or "") != str(owner_key):
            continue
        pid = int(lease.get("pid") or 0)
        result = _kill_process_group(pid) if pid > 0 else "missing"
        release_process_lease(lease_root, str(lease.get("lease_key") or ""))
        cancelled.append(
            {
                "lease_key": lease.get("lease_key"),
                "owner_kind": owner_kind,
                "owner_key": owner_key,
                "pid": pid,
                "result": result,
            }
        )
    return cancelled


def reap_orphaned_process_leases(
    lease_root: Path,
    *,
    active_run_ids: Iterable[str],
    active_job_keys: Iterable[str],
    owner_kinds: Iterable[str] | None = None,
) -> List[Dict[str, Any]]:
    active_runs = {str(item) for item in active_run_ids if str(item).strip()}
    active_jobs = {str(item) for item in active_job_keys if str(item).strip()}
    allowed_owner_kinds = {str(item) for item in (owner_kinds or ()) if str(item).strip()}
    reaped: List[Dict[str, Any]] = []
    for lease in load_process_leases(lease_root):
        owner_kind = str(lease.get("owner_kind") or "")
        if allowed_owner_kinds and owner_kind not in allowed_owner_kinds:
            continue
        owner_key = str(lease.get("owner_key") or "")
        should_keep = False
        if owner_kind == "run":
            should_keep = owner_key in active_runs
        elif owner_kind == "research_job":
            should_keep = owner_key in active_jobs
        if should_keep:
            continue
        pid = int(lease.get("pid") or 0)
        result = _kill_process_group(pid) if pid > 0 else "missing"
        release_process_lease(lease_root, str(lease.get("lease_key") or ""))
        reaped.append(
            {
                "lease_key": lease.get("lease_key"),
                "owner_kind": owner_kind,
                "owner_key": owner_key,
                "pid": pid,
                "result": result,
            }
        )
    return reaped
