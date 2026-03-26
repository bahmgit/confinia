from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

from .config import load_program
from .cycle import state_db_path
from .service_manager import default_managed_service, service_manager_identity
from .storage import Storage
from .util import ensure_dir, utc_timestamp, write_json


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"services": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"services": {}}
    if not isinstance(payload, dict):
        return {"services": {}}
    payload.setdefault("services", {})
    return payload


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    ensure_dir(path.parent)
    write_json(path, state)


def _file_health(path: Path, stale_ms: int) -> Tuple[bool, Dict[str, Any], str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, {}, f"missing:{path}"
    except Exception as exc:  # noqa: BLE001
        return False, {}, f"invalid_json:{exc}"
    age_ms = int((time.time() - path.stat().st_mtime) * 1000)
    if age_ms > stale_ms:
        return False, payload, f"stale:{age_ms}ms"
    ok = True
    issue_parts = []
    if "ok" in payload:
        ok = bool(payload.get("ok"))
    elif str(payload.get("status") or "").strip().lower() not in {"", "ok"}:
        ok = False
    readiness = payload.get("readiness")
    if isinstance(readiness, dict) and readiness.get("ready") is False:
        ok = False
        issue_parts.append(",".join(str(item) for item in readiness.get("reasons", []) if str(item).strip()))
    if payload.get("halted") is True:
        ok = False
        issue_parts.append("halted")
    if payload.get("degraded") is True:
        ok = False
        issue_parts.append("degraded")
    for issue in payload.get("issues", []) or []:
        issue_parts.append(str(issue))
    return ok, payload, "; ".join(part for part in issue_parts if part.strip()) or "unhealthy"


def _http_health(url: str, timeout_s: float) -> Tuple[bool, Dict[str, Any], str]:
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            body = response.read().decode("utf-8", errors="replace")
            if response.status != 200:
                return False, {}, f"http_{response.status}"
    except Exception as exc:  # noqa: BLE001
        return False, {}, str(exc)
    try:
        payload = json.loads(body)
    except Exception as exc:  # noqa: BLE001
        return False, {}, f"invalid_json:{exc}"
    ok = True
    issue_parts = []
    if "ok" in payload:
        ok = bool(payload.get("ok"))
    elif str(payload.get("status") or "").strip().lower() not in {"", "ok"}:
        ok = False
    readiness = payload.get("readiness")
    if isinstance(readiness, dict) and readiness.get("ready") is False:
        ok = False
        issue_parts.append(",".join(str(item) for item in readiness.get("reasons", []) if str(item).strip()))
    if payload.get("halted") is True:
        ok = False
        issue_parts.append("halted")
    if payload.get("degraded") is True:
        ok = False
        issue_parts.append("degraded")
    return ok, payload, "; ".join(part for part in issue_parts if part.strip()) or "unhealthy"


def _service_health(service: Dict[str, Any], *, root: Path | None = None) -> Tuple[bool, Dict[str, Any], str]:
    mode = str(service.get("mode", "file_json")).strip() or "file_json"
    if mode == "file_json":
        raw_path = Path(str(service["health_path"]))
        if not raw_path.is_absolute() and root is not None:
            raw_path = (root / raw_path).resolve()
        return _file_health(
            raw_path.resolve(),
            stale_ms=max(1, int(service.get("stale_ms", 300_000))),
        )
    if mode == "http_json":
        return _http_health(
            str(service["health_url"]).strip(),
            timeout_s=float(service.get("timeout_sec", 5.0)),
        )
    raise RuntimeError(f"unsupported guardian service mode: {mode}")


def _restart_service(service: Dict[str, Any]) -> None:
    identity = service_manager_identity(service)
    if identity["manager"] == "launchd":
        domain = str(service.get("launchd_domain", f"gui/{os.getuid()}")).strip()
        subprocess.run(
            ["launchctl", "kickstart", "-k", f"{domain}/{identity['label']}"],
            check=True,
            capture_output=True,
            text=True,
        )
        return
    if identity["manager"] == "systemd-user":
        subprocess.run(
            ["systemctl", "--user", "restart", identity["unit"]],
            check=True,
            capture_output=True,
            text=True,
        )
        return
    raise RuntimeError(f"guardian restart unavailable for backend: {identity['manager']}")


def guardian_daemon(program_path: Path, *, max_runtime_seconds: int | None = None) -> None:
    program = load_program(program_path)
    guardian_cfg = program.guardian
    if not bool(guardian_cfg.get("enabled", False)):
        return
    services = guardian_cfg.get("services", []) or []
    state_path = program.resolve_path(guardian_cfg.get("state_path", "var/confinia/guardian/state.json"))
    health_path = program.resolve_path(guardian_cfg.get("health_path", "var/health/hl_confinia_guardian_health.json"))
    poll_sec = max(15, int(guardian_cfg.get("poll_sec", 60)))
    restart_cooldown_sec = max(60, int(guardian_cfg.get("restart_cooldown_sec", 900)))
    max_failures_before_restart = max(1, int(guardian_cfg.get("failures_before_restart", 2)))
    state = _load_state(state_path)
    storage = Storage(state_db_path(program))
    health = {
        "component": "confinia_guardian",
        "status": "ok",
        "state": "starting",
        "last_error": None,
        "services": {},
        "updated_at_utc": utc_timestamp(),
    }
    started = time.monotonic()

    def flush() -> None:
        health["updated_at_utc"] = utc_timestamp()
        write_json(health_path, health)
        _save_state(state_path, state)

    flush()
    try:
        while True:
            if max_runtime_seconds is not None and (time.monotonic() - started) >= max_runtime_seconds:
                break
            health["state"] = "polling"
            health["status"] = "ok"
            health["last_error"] = None
            for service in services:
                if service.get("enabled") is False:
                    continue
                name = str(service.get("name") or service.get("launchd_label") or "service").strip()
                managed_service = default_managed_service(program, service)
                service_state = state["services"].setdefault(
                    name,
                    {"failure_count": 0, "last_restart_epoch": 0, "last_ok": True, "last_issue": None},
                )
                ok, payload, issue = _service_health(service, root=program.root)
                health["services"][name] = {
                    "ok": ok,
                    "issue": issue if not ok else None,
                    "last_checked_at_utc": utc_timestamp(),
                }
                if ok:
                    service_state["failure_count"] = 0
                    service_state["last_ok"] = True
                    service_state["last_issue"] = None
                    continue
                health["status"] = "degraded"
                service_state["failure_count"] = int(service_state.get("failure_count", 0)) + 1
                should_emit_degraded = bool(service_state.get("last_ok", True)) or str(service_state.get("last_issue") or "") != issue
                service_state["last_ok"] = False
                service_state["last_issue"] = issue
                if should_emit_degraded:
                    storage.record_event(
                        run_id=None,
                        event_type="required_source_degraded",
                        severity="warning",
                        title=f"{name} degraded",
                        body_markdown=issue,
                        payload={"service": name, "health": payload},
                    )
                if not bool(service.get("allow_restart", True)):
                    continue
                last_restart_epoch = int(service_state.get("last_restart_epoch", 0))
                now_epoch = int(time.time())
                if service_state["failure_count"] < max_failures_before_restart:
                    continue
                if now_epoch - last_restart_epoch < restart_cooldown_sec:
                    continue
                try:
                    _restart_service(managed_service)
                except Exception as exc:  # noqa: BLE001
                    health["status"] = "degraded"
                    health["last_error"] = str(exc)
                    storage.record_event(
                        run_id=None,
                        event_type="guardian_restart_failed",
                        severity="critical",
                        title=f"Guardian restart failed for {name}",
                        body_markdown=str(exc),
                        payload={"service": name},
                    )
                else:
                    service_state["last_restart_epoch"] = now_epoch
                    service_state["failure_count"] = 0
                    storage.record_event(
                        run_id=None,
                        event_type="guardian_restart",
                        severity="warning",
                        title=f"Guardian restarted {name}",
                        body_markdown=issue,
                        payload={"service": name},
                    )
            flush()
            health["state"] = "idle"
            flush()
            elapsed = time.monotonic() - started
            if max_runtime_seconds is not None and elapsed >= max_runtime_seconds:
                break
            sleep_budget = poll_sec
            if max_runtime_seconds is not None:
                sleep_budget = min(poll_sec, max(0.0, max_runtime_seconds - elapsed))
            if sleep_budget <= 0:
                break
            time.sleep(sleep_budget)
    finally:
        storage.close()
        health["state"] = "stopped"
        flush()
