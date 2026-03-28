from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .codex import run_codex_role
from .providers import normalize_runtime_backend
from .secret_store import materialize_secret_env, secret_ref_status
from .util import excerpt


def _trimmed(value: Any) -> str:
    return str(value or "").strip()


def _runtime_cfg(program) -> Dict[str, Any]:
    return getattr(program, "agent_runtime", {}) or {}


def _profiles(program) -> Dict[str, Dict[str, Any]]:
    raw = _runtime_cfg(program).get("profiles") or {}
    profiles: Dict[str, Dict[str, Any]] = {}
    for name, value in raw.items():
        if not isinstance(value, dict):
            continue
        profiles[str(name)] = dict(value)
    return profiles


def _role_profiles(program) -> Dict[str, str]:
    raw = _runtime_cfg(program).get("role_profiles") or {}
    return {
        str(role): str(profile)
        for role, profile in raw.items()
        if _trimmed(role) and _trimmed(profile)
    }


def runtime_backend(program) -> str:
    return normalize_runtime_backend(_runtime_cfg(program).get("default_backend"))


def _derived_runtime_roles(program) -> List[str]:
    roles: List[str] = []
    prompt_map_fn = getattr(program, "role_prompt_map", None)
    if callable(prompt_map_fn):
        try:
            prompt_map = prompt_map_fn() or {}
        except Exception:  # noqa: BLE001
            prompt_map = {}
        for role_name in prompt_map.keys():
            text = _trimmed(role_name)
            if text and text not in roles:
                roles.append(text)
    for role_name in _role_profiles(program).keys():
        if role_name not in roles:
            roles.append(role_name)
    return roles


def role_runtime_profile_name(program, role_name: str) -> str:
    role_map = _role_profiles(program)
    if role_name in role_map:
        return role_map[role_name]
    raw = _trimmed(_runtime_cfg(program).get("default_profile"))
    if raw:
        return raw
    profiles = _profiles(program)
    if profiles:
        return next(iter(profiles))
    raise RuntimeError("agent_runtime requires at least one profile")


def resolve_runtime_profile(program, role_name: str) -> Dict[str, Any]:
    profiles = _profiles(program)
    profile_name = role_runtime_profile_name(program, role_name)
    if profile_name not in profiles:
        raise RuntimeError(f"unknown agent runtime profile for {role_name}: {profile_name}")
    profile = dict(profiles[profile_name])
    profile["profile_name"] = profile_name
    profile["backend"] = normalize_runtime_backend(profile.get("backend") or runtime_backend(program))
    profile["provider_mode"] = _trimmed(profile.get("provider_mode")) or "openai_auth"
    profile["codex_bin"] = _trimmed(profile.get("codex_bin")) or "codex"
    profile["provider_id"] = _trimmed(profile.get("provider_id")) or profile_name
    profile["wire_api"] = _trimmed(profile.get("wire_api")) or "responses"
    return profile


def required_runtime_profile_names(program, roles: Iterable[str] | None = None) -> List[str]:
    required: List[str] = []
    for role_name in roles or _derived_runtime_roles(program):
        text = _trimmed(role_name)
        if not text:
            continue
        profile_name = role_runtime_profile_name(program, text)
        if profile_name not in required:
            required.append(profile_name)
    default_profile = _trimmed(_runtime_cfg(program).get("default_profile"))
    if default_profile and default_profile not in required:
        required.append(default_profile)
    if not required:
        profiles = _profiles(program)
        if profiles:
            required.append(next(iter(profiles)))
    return required


def _merge_fallback_models(profile: Mapping[str, Any], runtime_fallbacks: Sequence[str]) -> List[str]:
    merged: List[str] = []
    for raw in list(profile.get("fallback_models") or []) + list(runtime_fallbacks or []):
        text = _trimmed(raw)
        if text and text not in merged:
            merged.append(text)
    return merged


def _probe_url(url: str, *, timeout_sec: float = 3.0) -> Tuple[bool, str | None]:
    try:
        with urlopen(Request(url, method="GET"), timeout=timeout_sec) as response:  # noqa: S310
            status = int(getattr(response, "status", 200) or 200)
            if 200 <= status < 500:
                return True, None
            return False, f"http_status_{status}"
    except HTTPError as exc:
        status = int(getattr(exc, "code", 0) or 0)
        if 200 <= status < 500:
            return True, None
        return False, f"http_status_{status}"
    except URLError as exc:
        return False, excerpt(str(exc.reason) if getattr(exc, "reason", None) else str(exc), 240)
    except Exception as exc:  # noqa: BLE001
        return False, excerpt(str(exc), 240)


def _codex_login_ready(codex_bin: str) -> Tuple[bool, str | None]:
    proc = subprocess.run(
        [codex_bin, "login", "status"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return True, None
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    detail = excerpt(output.strip() or "codex login status failed", 180)
    return False, f"codex_not_authenticated: run `codex login` ({detail})"


@contextmanager
def _runtime_secret_env(profile: Mapping[str, Any]):
    env_key = _trimmed(profile.get("env_key"))
    secret_ref = _trimmed(profile.get("api_key_secret_ref"))
    original = os.environ.get(env_key) if env_key else None
    changed = False
    try:
        if env_key and secret_ref:
            changed = materialize_secret_env(env_name=env_key, secret_ref=secret_ref, required=False)
        yield
    finally:
        if env_key and changed:
            if original is None:
                os.environ.pop(env_key, None)
            else:
                os.environ[env_key] = original


def runtime_profile_health(program, profile_name: str | None = None) -> Dict[str, Any]:
    profiles = _profiles(program)
    target_name = profile_name or role_runtime_profile_name(program, "chief_strategist")
    if target_name not in profiles:
        return {
            "profile_name": target_name,
            "ok": False,
            "issue": "unknown_profile",
        }
    profile = dict(profiles[target_name])
    backend = normalize_runtime_backend(profile.get("backend") or runtime_backend(program))
    provider_mode = _trimmed(profile.get("provider_mode")) or "openai_auth"
    codex_bin = _trimmed(profile.get("codex_bin")) or "codex"
    bin_path = shutil.which(codex_bin)
    payload: Dict[str, Any] = {
        "profile_name": target_name,
        "backend": backend,
        "provider_mode": provider_mode,
        "codex_bin": codex_bin,
        "codex_bin_path": bin_path,
        "provider_id": _trimmed(profile.get("provider_id")) or target_name,
        "model": _trimmed(profile.get("model")) or None,
        "ok": False,
        "issue": None,
    }
    return _runtime_backend_health(backend=backend, profile=profile, payload=payload, bin_path=bin_path)


def _codex_cli_profile_health(*, profile: Mapping[str, Any], payload: Dict[str, Any], bin_path: str | None) -> Dict[str, Any]:
    provider_mode = _trimmed(profile.get("provider_mode")) or "openai_auth"
    codex_bin = _trimmed(profile.get("codex_bin")) or "codex"
    if not bin_path:
        payload["issue"] = f"missing_runtime_binary:{codex_bin}"
        return payload
    if provider_mode == "openai_auth":
        ok, issue = _codex_login_ready(codex_bin)
        payload["ok"] = ok
        payload["issue"] = issue
        payload["login_command"] = f"{codex_bin} login"
        return payload
    if provider_mode == "oss":
        oss_provider = _trimmed(profile.get("oss_provider")) or "ollama"
        base_url = _trimmed(profile.get("base_url"))
        if not base_url:
            base_url = "http://127.0.0.1:11434" if oss_provider == "ollama" else "http://127.0.0.1:1234"
        health_url = _trimmed(profile.get("health_url"))
        if not health_url:
            health_url = f"{base_url.rstrip('/')}/api/tags" if oss_provider == "ollama" else f"{base_url.rstrip('/')}/v1/models"
        ok, issue = _probe_url(health_url, timeout_sec=float(profile.get("timeout_sec") or 3.0))
        payload.update(
            {
                "oss_provider": oss_provider,
                "base_url": base_url,
                "health_url": health_url,
                "ok": ok,
                "issue": issue,
            }
        )
        return payload
    if provider_mode == "openai_compatible":
        env_key = _trimmed(profile.get("env_key"))
        secret_ref = _trimmed(profile.get("api_key_secret_ref"))
        if secret_ref:
            secret_status = secret_ref_status(secret_ref)
            payload["api_key_secret_ref"] = secret_ref
            if not secret_status.get("ok"):
                payload["issue"] = f"missing_secret:{secret_status.get('issue')}"
                return payload
        elif env_key and not os.environ.get(env_key):
            payload["issue"] = f"missing_env:{env_key}"
            return payload
        base_url = _trimmed(profile.get("base_url"))
        if not base_url:
            payload["issue"] = "missing_base_url"
            return payload
        health_url = _trimmed(profile.get("health_url")) or f"{base_url.rstrip('/')}/models"
        ok, issue = _probe_url(health_url, timeout_sec=float(profile.get("timeout_sec") or 3.0))
        payload.update(
            {
                "env_key": env_key or None,
                "api_key_secret_ref": secret_ref or None,
                "base_url": base_url,
                "health_url": health_url,
                "wire_api": _trimmed(profile.get("wire_api")) or "responses",
                "ok": ok,
                "issue": issue,
            }
        )
        return payload
    payload["issue"] = f"unsupported_provider_mode:{provider_mode}"
    return payload


def _runtime_backend_health(
    *,
    backend: str,
    profile: Mapping[str, Any],
    payload: Dict[str, Any],
    bin_path: str | None,
) -> Dict[str, Any]:
    if backend == "codex_cli":
        return _codex_cli_profile_health(profile=profile, payload=payload, bin_path=bin_path)
    payload["issue"] = f"unsupported_backend:{backend}"
    return payload


def runtime_health(program, roles: Iterable[str] | None = None) -> Dict[str, Any]:
    profiles = _profiles(program)
    required_profiles = set(required_runtime_profile_names(program, roles))
    rows = []
    for name in profiles:
        row = runtime_profile_health(program, profile_name=name)
        row["required"] = name in required_profiles
        rows.append(row)
    return {
        "default_backend": runtime_backend(program),
        "default_profile": _trimmed(_runtime_cfg(program).get("default_profile")) or None,
        "required_profiles": sorted(required_profiles),
        "profiles": rows,
        "ok": all(bool(row.get("ok")) for row in rows if row.get("required")) if rows else False,
    }


def require_runtime_ready(program, roles: Iterable[str] | None = None) -> Dict[str, Any]:
    health = runtime_health(program, roles=roles)
    bad = [row for row in health.get("profiles", []) if row.get("required") and not row.get("ok")]
    if bad:
        profile = bad[0]
        raise RuntimeError(
            f"agent runtime profile unhealthy: {profile.get('profile_name')}:{profile.get('issue') or 'unhealthy'}"
        )
    return health


def _toml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    raise TypeError(f"unsupported runtime override scalar: {type(value)!r}")


def _toml_value(value: Any) -> str:
    if isinstance(value, (str, bool, int, float)):
        return _toml_scalar(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        parts = [f"{key} = {_toml_value(subvalue)}" for key, subvalue in value.items()]
        return "{ " + ", ".join(parts) + " }"
    raise TypeError(f"unsupported runtime override value: {type(value)!r}")


def _codex_runtime_overrides(profile: Mapping[str, Any]) -> List[str]:
    provider_mode = _trimmed(profile.get("provider_mode")) or "openai_auth"
    if provider_mode == "openai_auth":
        return []
    if provider_mode == "oss":
        overrides = ['model_provider="oss"']
        oss_provider = _trimmed(profile.get("oss_provider"))
        if oss_provider:
            overrides.append(f'oss_provider={_toml_value(oss_provider)}')
        return overrides
    if provider_mode == "openai_compatible":
        provider_id = _trimmed(profile.get("provider_id")) or _trimmed(profile.get("profile_name")) or "runtime"
        base_url = _trimmed(profile.get("base_url"))
        if not base_url:
            raise RuntimeError(f"runtime profile {profile.get('profile_name')} missing base_url")
        override_map: Dict[str, Any] = {"base_url": base_url}
        env_key = _trimmed(profile.get("env_key"))
        if env_key:
            override_map["env_key"] = env_key
        wire_api = _trimmed(profile.get("wire_api"))
        if wire_api:
            override_map["wire_api"] = wire_api
        headers = profile.get("headers")
        if isinstance(headers, dict) and headers:
            override_map["http_headers"] = headers
        return [
            f"model_provider={_toml_value(provider_id)}",
            f"model_providers.{provider_id}={_toml_value(override_map)}",
        ]
    raise RuntimeError(f"unsupported runtime provider mode: {provider_mode}")


def runtime_routing_rows(program, policy: Mapping[str, Any], roles: Iterable[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for role_name in roles:
        profile = resolve_runtime_profile(program, role_name)
        model = _trimmed(profile.get("model")) or str(
            ((policy.get("role_overrides") or {}).get(role_name, {}) or {}).get("model")
            or policy.get("default_model")
            or ""
        )
        rows.append(
            {
                "role_name": role_name,
                "profile_name": profile["profile_name"],
                "backend": profile["backend"],
                "provider_mode": profile["provider_mode"],
                "provider_id": profile.get("provider_id"),
                "model": model,
                "reasoning_effort": str(
                    ((policy.get("role_overrides") or {}).get(role_name, {}) or {}).get("reasoning_effort")
                    or policy.get("default_reasoning_effort")
                    or ""
                ),
                "web_search_enabled": role_name in {
                    item.strip()
                    for item in str(policy.get("web_search_roles", "")).split(",")
                    if item.strip()
                } if bool(policy.get("web_search_enabled", False)) else False,
            }
        )
    return rows


def run_agent_role(
    *,
    program,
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
    heartbeat_callback=None,
    role_program_paths: Sequence[Path] = (),
    task_program_paths: Sequence[Path] = (),
):
    profile = resolve_runtime_profile(program, role_name)
    backend = profile["backend"]
    effective_model = _trimmed(profile.get("model")) or _trimmed(model)
    effective_fallback_models = _merge_fallback_models(profile, fallback_models)
    if effective_model:
        effective_fallback_models = [item for item in effective_fallback_models if item != effective_model]
    if backend != "codex_cli":
        raise RuntimeError(f"unsupported agent runtime backend: {backend}")
    runtime_metadata = {
        "runtime_backend": backend,
        "runtime_profile": profile["profile_name"],
        "runtime_provider_mode": profile["provider_mode"],
        "runtime_provider_id": profile.get("provider_id"),
        "runtime_base_url": _trimmed(profile.get("base_url")) or None,
        "runtime_oss_provider": _trimmed(profile.get("oss_provider")) or None,
    }
    with _runtime_secret_env(profile):
        return run_codex_role(
            repo_root=repo_root,
            role_name=role_name,
            artifact_stem=artifact_stem,
            system_prompt_path=system_prompt_path,
            role_prompt_path=role_prompt_path,
            research_program_path=research_program_path,
            schema_path=schema_path,
            model=effective_model,
            fallback_models=effective_fallback_models,
            reasoning_effort=reasoning_effort,
            approval_policy=approval_policy,
            sandbox_mode=sandbox_mode,
            web_search_enabled=web_search_enabled,
            js_repl_node_path=js_repl_node_path,
            run_dir=run_dir,
            context_sections=context_sections,
            prompt_limits=prompt_limits,
            timeout_sec=timeout_sec,
            lease_root=lease_root,
            process_owner=process_owner,
            heartbeat_sec=heartbeat_sec,
            heartbeat_callback=heartbeat_callback,
            role_program_paths=role_program_paths,
            task_program_paths=task_program_paths,
            codex_bin=_trimmed(profile.get("codex_bin")) or "codex",
            config_overrides=_codex_runtime_overrides(profile),
            runtime_metadata=runtime_metadata,
        )
