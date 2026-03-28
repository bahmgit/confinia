from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    aliases: tuple[str, ...] = ()
    required_all: tuple[str, ...] = ()
    required_any: tuple[tuple[str, ...], ...] = ()

    def matches(self, raw_name: str) -> bool:
        token = str(raw_name or "").strip().lower()
        if not token:
            return False
        if token == self.name.lower():
            return True
        return token in {alias.lower() for alias in self.aliases}


_DATA_SOURCE_PROVIDER_SPECS: Dict[str, tuple[ProviderSpec, ...]] = {
    "market_core": (
        ProviderSpec(
            name="postgres_market",
            aliases=("postgres", "reference"),
            required_any=(("dsn_env", "dsn_secret_ref"),),
        ),
        ProviderSpec(
            name="file_market",
            aliases=("file",),
            required_all=("snapshot_json_path",),
        ),
    ),
    "market_indicator": (
        ProviderSpec(
            name="postgres_indicator",
            aliases=("postgres", "reference"),
            required_any=(("dsn_env", "dsn_secret_ref"),),
        ),
        ProviderSpec(
            name="file_indicator",
            aliases=("file",),
            required_all=("snapshot_json_path",),
        ),
    ),
    "macro": (
        ProviderSpec(
            name="postgres_macro",
            aliases=("postgres", "reference"),
            required_any=(("dsn_env", "dsn_secret_ref"),),
        ),
        ProviderSpec(
            name="file_macro",
            aliases=("file",),
            required_all=("snapshot_json_path",),
        ),
    ),
    "options": (
        ProviderSpec(
            name="postgres_options",
            aliases=("postgres", "reference"),
            required_any=(("dsn_env", "dsn_secret_ref"),),
        ),
        ProviderSpec(
            name="file_options",
            aliases=("file",),
            required_all=("snapshot_json_path",),
        ),
    ),
    "alpha_lab": (
        ProviderSpec(
            name="file_alpha_lab",
            aliases=("file", "reference"),
            required_all=("latest_json_path",),
        ),
    ),
    "position_backend": (
        ProviderSpec(
            name="http_position_backend",
            aliases=("http", "reference", "position_backend"),
            required_all=("base_url",),
        ),
        ProviderSpec(
            name="file_position_awareness",
            aliases=("file",),
            required_all=("awareness_json_path",),
        ),
    ),
}

_RUNTIME_BACKEND_SPECS: tuple[ProviderSpec, ...] = (
    ProviderSpec(name="codex_cli", aliases=("codex",)),
)


def _provider_specs(kind: str, *, runtime: bool = False) -> tuple[ProviderSpec, ...]:
    if runtime:
        return _RUNTIME_BACKEND_SPECS
    specs = _DATA_SOURCE_PROVIDER_SPECS.get(kind)
    if specs is None:
        raise RuntimeError(f"unknown provider kind: {kind}")
    return specs


def normalize_data_provider(kind: str, section: Mapping[str, Any] | None) -> str:
    raw_name = str((section or {}).get("provider") or "").strip()
    specs = _provider_specs(kind)
    if not raw_name:
        return specs[0].name
    for spec in specs:
        if spec.matches(raw_name):
            return spec.name
    supported = ", ".join(spec.name for spec in specs)
    raise RuntimeError(f"unsupported provider for {kind}: {raw_name} (supported: {supported})")


def normalize_runtime_backend(name: Any) -> str:
    raw_name = str(name or "").strip()
    specs = _provider_specs("agent_runtime", runtime=True)
    if not raw_name:
        return specs[0].name
    for spec in specs:
        if spec.matches(raw_name):
            return spec.name
    supported = ", ".join(spec.name for spec in specs)
    raise RuntimeError(f"unsupported agent runtime backend: {raw_name} (supported: {supported})")


def _present(section: Mapping[str, Any], key: str) -> bool:
    value = section.get(key)
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def validate_data_source_section(kind: str, section: Mapping[str, Any] | None) -> list[str]:
    payload = dict(section or {})
    provider_name = normalize_data_provider(kind, payload)
    payload["provider"] = provider_name
    enabled = bool(payload.get("enabled", True))
    if not enabled:
        return []
    issues: list[str] = []
    spec = next(spec for spec in _provider_specs(kind) if spec.name == provider_name)
    for key in spec.required_all:
        if not _present(payload, key):
            issues.append(f"{kind}:{provider_name}:missing_{key}")
    for group in spec.required_any:
        if not any(_present(payload, key) for key in group):
            issues.append(f"{kind}:{provider_name}:missing_one_of[{','.join(group)}]")
    return issues


def validate_data_sources_config(raw: Mapping[str, Any]) -> list[str]:
    issues: list[str] = []
    for kind in _DATA_SOURCE_PROVIDER_SPECS:
        if kind not in raw:
            continue
        issues.extend(validate_data_source_section(kind, raw.get(kind)))
    return issues


def normalize_data_sources_config(raw: Mapping[str, Any]) -> Dict[str, Any]:
    normalized = {str(key): value for key, value in raw.items()}
    for kind in _DATA_SOURCE_PROVIDER_SPECS:
        if kind not in normalized or not isinstance(normalized[kind], dict):
            continue
        section = dict(normalized[kind])
        section["provider"] = normalize_data_provider(kind, section)
        normalized[kind] = section
    return normalized


def validate_program_runtime_config(raw: Mapping[str, Any]) -> list[str]:
    issues: list[str] = []
    runtime_cfg = raw.get("agent_runtime") or {}
    if not isinstance(runtime_cfg, Mapping):
        return ["agent_runtime:missing"]
    try:
        normalize_runtime_backend(runtime_cfg.get("default_backend"))
    except RuntimeError as exc:
        issues.append(str(exc))
    profiles = runtime_cfg.get("profiles") or {}
    if not isinstance(profiles, Mapping):
        return issues
    for name, value in profiles.items():
        if not isinstance(value, Mapping):
            issues.append(f"agent_runtime:profile:{name}:invalid")
            continue
        try:
            normalize_runtime_backend(value.get("backend") or runtime_cfg.get("default_backend"))
        except RuntimeError as exc:
            issues.append(f"agent_runtime:profile:{name}:{exc}")
    return issues


def normalize_program_runtime_config(raw: Mapping[str, Any]) -> Dict[str, Any]:
    normalized = {str(key): value for key, value in raw.items()}
    runtime_cfg = normalized.get("agent_runtime")
    if not isinstance(runtime_cfg, dict):
        return normalized
    runtime_copy = dict(runtime_cfg)
    runtime_copy["default_backend"] = normalize_runtime_backend(runtime_copy.get("default_backend"))
    profiles = runtime_copy.get("profiles") or {}
    if isinstance(profiles, Mapping):
        profile_copy: Dict[str, Any] = {}
        for name, value in profiles.items():
            if not isinstance(value, Mapping):
                profile_copy[str(name)] = value
                continue
            profile_payload = dict(value)
            profile_payload["backend"] = normalize_runtime_backend(
                profile_payload.get("backend") or runtime_copy.get("default_backend")
            )
            profile_copy[str(name)] = profile_payload
        runtime_copy["profiles"] = profile_copy
    normalized["agent_runtime"] = runtime_copy
    return normalized


def supported_data_provider_names(kind: str) -> Iterable[str]:
    return tuple(spec.name for spec in _provider_specs(kind))

