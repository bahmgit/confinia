from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Sequence, Tuple

from jsonschema import ValidationError, validate

from .process_leases import heartbeat_process_lease, register_process_lease, release_process_lease
from .util import clip_text, compact_json_text, ensure_dir, excerpt, json_ready, read_text, sha256_text


_USAGE_LIMIT_BACKOFF_SEC = 15 * 60
_MODEL_USAGE_BACKOFF_UNTIL: Dict[str, float] = {}
_MODEL_USAGE_BACKOFF_LOCK = threading.Lock()
_STRUCTURED_OUTPUT_RECOVERY_ATTEMPTS = 2
_TRACE_STREAM_LAG_PATTERN = re.compile(r"event stream lagged; dropped\s+(\d+)\s+events", re.IGNORECASE)


def _signal_label(signum: int) -> str:
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f"signal {signum}"


def _extract_thread_id(jsonl_text: str) -> str | None:
    for line in jsonl_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "thread.started":
            return event.get("thread_id")
    return None


def _trace_stream_lag_count(message: str) -> int | None:
    match = _TRACE_STREAM_LAG_PATTERN.search(str(message or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def _normalize_trace_events(jsonl_text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    trace_warning_count = 0
    trace_dropped_event_count = 0
    max_event_index = 0
    for idx, raw_line in enumerate(jsonl_text.splitlines(), start=1):
        max_event_index = idx
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            events.append(
                {
                    "event_index": idx,
                    "event_type": "invalid_json",
                    "item_id": None,
                    "item_type": None,
                    "status": None,
                    "command_text": None,
                    "query_text": None,
                    "message_excerpt": excerpt(line, 400),
                    "exit_code": None,
                    "aggregated_output_excerpt": None,
                    "raw_event": {"raw_line": line},
                }
            )
            continue
        dropped_count = None
        if event.get("type") == "error":
            dropped_count = _trace_stream_lag_count(str(event.get("message") or ""))
        if dropped_count is not None:
            trace_warning_count += 1
            trace_dropped_event_count += dropped_count
            continue
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        events.append(
            {
                "event_index": idx,
                "event_type": event.get("type"),
                "item_id": item.get("id"),
                "item_type": item.get("type"),
                "status": item.get("status"),
                "command_text": item.get("command"),
                "query_text": item.get("query") or action.get("query"),
                "message_excerpt": excerpt(str(item.get("text") or ""), 600) if item.get("text") is not None else None,
                "exit_code": item.get("exit_code"),
                "aggregated_output_excerpt": excerpt(str(item.get("aggregated_output") or ""), 1200)
                if item.get("aggregated_output") is not None
                else None,
                "raw_event": event,
            }
        )
    if trace_warning_count > 0:
        events.append(
            {
                "event_index": max_event_index + 1,
                "event_type": "trace.warning",
                "item_id": None,
                "item_type": "trace_stream_warning",
                "status": "warning",
                "command_text": None,
                "query_text": None,
                "message_excerpt": (
                    "in-process app-server event stream lagged; "
                    f"dropped {trace_dropped_event_count} events across {trace_warning_count} warnings"
                ),
                "exit_code": None,
                "aggregated_output_excerpt": None,
                "warning_count": trace_warning_count,
                "dropped_event_count": trace_dropped_event_count,
                "raw_event": {
                    "warning_type": "event_stream_lag",
                    "warning_count": trace_warning_count,
                    "dropped_event_count": trace_dropped_event_count,
                },
            }
        )
    return events


def _trace_metrics(trace_events: List[Dict[str, Any]]) -> Dict[str, Any]:
    trace_warning_count = 0
    trace_dropped_event_count = 0
    for item in trace_events:
        if item.get("item_type") != "trace_stream_warning":
            continue
        trace_warning_count += int(item.get("warning_count") or 0) or 1
        trace_dropped_event_count += int(item.get("dropped_event_count") or 0)
    return {
        "trace_event_count": len(trace_events),
        "command_count": sum(1 for item in trace_events if item.get("item_type") == "command_execution"),
        "web_search_count": sum(1 for item in trace_events if item.get("item_type") == "web_search"),
        "agent_message_count": sum(1 for item in trace_events if item.get("item_type") == "agent_message"),
        "trace_warning_count": trace_warning_count,
        "trace_dropped_event_count": trace_dropped_event_count,
        "trace_integrity_state": "degraded" if trace_dropped_event_count > 0 else "ok",
    }


def _normalize_structured_output_schema(value: Any) -> Any:
    if isinstance(value, list):
        return [_normalize_structured_output_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    normalized = {key: _normalize_structured_output_schema(item) for key, item in value.items()}
    properties = normalized.get("properties")
    if isinstance(properties, dict):
        normalized["required"] = list(properties.keys())
    return normalized


def _artifact_live_status(path: Path | None) -> Dict[str, Any] | None:
    if path is None:
        return None
    payload: Dict[str, Any] = {"path": str(path)}
    try:
        stat = path.stat()
    except OSError:
        payload["exists"] = False
        return payload
    payload["exists"] = True
    payload["size_bytes"] = int(stat.st_size)
    payload["updated_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
    return payload


def _heartbeat_live_artifacts(
    *,
    stdout_path: Path | None,
    stderr_path: Path | None,
    heartbeat_extra: Dict[str, Any] | None,
) -> Dict[str, Any]:
    output_path = None
    prompt_path = None
    if heartbeat_extra:
        raw_output_path = heartbeat_extra.get("output_path")
        raw_prompt_path = heartbeat_extra.get("prompt_path")
        output_path = Path(str(raw_output_path)) if raw_output_path else None
        prompt_path = Path(str(raw_prompt_path)) if raw_prompt_path else None
    live_artifacts = {
        "prompt": _artifact_live_status(prompt_path),
        "jsonl": _artifact_live_status(stdout_path),
        "stderr": _artifact_live_status(stderr_path),
        "output": _artifact_live_status(output_path),
    }
    return {key: value for key, value in live_artifacts.items() if value is not None}


def _recovery_trace_context(jsonl_text: str, *, max_items: int = 8, max_chars: int = 12000) -> str:
    completed: List[str] = []
    for event in _normalize_trace_events(jsonl_text):
        item_type = str(event.get("item_type") or "")
        if item_type not in {"command_execution", "web_search"}:
            continue
        status = str(event.get("status") or "")
        if status not in {"completed", "failed"}:
            continue
        label = str(event.get("command_text") or event.get("query_text") or item_type).strip()
        output = str(event.get("aggregated_output_excerpt") or event.get("message_excerpt") or "").strip()
        if not output and event.get("exit_code") is not None:
            output = f"exit_code={event.get('exit_code')}"
        if not output:
            continue
        completed.append(
            "\n".join(
                [
                    f"TOOL: {label}",
                    f"STATUS: {status}",
                    f"OUTPUT:\n{clip_text(output, 1600, 'recovery_tool_output')}",
                ]
            )
        )
    if not completed:
        return ""
    return clip_text("\n\n".join(completed[-max_items:]), max_chars, "recovery_trace_context")


def _extract_codex_error(jsonl_text: str, stderr_text: str, *, returncode: int | None = None) -> str:
    for raw_line in reversed(jsonl_text.splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "error":
            message = str(event.get("message") or "").strip()
            if message:
                return message
        if event.get("type") == "turn.failed":
            error = event.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or "").strip()
                if message:
                    return message
    if isinstance(returncode, int) and returncode < 0:
        return f"terminated by {_signal_label(-returncode)}"
    return stderr_text.strip() or "unknown error"


def _usage_limit_error(error_text: str) -> bool:
    lowered = str(error_text or "").lower()
    return "usage limit" in lowered or "try again at" in lowered


def _model_under_usage_backoff(model: str) -> bool:
    name = str(model or "").strip()
    if not name:
        return False
    now = time.monotonic()
    with _MODEL_USAGE_BACKOFF_LOCK:
        until = _MODEL_USAGE_BACKOFF_UNTIL.get(name)
        if until is None:
            return False
        if until <= now:
            _MODEL_USAGE_BACKOFF_UNTIL.pop(name, None)
            return False
        return True


def _mark_model_usage_limited(model: str) -> None:
    name = str(model or "").strip()
    if not name:
        return
    until = time.monotonic() + _USAGE_LIMIT_BACKOFF_SEC
    with _MODEL_USAGE_BACKOFF_LOCK:
        current = _MODEL_USAGE_BACKOFF_UNTIL.get(name, 0.0)
        if until > current:
            _MODEL_USAGE_BACKOFF_UNTIL[name] = until


def _render_context_sections(sections: Iterable[Tuple[str, Any]], limits: Dict[str, int]) -> List[str]:
    rendered = []
    for heading, value in sections:
        if isinstance(value, str):
            text = value.strip()
            max_chars = int(limits.get(heading, 0))
            if max_chars > 0:
                text = clip_text(text, max_chars, heading)
        else:
            text = compact_json_text(value, int(limits.get(heading, 0)), heading)
        rendered.append(f"{heading}:\n{text}")
    return rendered


def _structured_output_error(
    *,
    output_bytes: bytes,
    schema: Dict[str, Any],
    jsonl_text: str,
    stderr_text: str,
    returncode: int | None = None,
) -> str | None:
    if not output_bytes.strip():
        return _extract_codex_error(jsonl_text, stderr_text, returncode=returncode) or "missing structured output"
    try:
        data = json.loads(output_bytes.decode("utf-8"))
    except json.JSONDecodeError:
        return _extract_codex_error(jsonl_text, stderr_text, returncode=returncode) or "invalid structured output"
    try:
        validate(instance=data, schema=schema)
    except ValidationError as exc:
        message = str(exc.message or "").strip() or "schema validation failed"
        if exc.path:
            path = ".".join(str(item) for item in exc.path)
            return f"schema validation failed at {path}: {message}"
        return f"schema validation failed: {message}"
    return None


def _exec_codex_command(
    *,
    cmd: List[str],
    prompt_text: str,
    timeout_sec: int,
    env: Dict[str, str] | None = None,
    lease_root: Path | None = None,
    process_owner: Dict[str, str] | None = None,
    role_name: str | None = None,
    artifact_stem: str | None = None,
    run_dir: Path | None = None,
    heartbeat_sec: int = 15,
    heartbeat_callback: Callable[[Dict[str, Any]], None] | None = None,
    stdout_path: Path | None = None,
    stderr_path: Path | None = None,
    heartbeat_extra: Dict[str, Any] | None = None,
) -> tuple[bytes, bytes, int]:
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=env,
    )
    lease_key: str | None = None
    stop_event = threading.Event()
    heartbeat_thread: threading.Thread | None = None
    streaming_mode = stdout_path is not None or stderr_path is not None
    stdout = b""
    stderr = b""
    if (
        lease_root is not None
        and process_owner
        and role_name
        and artifact_stem
        and run_dir is not None
    ):
        lease_key = register_process_lease(
            lease_root=ensure_dir(lease_root),
            owner_kind=str(process_owner.get("kind") or "run"),
            owner_key=str(process_owner.get("key") or ""),
            role_name=role_name,
            artifact_stem=artifact_stem,
            pid=int(proc.pid),
            cmd=cmd,
            run_dir=run_dir,
        )

    def emit_heartbeat() -> None:
        live_artifacts = _heartbeat_live_artifacts(
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            heartbeat_extra=heartbeat_extra,
        )
        if lease_root is not None and lease_key is not None:
            payload = {"pid": int(proc.pid)}
            if heartbeat_extra:
                payload.update(heartbeat_extra)
            if live_artifacts:
                payload["live_artifacts"] = live_artifacts
            heartbeat_process_lease(lease_root, lease_key, extra=payload)
        if heartbeat_callback is not None:
            heartbeat_callback(
                {
                    "pid": int(proc.pid),
                    "artifact_stem": artifact_stem,
                    "role_name": role_name,
                    "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "live_artifacts": live_artifacts,
                    "output_ready": bool((live_artifacts.get("output") or {}).get("exists")),
                }
            )

    if heartbeat_sec > 0:
        emit_heartbeat()

        def heartbeat_loop() -> None:
            while not stop_event.wait(max(1, heartbeat_sec)):
                if proc.poll() is not None:
                    break
                emit_heartbeat()

        heartbeat_thread = threading.Thread(target=heartbeat_loop, name=f"codex-heartbeat-{proc.pid}", daemon=True)
        heartbeat_thread.start()
    try:
        timeout = None if timeout_sec <= 0 else timeout_sec
        if not streaming_mode:
            stdout, stderr = proc.communicate(prompt_text.encode("utf-8"), timeout=timeout)
        else:
            stdout_chunks: List[bytes] = []
            stderr_chunks: List[bytes] = []

            def stream_pipe(
                pipe: Any | None,
                *,
                target_path: Path | None,
                chunks: List[bytes],
            ) -> None:
                if pipe is None:
                    return
                handle = None
                try:
                    if target_path is not None:
                        target_path.parent.mkdir(parents=True, exist_ok=True)
                        handle = target_path.open("wb")
                    while True:
                        chunk = pipe.read(65536)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        if handle is not None:
                            handle.write(chunk)
                            handle.flush()
                finally:
                    if handle is not None:
                        handle.close()
                    try:
                        pipe.close()
                    except Exception:
                        pass

            if proc.stdin is not None:
                proc.stdin.write(prompt_text.encode("utf-8"))
                proc.stdin.close()
            stdout_thread = threading.Thread(
                target=stream_pipe,
                args=(proc.stdout,),
                kwargs={"target_path": stdout_path, "chunks": stdout_chunks},
                name=f"codex-stdout-{proc.pid}",
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=stream_pipe,
                args=(proc.stderr,),
                kwargs={"target_path": stderr_path, "chunks": stderr_chunks},
                name=f"codex-stderr-{proc.pid}",
                daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                stdout_thread.join()
                stderr_thread.join()
                exc.stdout = b"".join(stdout_chunks)
                exc.stderr = b"".join(stderr_chunks)
                raise
            stdout_thread.join()
            stderr_thread.join()
            stdout = b"".join(stdout_chunks)
            stderr = b"".join(stderr_chunks)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if not streaming_mode:
            stdout, stderr = proc.communicate()
        exc.stdout = stdout
        exc.stderr = stderr
        raise
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        raise
    finally:
        stop_event.set()
        if heartbeat_thread is not None:
            heartbeat_thread.join(timeout=1.0)
        if lease_root is not None and lease_key is not None:
            release_process_lease(lease_root, lease_key)
    return stdout, stderr, proc.returncode


def run_codex_role(
    *,
    repo_root: Path,
    role_name: str,
    artifact_stem: str | None,
    system_prompt_path: Path,
    role_prompt_path: Path,
    research_program_path: Path,
    schema_path: Path,
    model: str,
    fallback_models: Sequence[str] = (),
    reasoning_effort: str,
    approval_policy: str,
    sandbox_mode: str,
    web_search_enabled: bool,
    js_repl_node_path: str | None,
    run_dir: Path,
    context_sections: Iterable[Tuple[str, Any]],
    prompt_limits: Dict[str, int],
    timeout_sec: int,
    lease_root: Path | None = None,
    process_owner: Dict[str, str] | None = None,
    heartbeat_sec: int = 15,
    heartbeat_callback: Callable[[Dict[str, Any]], None] | None = None,
    role_program_paths: Sequence[Path] = (),
    task_program_paths: Sequence[Path] = (),
    codex_bin: str = "codex",
    config_overrides: Sequence[str] = (),
    runtime_metadata: Dict[str, Any] | None = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    system_prompt_text = read_text(system_prompt_path).strip()
    role_prompt_text = read_text(role_prompt_path).strip()
    research_program_text = read_text(research_program_path).strip()
    prompt_parts = [
        f"SYSTEM INSTRUCTIONS:\n{system_prompt_text}",
        f"ROLE INSTRUCTIONS ({role_name}):\n{role_prompt_text}",
        f"CONSTITUTION:\n{clip_text(research_program_text, int(prompt_limits.get('RESEARCH PROGRAM', 16000)), 'research_program')}",
    ]
    overlay_limit = int(prompt_limits.get("ROLE PROGRAM", prompt_limits.get("RESEARCH PROGRAM", 8000)))
    overlay_texts: List[Tuple[str, str]] = []
    for idx, path in enumerate(role_program_paths, start=1):
        overlay_text = read_text(path).strip()
        overlay_texts.append((str(path), overlay_text))
        prompt_parts.append(
            f"ROLE PROGRAM OVERLAY {idx} ({path.name}):\n{clip_text(overlay_text, overlay_limit, f'role_program_{idx}')}"
        )
    task_limit = int(prompt_limits.get("TASK PROGRAM", prompt_limits.get("RESEARCH PROGRAM", 12000)))
    task_program_texts: List[Tuple[str, str]] = []
    for idx, path in enumerate(task_program_paths, start=1):
        task_text = read_text(path).strip()
        task_program_texts.append((str(path), task_text))
        prompt_parts.append(
            f"TASK PROGRAM {idx} ({path.name}):\n{clip_text(task_text, task_limit, f'task_program_{idx}')}"
        )
    prompt_parts.extend(_render_context_sections(context_sections, prompt_limits))
    prompt_parts.append(
        "Return only a single JSON object that conforms exactly to the provided output schema. Do not wrap it in markdown."
    )
    base_prompt_text = "\n\n".join(prompt_parts) + "\n"
    source_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema = _normalize_structured_output_schema(source_schema)

    stem = artifact_stem or role_name
    prompt_path = run_dir / f"{stem}_prompt.txt"
    schema_runtime_path = run_dir / f"{stem}_schema.json"
    output_path = run_dir / f"{stem}.json"
    jsonl_path = run_dir / f"{stem}.jsonl"
    stderr_path = run_dir / f"{stem}.stderr.txt"
    trace_events_path = run_dir / f"{stem}.trace_events.json"
    prompt_text = base_prompt_text
    prompt_path.write_text(prompt_text, encoding="utf-8")
    schema_runtime_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    codex_runtime_root = ensure_dir(repo_root / "var" / "confinia" / "codex_runtime")
    codex_tmp_root = ensure_dir(codex_runtime_root / "tmp")
    codex_cache_root = ensure_dir(codex_runtime_root / "cache")
    codex_exec_env = os.environ.copy()
    codex_exec_env["TMPDIR"] = str(codex_tmp_root)
    codex_exec_env["TMP"] = str(codex_tmp_root)
    codex_exec_env["TEMP"] = str(codex_tmp_root)
    codex_exec_env["XDG_CACHE_HOME"] = str(codex_cache_root)

    attempted_models: List[str] = []
    seen_models: set[str] = set()
    model_candidates: List[str] = []
    for candidate in [model, *fallback_models]:
        text = str(candidate or "").strip()
        if not text or text in seen_models:
            continue
        seen_models.add(text)
        model_candidates.append(text)
    preferred_candidates = [candidate for candidate in model_candidates if not _model_under_usage_backoff(candidate)]
    if preferred_candidates:
        model_candidates = preferred_candidates

    started_at = time.monotonic()
    stdout = b""
    stderr = b""
    final_model = model
    returncode = 0
    for idx, candidate_model in enumerate(model_candidates):
        final_model = candidate_model
        attempted_models.append(candidate_model)
        recovery_error: str | None = None
        recovery_trace_context = ""
        model_succeeded = False
        for recovery_attempt in range(_STRUCTURED_OUTPUT_RECOVERY_ATTEMPTS + 1):
            recovery_note = ""
            if recovery_error:
                recovery_note = (
                    "\n\nSTRUCTURED OUTPUT RECOVERY:\n"
                    f"Previous attempt failed because: {recovery_error}\n"
                    "Retry now. Return exactly one JSON object that matches the schema. "
                    "Do not return prose, markdown, comments, or partial fragments. "
                    "If a field is optional and you have no value, omit it or use an empty array/object only when the schema allows it.\n"
                )
                if recovery_trace_context:
                    recovery_note += (
                        "Use the evidence already gathered below to finish the task now. "
                        "Do not restart exploration from scratch; prefer synthesis and final structured output.\n\n"
                        "PREVIOUS ATTEMPT EVIDENCE:\n"
                        f"{recovery_trace_context}\n"
                    )
            prompt_text = base_prompt_text + recovery_note
            prompt_path.write_text(prompt_text, encoding="utf-8")

            cmd = [codex_bin, "-a", approval_policy, "-s", sandbox_mode]
            for override in config_overrides:
                text = str(override or "").strip()
                if text:
                    cmd.extend(["-c", text])
            recovery_search_enabled = bool(web_search_enabled and not recovery_trace_context)
            if recovery_search_enabled:
                cmd.append("--search")
            cmd.extend(
                [
                    "exec",
                    "--skip-git-repo-check",
                    "--cd",
                    str(repo_root),
                    "--model",
                    candidate_model,
                    "-c",
                    f"model_reasoning_effort={reasoning_effort}",
                ]
            )
            if js_repl_node_path:
                cmd.extend(["-c", f"js_repl_node_path={js_repl_node_path}"])
            cmd.extend(["--output-schema", str(schema_runtime_path), "-o", str(output_path), "--json", "-"])

            exec_kwargs: Dict[str, Any] = {
                "cmd": cmd,
                "prompt_text": prompt_text,
                "timeout_sec": timeout_sec,
                "env": codex_exec_env,
                "stdout_path": jsonl_path,
                "stderr_path": stderr_path,
                "heartbeat_extra": {
                    "prompt_path": str(prompt_path),
                    "output_path": str(output_path),
                    "jsonl_live_path": str(jsonl_path),
                    "stderr_live_path": str(stderr_path),
                },
            }
            if lease_root is not None or process_owner is not None or heartbeat_callback is not None or heartbeat_sec != 15:
                if lease_root is not None:
                    exec_kwargs["lease_root"] = lease_root
                if process_owner is not None:
                    exec_kwargs["process_owner"] = process_owner
                if role_name is not None:
                    exec_kwargs["role_name"] = role_name
                if artifact_stem is not None:
                    exec_kwargs["artifact_stem"] = stem
                if run_dir is not None:
                    exec_kwargs["run_dir"] = run_dir
                if heartbeat_sec != 15:
                    exec_kwargs["heartbeat_sec"] = heartbeat_sec
                if heartbeat_callback is not None:
                    exec_kwargs["heartbeat_callback"] = heartbeat_callback
            try:
                stdout, stderr, returncode = _exec_codex_command(**exec_kwargs)
            except subprocess.TimeoutExpired as exc:
                timeout_label = "no-timeout" if timeout_sec <= 0 else f"{timeout_sec}s"
                stderr_path.write_text(f"timed out after {timeout_label}\n", encoding="utf-8")
                raise RuntimeError(f"codex {role_name} timed out after {timeout_label}") from exc
            jsonl_text = stdout.decode("utf-8", errors="replace")
            stderr_text = stderr.decode("utf-8", errors="replace")
            jsonl_path.write_text(jsonl_text, encoding="utf-8")
            stderr_path.write_text(stderr_text, encoding="utf-8")
            output_bytes = output_path.read_bytes() if output_path.exists() else b""
            attempt_error_text: str | None = None
            if returncode == 0:
                attempt_error_text = _structured_output_error(
                    output_bytes=output_bytes,
                    schema=schema,
                    jsonl_text=jsonl_text,
                    stderr_text=stderr_text,
                    returncode=returncode,
                )
                if attempt_error_text is None:
                    recovery_error = None
                    recovery_trace_context = ""
                    model_succeeded = True
                    break
            else:
                attempt_error_text = _extract_codex_error(jsonl_text, stderr_text, returncode=returncode)
            error_text = attempt_error_text
            if _usage_limit_error(error_text):
                _mark_model_usage_limited(candidate_model)
            if idx < len(model_candidates) - 1 and _usage_limit_error(error_text):
                recovery_error = None
                recovery_trace_context = ""
                break
            if returncode == 0 and recovery_attempt < _STRUCTURED_OUTPUT_RECOVERY_ATTEMPTS:
                recovery_error = str(error_text or "missing structured output")
                recovery_trace_context = _recovery_trace_context(jsonl_text)
                continue
            raise RuntimeError(f"codex {role_name} failed: {error_text}")
        if model_succeeded:
            break

    duration_sec = round(time.monotonic() - started_at, 3)
    jsonl_text = stdout.decode("utf-8", errors="replace")
    stderr_text = stderr.decode("utf-8", errors="replace")
    output_bytes = output_path.read_bytes()
    data = json.loads(output_bytes.decode("utf-8"))
    validate(instance=data, schema=schema)
    trace_events = _normalize_trace_events(jsonl_text)
    trace_events_path.write_text(json.dumps(json_ready(trace_events), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    trace_metrics = _trace_metrics(trace_events)
    metadata = {
        "role": role_name,
        "artifact_stem": stem,
        "model": final_model,
        "attempted_models": attempted_models,
        "reasoning_effort": reasoning_effort,
        "approval_policy": approval_policy,
        "sandbox_mode": sandbox_mode,
        "web_search_enabled": web_search_enabled,
        "duration_sec": duration_sec,
        "prompt_chars": len(prompt_text),
        "jsonl_chars": len(jsonl_text),
        "stderr_chars": len(stderr_text),
        "thread_id": _extract_thread_id(jsonl_text),
        "trace_sha256": hashlib.sha256(stdout).hexdigest(),
        "prompt_sha256": sha256_text(prompt_text),
        "output_sha256": hashlib.sha256(output_bytes).hexdigest(),
        "system_prompt_sha256": sha256_text(system_prompt_text),
        "role_prompt_sha256": sha256_text(role_prompt_text),
        "research_program_sha256": sha256_text(research_program_text),
        "role_program_overlays": [
            {"path": path, "sha256": sha256_text(text)}
            for path, text in overlay_texts
        ],
        "task_program_overlays": [
            {"path": path, "sha256": sha256_text(text)}
            for path, text in task_program_texts
        ],
        "schema_path": str(schema_runtime_path),
        "source_schema_path": str(schema_path),
        **(runtime_metadata or {}),
        **trace_metrics,
        "artifacts": {
            "prompt_path": str(prompt_path),
            "schema_path": str(schema_runtime_path),
            "output_path": str(output_path),
            "jsonl_path": str(jsonl_path),
            "stderr_path": str(stderr_path),
            "trace_events_path": str(trace_events_path),
            "prompt_sha256": hashlib.sha256(prompt_path.read_bytes()).hexdigest(),
            "schema_sha256": hashlib.sha256(schema_runtime_path.read_bytes()).hexdigest(),
            "output_sha256": hashlib.sha256(output_bytes).hexdigest(),
            "jsonl_sha256": hashlib.sha256(jsonl_path.read_bytes()).hexdigest(),
            "stderr_sha256": hashlib.sha256(stderr_path.read_bytes()).hexdigest(),
            "trace_events_sha256": hashlib.sha256(trace_events_path.read_bytes()).hexdigest(),
        },
        "trace_events": trace_events,
    }
    return data, metadata
