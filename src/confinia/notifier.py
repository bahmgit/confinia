from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from .config import load_data_sources, load_program
from .cycle import state_db_path
from .secret_store import resolve_secret_ref
from .storage import Storage
from .util import ensure_dir, load_json, utc_timestamp, write_json


DEFAULT_EVENT_TYPES = {
    "operator_review_required",
    "operator_ping",
    "action_proposed",
    "cycle_failed",
    "guardian_restart_failed",
}


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"last_event_id": 0}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"last_event_id": 0}
    if not isinstance(payload, dict):
        return {"last_event_id": 0}
    payload.setdefault("last_event_id", 0)
    return payload


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    ensure_dir(path.parent)
    write_json(path, state)


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _discover_chat_id(token: str, timeout_s: float) -> Tuple[str | None, str]:
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            body = response.read().decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)
    try:
        payload = json.loads(body)
    except Exception:
        return None, "invalid_response_json"
    for update in reversed(payload.get("result", [])):
        if not isinstance(update, dict):
            continue
        for field in ("message", "edited_message", "channel_post", "edited_channel_post"):
            message = update.get(field)
            if not isinstance(message, dict):
                continue
            chat = message.get("chat")
            if not isinstance(chat, dict):
                continue
            chat_id = chat.get("id")
            if chat_id is None:
                continue
            return str(chat_id), ""
    return None, "no_chat_id_found"


def _send_telegram(token: str, chat_id: str, text: str, timeout_s: float) -> Tuple[bool, str]:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text[:3900],
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            body = response.read().decode("utf-8", errors="replace")
            if response.status != 200:
                return False, f"http_{response.status}:{body}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    try:
        parsed = json.loads(body)
    except Exception:
        return False, "invalid_response_json"
    if not parsed.get("ok", False):
        return False, str(parsed)
    return True, ""


def _format_event_message(event: Dict[str, Any]) -> str:
    event_type = str(event.get("event_type") or "").strip()
    title = str(event.get("title") or event.get("event_type") or "Confinia event").strip()
    severity = str(event.get("severity") or "normal").upper()
    run_id = str(event.get("run_id") or "-").strip()
    body = str(event.get("body_markdown") or "").strip()
    payload = event.get("payload") or {}
    if event_type == "action_proposed":
        lines = [
            f"Confinia [ACTION] {payload.get('action', '').upper()} {payload.get('venue', '')}".strip(),
            f"run={run_id} expr={payload.get('expression') or '-'} conf={payload.get('confidence')} nov={payload.get('novelty_score')}",
        ]
        if body:
            lines.extend(["", body[:2200]])
        return "\n".join(lines)
    if event_type == "operator_review_required":
        lines = [
            f"Confinia [REVIEW] {title}",
            f"run={run_id} kind={payload.get('operator_review_kind') or '-'} at={event.get('created_at_utc')}",
        ]
        if payload.get("request_key"):
            lines.append(f"request={payload.get('request_key')}")
        if payload.get("research_key"):
            lines.append(f"research={payload.get('research_key')}")
        if payload.get("promotion_count") is not None:
            lines.append(f"promotions={payload.get('promotion_count')}")
        if body:
            lines.extend(["", body[:1800]])
        return "\n".join(lines)
    if event_type == "operator_ping":
        lines = [
            f"Confinia [PING] {title}",
            f"run={run_id} at={event.get('created_at_utc')}",
        ]
        why = str(payload.get("why_operator_should_know") or "").strip()
        if why:
            lines.append(f"why={why}")
        if body:
            lines.extend(["", body[:1600]])
        return "\n".join(lines)
    if event_type == "position_update":
        lines = [
            "Confinia [POSITION] Live position state changed",
            f"run={run_id} at={event.get('created_at_utc')}",
        ]
        if body:
            lines.extend(["", body[:1200]])
        return "\n".join(lines)
    lines = [
        f"Confinia [{severity}] {title}",
        f"run={run_id} event={event_type} at={event.get('created_at_utc')}",
    ]
    if payload.get("frontier_run_id"):
        lines.append(f"frontier_run={payload['frontier_run_id']}")
    if payload.get("cycle_decision"):
        lines.append(f"decision={payload['cycle_decision']} sleep={payload.get('recommended_sleep_seconds')}")
    if payload.get("proposal_candidate_count") is not None:
        lines.append(
            "frontier: "
            f"proposals={payload.get('proposal_candidate_count')} "
            f"publications={payload.get('publication_candidate_count')} "
            f"indicator_requests={payload.get('indicator_request_count')}"
        )
    if payload.get("service"):
        lines.append(f"service={payload['service']}")
    if body:
        lines.append("")
        lines.append(body[:1600])
    return "\n".join(lines)


def _enabled_event_types(notifier_cfg: Dict[str, Any]) -> set[str]:
    configured = notifier_cfg.get("event_types")
    if not configured:
        return set(DEFAULT_EVENT_TYPES)
    return {str(item).strip() for item in configured if str(item).strip()}


def _sync_alpha_lab_operator_reviews(storage: Storage, program, notifier_cfg: Dict[str, Any]) -> None:
    if not bool(notifier_cfg.get("alpha_lab_promotion_notify", True)):
        return
    data_sources_raw = str(notifier_cfg.get("data_sources_path", "ops/confinia/config/data_sources.toml")).strip()
    if not data_sources_raw:
        return
    data_sources_path = program.resolve_path(data_sources_raw)
    if not data_sources_path.exists():
        return
    try:
        data_sources = load_data_sources(data_sources_path)
    except Exception:
        return
    alpha_cfg = data_sources.alpha_lab
    if not bool(alpha_cfg.get("enabled", False)):
        return
    latest_path = Path(str(alpha_cfg.get("latest_json_path", "")).strip())
    latest_research_path = Path(str(alpha_cfg.get("latest_research_json_path", "")).strip())
    if not latest_path.exists() or not latest_research_path.exists():
        return
    try:
        latest_payload = load_json(latest_path)
        latest_research_payload = load_json(latest_research_path)
    except Exception:
        return
    if not isinstance(latest_payload, dict) or not isinstance(latest_research_payload, dict):
        return
    alpha_lab_pack = dict(latest_payload)
    alpha_lab_pack.setdefault("enabled", True)
    alpha_lab_pack["latest_research"] = latest_research_payload
    storage.sync_alpha_lab_promotion_review_event(run_id=None, alpha_lab_pack=alpha_lab_pack)


def notifier_daemon(program_path: Path, *, max_runtime_seconds: int | None = None) -> None:
    program = load_program(program_path)
    notifier_cfg = program.notifier
    if not bool(notifier_cfg.get("enabled", False)):
        return
    state_path = program.resolve_path(notifier_cfg.get("state_path", "var/confinia/notifier/state.json"))
    health_path = program.resolve_path(notifier_cfg.get("health_path", "var/health/hl_confinia_notifier_health.json"))
    secret_env_raw = str(notifier_cfg.get("secret_env_path", "")).strip()
    secret_env_path = program.resolve_path(secret_env_raw) if secret_env_raw else None
    poll_sec = max(10, int(notifier_cfg.get("poll_sec", 45)))
    timeout_s = float(notifier_cfg.get("telegram_timeout_sec", 10.0))
    event_types = _enabled_event_types(notifier_cfg)

    if secret_env_path is not None:
        _load_env_file(secret_env_path)
    token = str(resolve_secret_ref(notifier_cfg.get("telegram_token_secret_ref"), required=False) or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat_id = str(resolve_secret_ref(notifier_cfg.get("telegram_chat_id_secret_ref"), required=False) or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()

    health = {
        "component": "confinia_notifier",
        "status": "ok" if token and chat_id else "degraded",
        "state": "starting",
        "last_error": None,
        "last_event_id": 0,
        "updated_at_utc": utc_timestamp(),
    }
    started = time.monotonic()

    def flush() -> None:
        health["updated_at_utc"] = utc_timestamp()
        write_json(health_path, health)

    flush()
    storage = Storage(state_db_path(program))
    state = _load_state(state_path)
    try:
        while True:
            if max_runtime_seconds is not None and (time.monotonic() - started) >= max_runtime_seconds:
                break
            loop_error: str | None = None
            if token and not chat_id:
                discovered, discover_error = _discover_chat_id(token, timeout_s)
                if discovered:
                    chat_id = discovered
                elif discover_error:
                    health["status"] = "degraded"
                    health["last_error"] = discover_error
                    loop_error = discover_error
            health["state"] = "polling"
            health["last_event_id"] = int(state.get("last_event_id", 0))
            flush()
            _sync_alpha_lab_operator_reviews(storage, program, notifier_cfg)
            events = storage.load_events_after(int(state.get("last_event_id", 0)), limit=128)
            for event in events:
                state["last_event_id"] = int(event["id"])
                if event.get("event_type") not in event_types:
                    continue
                if not token or not chat_id:
                    continue
                ok, error = _send_telegram(token, chat_id, _format_event_message(event), timeout_s)
                if not ok:
                    health["status"] = "degraded"
                    health["last_error"] = error
                    loop_error = error
                    if "chat not found" in error.lower():
                        chat_id = ""
            _save_state(state_path, state)
            health["state"] = "idle"
            health["last_event_id"] = int(state.get("last_event_id", 0))
            if token and chat_id and loop_error is None:
                health["status"] = "ok"
                health["last_error"] = None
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
