from __future__ import annotations

from dataclasses import dataclass
from getpass import getpass
import os
from pathlib import Path
import re
import shutil
from typing import Any, Callable, Dict, Sequence

from .agent_runtime import runtime_health
from .config import load_data_sources, load_program
from .config_render import render_toml_document
from .domain_profile import build_domain_profile, materialize_domain_overlay
from .home import current_alpha_lab_executable, infer_install_root, resolve_home, resolve_kernel_root, resolve_source_root
from .secret_store import default_secret_backend, store_secret


class OnboardingCancelledError(RuntimeError):
    pass


@dataclass(frozen=True)
class MenuOption:
    value: str
    label: str
    hint: str | None = None


class OnboardingPrompter:
    def __init__(
        self,
        *,
        input_fn: Callable[[str], str] | None = None,
        secret_input_fn: Callable[[str], str] | None = None,
        output_fn: Callable[[str], None] | None = None,
    ) -> None:
        self._input = input_fn or input
        self._secret_input = secret_input_fn or getpass
        self._output = output_fn or print

    def note(self, message: str, title: str | None = None) -> None:
        if title:
            self._output(title)
        for line in str(message or "").splitlines():
            self._output(line)
        self._output("")

    def select(
        self,
        message: str,
        *,
        options: Sequence[MenuOption],
        default: str | None = None,
    ) -> str:
        if not options:
            raise RuntimeError("selection requires at least one option")
        option_map = {str(item.value): item for item in options}
        default_value = default if default in option_map else str(options[0].value)
        while True:
            self.note(message)
            for index, option in enumerate(options, start=1):
                suffix = " [default]" if str(option.value) == default_value else ""
                self._output(f"{index}. {option.label}{suffix}")
                if option.hint:
                    self._output(f"   {option.hint}")
            raw = self._read(f"Select [{self._default_index(options, default_value)}]: ").strip()
            if not raw:
                self._output("")
                return default_value
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(options):
                    self._output("")
                    return str(options[idx - 1].value)
            if raw in option_map:
                self._output("")
                return raw
            self.note("Enter a listed number and press Enter.", "Invalid selection")

    def confirm(self, message: str, *, default: bool = True) -> bool:
        suffix = "[Y/n]" if default else "[y/N]"
        while True:
            raw = self._read(f"{message} {suffix}: ").strip().lower()
            if not raw:
                return default
            if raw in {"y", "yes", "true", "1"}:
                return True
            if raw in {"n", "no", "false", "0"}:
                return False
            self.note("Enter y or n.", "Invalid selection")

    def text(
        self,
        message: str,
        *,
        default: str | None = None,
        validator: Callable[[str], str | None] | None = None,
    ) -> str:
        suffix = f" [{default}]" if default not in (None, "") else ""
        while True:
            raw = self._read(f"{message}{suffix}: ").strip()
            value = raw if raw else str(default or "").strip()
            if validator is None:
                return value
            issue = validator(value)
            if issue is None:
                return value
            self.note(issue, "Invalid value")

    def secret(
        self,
        message: str,
        *,
        allow_blank: bool = False,
    ) -> str:
        prompt = f"{message}: "
        while True:
            try:
                value = self._secret_input(prompt)
            except (EOFError, KeyboardInterrupt) as exc:
                raise OnboardingCancelledError("onboarding cancelled") from exc
            text = str(value or "").strip()
            if text or allow_blank:
                return text
            self.note("A value is required or press Enter to keep the current one.", "Missing value")

    def _default_index(self, options: Sequence[MenuOption], default: str) -> int:
        for index, option in enumerate(options, start=1):
            if str(option.value) == default:
                return index
        return 1

    def _read(self, prompt: str) -> str:
        try:
            return self._input(prompt)
        except (EOFError, KeyboardInterrupt) as exc:
            raise OnboardingCancelledError("onboarding cancelled") from exc


def _load_toml(path: Path) -> Dict[str, Any]:
    try:
        import tomllib  # type: ignore[attr-defined]
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _prompt(label: str, *, default: str | None = None) -> str:
    suffix = f" [{default}]" if default not in (None, "") else ""
    raw = input(f"{label}{suffix}: ").strip()
    if raw:
        return raw
    return str(default or "").strip()


def _prompt_bool(label: str, *, default: bool) -> bool:
    suffix = " [Y/n]" if default else " [y/N]"
    raw = input(f"{label}{suffix}: ").strip().lower()
    if not raw:
        return default
    if raw in {"y", "yes", "true", "1"}:
        return True
    if raw in {"n", "no", "false", "0"}:
        return False
    return default


def _load_or_template(path: Path, example_path: Path) -> Dict[str, Any]:
    source = path if path.exists() else example_path
    return _load_toml(source)


def _runtime_root(path: Path, *, explicit_root: Path | None = None) -> Path:
    if explicit_root is not None:
        return explicit_root.resolve()
    resolved = path.resolve()
    config_root = (
        resolved.parents[3]
        if (
            resolved.parent.name == "config"
            and resolved.parent.parent.name == "confinia"
            and resolved.parent.parent.parent.name == "ops"
        )
        else resolved.parent
    )
    if resolved.exists():
        try:
            runtime = _load_toml(resolved).get("runtime")
        except Exception:  # noqa: BLE001
            runtime = None
        if isinstance(runtime, dict):
            raw_root = str(runtime.get("root_dir") or "").strip()
            if raw_root:
                candidate = Path(os.path.expandvars(raw_root)).expanduser()
                if candidate.is_absolute():
                    return candidate.resolve()
                return (config_root / candidate).resolve()
    return config_root


def _asset_root(runtime_root: Path) -> Path:
    seeded = runtime_root / "ops" / "confinia" / "config" / "program.example.toml"
    if seeded.exists():
        return runtime_root
    return resolve_kernel_root(resolve_source_root()).resolve()


def _normalize_config_path(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if path.is_absolute():
        return str(path.resolve())
    return Path(text).as_posix()


def _derive_asset_label(price_symbol: str, *, fallback: str = "PRIMARY") -> str:
    token = str(price_symbol or "").strip().upper()
    if not token:
        return fallback
    parts = [part for part in re.split(r"[^A-Z0-9]+", token) if part]
    return parts[0] if parts else fallback


def _sync_missing_tree(source: Path, target: Path) -> None:
    if not source.exists():
        return
    try:
        if source.resolve() == target.resolve():
            return
    except Exception:  # noqa: BLE001
        pass
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        dest = target / relative
        if path.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            continue
        shutil.copy2(path, dest)


def _ensure_runtime_assets(
    *,
    runtime_root: Path,
    asset_root: Path,
    alpha_lab_root: Path | None,
) -> None:
    _sync_missing_tree(asset_root / "ops" / "confinia", runtime_root / "ops" / "confinia")
    if alpha_lab_root is not None:
        _sync_missing_tree(asset_root / "alpha-lab" / "config", alpha_lab_root / "config")


def _upsert_env_file(path: Path, assignments: Dict[str, str]) -> None:
    lines = []
    existing: Dict[str, str] = {}
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                lines.append(raw_line)
                continue
            key, value = raw_line.split("=", 1)
            existing[key.strip()] = value.strip()
    for key, value in assignments.items():
        existing[str(key)] = str(value)
    rendered = [line for line in lines if line.strip() and "=" not in line]
    if rendered:
        rendered.append("")
    for key in sorted(existing):
        rendered.append(f'{key}="{existing[key]}"')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")
    path.chmod(0o600)


def _set_guardian_service(raw_program: Dict[str, Any], *, name: str, values: Dict[str, Any]) -> None:
    guardian = dict(raw_program.get("guardian") or {})
    services = [dict(row) for row in list(guardian.get("services") or [])]
    for idx, row in enumerate(services):
        if str(row.get("name") or "").strip() == name:
            merged = dict(row)
            merged.update(values)
            services[idx] = merged
            guardian["services"] = services
            raw_program["guardian"] = guardian
            return
    services.append(dict(values))
    guardian["services"] = services
    raw_program["guardian"] = guardian


def _clear_secret_refs(
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any],
    *,
    profile_name: str,
) -> None:
    for section_name in ("market_core", "market_indicator", "macro", "options"):
        section = dict(raw_data_sources.get(section_name) or {})
        section.pop("dsn_secret_ref", None)
        raw_data_sources[section_name] = section

    position_backend = dict(raw_data_sources.get("position_backend") or {})
    position_backend.pop("token_secret_ref", None)
    raw_data_sources["position_backend"] = position_backend

    agent_runtime = dict(raw_program.get("agent_runtime") or {})
    profiles = dict(agent_runtime.get("profiles") or {})
    profile = dict(profiles.get(profile_name) or {})
    profile.pop("api_key_secret_ref", None)
    profiles[profile_name] = profile
    agent_runtime["profiles"] = profiles
    raw_program["agent_runtime"] = agent_runtime


def _apply_onboarding_flow_defaults(
    raw_program: Dict[str, Any],
    *,
    flow: str,
) -> None:
    if str(flow or "").strip().lower() != "quickstart":
        return
    for section_name in ("guardian", "research_jobs", "frontier", "quant_engineering"):
        section = dict(raw_program.get(section_name) or {})
        section["enabled"] = False
        raw_program[section_name] = section


def _wire_alpha_lab_paths(
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any],
    *,
    runtime_root: Path,
    alpha_lab_root: Path,
    alpha_lab_config_path: Path,
) -> None:
    alpha_lab_exec = current_alpha_lab_executable().resolve()
    research_jobs = dict(raw_program.get("research_jobs") or {})
    research_jobs["alpha_lab_executable"] = str(alpha_lab_exec)
    research_jobs["alpha_lab_config_path"] = str(alpha_lab_config_path.resolve())
    research_jobs["alpha_lab_runtime_root"] = str((alpha_lab_root / "service_runtime").resolve())
    research_jobs["alpha_lab_venv_dir"] = str(alpha_lab_exec.parent.parent)
    raw_program["research_jobs"] = research_jobs

    alpha_lab = dict(raw_data_sources.get("alpha_lab") or {})
    alpha_lab["enabled"] = True
    alpha_lab["latest_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "latest_lab.json").resolve())
    alpha_lab["latest_research_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "latest_research.json").resolve())
    alpha_lab["health_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve())
    raw_data_sources["alpha_lab"] = alpha_lab

    _set_guardian_service(
        raw_program,
        name="alpha_lab",
        values={
            "name": "alpha_lab",
            "enabled": True,
            "mode": "file_json",
            "health_path": str((alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve()),
            "stale_ms": 900000,
            "allow_restart": True,
        },
    )


def _normalize_program_seed(
    raw_program: Dict[str, Any],
    *,
    runtime_root: Path,
    data_sources_path: Path,
) -> None:
    prompting = dict(raw_program.get("prompting") or {})
    for key, value in list(prompting.items()):
        if not key.endswith("_path"):
            continue
        prompting[key] = _normalize_config_path(value)
    if prompting:
        raw_program["prompting"] = prompting

    notifier = dict(raw_program.get("notifier") or {})
    notifier["data_sources_path"] = str(data_sources_path.resolve())
    raw_program["notifier"] = notifier
    runtime = dict(raw_program.get("runtime") or {})
    runtime["root_dir"] = str(runtime_root.resolve())
    raw_program["runtime"] = runtime

    guardian = dict(raw_program.get("guardian") or {})
    services = []
    for row in list(guardian.get("services") or []):
        item = dict(row)
        health_path = str(item.get("health_path") or "").strip()
        if item.get("name") == "confinia":
            item["health_path"] = "var/health/hl_confinia_health.json"
        elif item.get("name") == "confinia_research_jobs":
            item["health_path"] = "var/health/hl_confinia_research_jobs_health.json"
        elif health_path:
            item["health_path"] = _normalize_config_path(health_path)
        services.append(item)
    if services:
        guardian["services"] = services
        raw_program["guardian"] = guardian


def _capture_runtime_support_env(
    *,
    path: Path,
    assignments: Dict[str, str],
) -> list[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("", encoding="utf-8")
        path.chmod(0o600)
    if assignments:
        _upsert_env_file(path, assignments)
    return sorted(str(key) for key in assignments)


def _env_file_keys(path: Path) -> set[str]:
    if not path.exists():
        return set()
    keys: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _ = raw_line.split("=", 1)
        keys.add(key.strip())
    return keys


def _materialize_secret_refs(
    *,
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any],
    secret_backend: str,
    secret_file_path: Path,
    inline_values: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    chosen_backend = str(secret_backend or "auto").strip().lower() or "auto"
    if chosen_backend == "auto":
        chosen_backend = default_secret_backend()
    home = resolve_home()
    refs: Dict[str, str] = {}
    inline = {str(key): str(value or "").strip() for key, value in dict(inline_values or {}).items()}

    def remember(ref_key: str, *, secret_name: str, raw_value: str, env_name: str | None = None) -> str | None:
        value = str(raw_value or "").strip()
        if not value:
            return None
        ref = store_secret(
            name=secret_name,
            value=value,
            backend=chosen_backend,
            home=home,
            file_path=secret_file_path,
            env_name=env_name,
        )
        if ref:
            refs[ref_key] = ref
        return ref

    for section_name, secret_name in (
        ("market_core", "market_core_dsn"),
        ("market_indicator", "market_indicator_dsn"),
        ("macro", "macro_dsn"),
        ("options", "options_dsn"),
    ):
        section = dict(raw_data_sources.get(section_name) or {})
        env_name = str(section.get("dsn_env") or "").strip()
        if env_name:
            ref = remember(
                f"{section_name}.dsn",
                secret_name=secret_name,
                raw_value=inline.get(f"{section_name}.dsn") or os.environ.get(env_name, ""),
                env_name=env_name,
            )
            if ref:
                section["dsn_secret_ref"] = ref
                raw_data_sources[section_name] = section

    position_backend = dict(raw_data_sources.get("position_backend") or {})
    token_env = str(position_backend.get("token_env") or "").strip()
    if token_env:
        ref = remember(
            "position_backend.token",
            secret_name="position_backend_token",
            raw_value=inline.get("position_backend.token") or os.environ.get(token_env, ""),
            env_name=token_env,
        )
        if ref:
            position_backend["token_secret_ref"] = ref
            raw_data_sources["position_backend"] = position_backend

    default_profile = str((raw_program.get("agent_runtime") or {}).get("default_profile") or "").strip()
    runtime_profile = (((raw_program.get("agent_runtime") or {}).get("profiles") or {}).get(default_profile) or {})
    env_key = str(runtime_profile.get("env_key") or "").strip()
    if env_key:
        ref = remember(
            f"agent_runtime.{default_profile}.api_key",
            secret_name=f"runtime_{default_profile}_api_key",
            raw_value=inline.get(f"agent_runtime.{default_profile}.api_key") or os.environ.get(env_key, ""),
            env_name=env_key,
        )
        if ref:
            runtime_profile["api_key_secret_ref"] = ref
            raw_program.setdefault("agent_runtime", {}).setdefault("profiles", {})[default_profile] = runtime_profile

    notifier = dict(raw_program.get("notifier") or {})
    for env_name, secret_name, field_name, inline_key in (
        ("TELEGRAM_BOT_TOKEN", "telegram_bot_token", "telegram_token_secret_ref", "telegram_bot_token"),
        ("TELEGRAM_CHAT_ID", "telegram_chat_id", "telegram_chat_id_secret_ref", "telegram_chat_id"),
    ):
        ref = remember(
            f"notifier.{field_name}",
            secret_name=secret_name,
            raw_value=inline.get(f"notifier.{inline_key}") or inline.get(f"notifier.{field_name}") or os.environ.get(env_name, ""),
            env_name=env_name,
        )
        if ref:
            notifier[field_name] = ref
    raw_program["notifier"] = notifier
    return {"backend": chosen_backend, "refs": refs}


def _materialize_alpha_lab_runtime(
    *,
    alpha_lab_root: Path,
    source_alpha_lab_root: Path,
    profile: Dict[str, Any],
    env_path: Path,
) -> Dict[str, str]:
    source_path = source_alpha_lab_root / "config" / "alpha_lab.toml"
    if not source_path.exists():
        raise RuntimeError(f"alpha-lab config missing: {source_path}")
    raw = _load_toml(source_path)
    data_cfg = dict(raw.get("data") or {})
    data_cfg["exchange"] = str(profile["exchange_id"])
    data_cfg["symbol"] = str(profile["price_symbol"])
    raw["data"] = data_cfg
    charter = dict(raw.get("research_charter") or {})
    charter["title"] = f"Continuous {profile['asset_label']} Event-Conditioned Strategy Research"
    charter["objective"] = (
        f"Continuously discover, test, keep, discard, promote, and retire conditioned event-level {profile['asset_label']} "
        "strategy sleeves over all available market, options, macro, and feature context."
    )
    raw["research_charter"] = charter
    raw["domain"] = {
        "asset_label": profile["asset_label"],
        "asset_code": profile["asset_code"],
        "asset_scope": profile["asset_scope"],
        "perp_label": profile["perp_label"],
        "options_label": profile["options_label"],
        "put_structure_label": profile["put_structure_label"],
        "call_structure_label": profile["call_structure_label"],
    }
    target_path = alpha_lab_root / "config" / "alpha_lab.domain.toml"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(render_toml_document(raw), encoding="utf-8")
    _upsert_env_file(
        env_path,
        {
            "ALPHA_LAB_CONFIG": str(target_path.resolve()),
            "ALPHA_LAB_ROOT": str(alpha_lab_root.resolve()),
            "ALPHA_LAB_RUNTIME_ROOT": str((alpha_lab_root / "service_runtime").resolve()),
        },
    )
    return {
        "config_path": str(target_path),
        "env_path": str(env_path),
    }


def onboard_runtime(
    *,
    program_path: Path,
    data_sources_path: Path,
    runtime_root: Path | None = None,
    flow: str | None = None,
    profile_name: str | None = None,
    provider_mode: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    env_key: str | None = None,
    runtime_api_key: str | None = None,
    oss_provider: str | None = None,
    notifier_secret_env_path: str | None = None,
    notifier_enabled: bool | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    secret_backend: str | None = None,
    clear_secret_refs: bool = False,
    interactive: bool = False,
    asset_label: str | None = None,
    price_symbol: str | None = None,
    exchange_id: str | None = None,
    position_backend_label: str | None = None,
    perp_label: str | None = None,
    options_label: str | None = None,
    put_structure_label: str | None = None,
    call_structure_label: str | None = None,
    alpha_lab_root: str | None = None,
    alpha_lab_enabled: bool | None = None,
    market_core_dsn_env: str | None = None,
    market_core_dsn: str | None = None,
    market_indicator_dsn_env: str | None = None,
    market_indicator_dsn: str | None = None,
    macro_enabled: bool | None = None,
    macro_dsn_env: str | None = None,
    macro_dsn: str | None = None,
    options_enabled: bool | None = None,
    options_dsn_env: str | None = None,
    options_dsn: str | None = None,
    options_health_json_path: str | None = None,
    position_backend_enabled: bool | None = None,
    position_backend_base_url: str | None = None,
    position_backend_token_env: str | None = None,
    position_backend_token: str | None = None,
) -> Dict[str, Any]:
    resolved_runtime_root = _runtime_root(program_path, explicit_root=runtime_root)
    asset_root = _asset_root(resolved_runtime_root)
    selected_flow = str(flow or "quickstart").strip().lower() or "quickstart"
    program_example = asset_root / "ops" / "confinia" / "config" / "program.example.toml"
    data_sources_example = asset_root / "ops" / "confinia" / "config" / "data_sources.example.toml"
    shared_env_path = program_path.parent / "runtime.env"
    secret_file_path = program_path.parent / "secrets.env"

    raw_program = _load_or_template(program_path, program_example)
    raw_data_sources = _load_or_template(data_sources_path, data_sources_example)
    _ensure_runtime_assets(
        runtime_root=resolved_runtime_root,
        asset_root=asset_root,
        alpha_lab_root=(Path(str(alpha_lab_root)).expanduser().resolve() if alpha_lab_root else (resolved_runtime_root / "alpha-lab")),
    )
    _normalize_program_seed(
        raw_program,
        runtime_root=resolved_runtime_root,
        data_sources_path=data_sources_path,
    )
    _apply_onboarding_flow_defaults(raw_program, flow=selected_flow)

    chosen_profile = str(profile_name or raw_program.get("agent_runtime", {}).get("default_profile") or "openai_auth").strip()
    chosen_mode = str(provider_mode or ((raw_program.get("agent_runtime", {}).get("profiles", {}) or {}).get(chosen_profile, {}) or {}).get("provider_mode") or "openai_auth").strip()

    program_data = dict(raw_program.get("data") or {})
    domain_cfg = build_domain_profile(raw_program=raw_program, raw_data_sources=raw_data_sources)
    market_core = dict(raw_data_sources.get("market_core") or {})
    market_indicator = dict(raw_data_sources.get("market_indicator") or {})
    macro = dict(raw_data_sources.get("macro") or {})
    options = dict(raw_data_sources.get("options") or {})
    position_backend = dict(raw_data_sources.get("position_backend") or {})
    alpha_lab_cfg = dict(raw_data_sources.get("alpha_lab") or {})
    bundled_alpha_lab_root = asset_root / "alpha-lab"
    default_alpha_lab_root = resolved_runtime_root / "alpha-lab"
    if not alpha_lab_root and (
        (default_alpha_lab_root / "config" / "alpha_lab.toml").exists()
        or (bundled_alpha_lab_root / "config" / "alpha_lab.toml").exists()
    ):
        alpha_lab_root = str(default_alpha_lab_root)
        alpha_lab_cfg["enabled"] = True

    if interactive:
        chosen_profile = _prompt("Runtime profile name", default=chosen_profile)
        chosen_mode = _prompt("Provider mode (openai_auth/openai_compatible/oss)", default=chosen_mode)
        domain_cfg["asset_label"] = _prompt("Primary asset label", default=asset_label or str(domain_cfg.get("asset_label") or "PRIMARY"))
        domain_cfg["price_symbol"] = _prompt("Primary price symbol", default=price_symbol or str(domain_cfg.get("price_symbol") or f"{domain_cfg['asset_label']}-USD"))
        domain_cfg["exchange_id"] = _prompt("Primary exchange id", default=exchange_id or str(domain_cfg.get("exchange_id") or "primary"))
        domain_cfg["position_backend_label"] = _prompt(
            "Position backend label",
            default=position_backend_label or str(domain_cfg.get("position_backend_label") or "Position Backend"),
        )
        domain_cfg["perp_label"] = _prompt("Perpetual expression id", default=perp_label or str(domain_cfg.get("perp_label") or ""))
        domain_cfg["options_label"] = _prompt("Options expression id", default=options_label or str(domain_cfg.get("options_label") or ""))
        domain_cfg["put_structure_label"] = _prompt(
            "Protective put structure id",
            default=put_structure_label or str(domain_cfg.get("put_structure_label") or ""),
        )
        domain_cfg["call_structure_label"] = _prompt(
            "Protective call structure id",
            default=call_structure_label or str(domain_cfg.get("call_structure_label") or ""),
        )
        market_core["dsn_env"] = _prompt("Core market DSN env var", default=str(market_core.get("dsn_env") or "CONFINIA_PRIMARY_TIMESERIES_DSN"))
        market_indicator["dsn_env"] = _prompt(
            "Indicator/context DSN env var",
            default=str(market_indicator.get("dsn_env") or "CONFINIA_CONTEXT_TIMESERIES_DSN"),
        )
        enable_macro = _prompt_bool("Enable macro source", default=bool(macro.get("enabled", False)))
        macro["enabled"] = enable_macro
        macro["required"] = enable_macro
        if enable_macro:
            macro["dsn_env"] = _prompt("Macro DSN env var", default=str(macro.get("dsn_env") or "CONFINIA_MACRO_CONTEXT_DSN"))
        enable_options = _prompt_bool("Enable options source", default=bool(options.get("enabled", False)))
        options["enabled"] = enable_options
        options["required"] = enable_options
        if enable_options:
            options["dsn_env"] = _prompt("Options DSN env var", default=str(options.get("dsn_env") or "CONFINIA_DERIVATIVES_CONTEXT_DSN"))
            options["health_json_path"] = _prompt("Options health JSON path", default=str(options.get("health_json_path") or ""))
        enable_position_backend = _prompt_bool("Enable external position backend", default=bool(position_backend.get("enabled", False)))
        position_backend["enabled"] = enable_position_backend
        position_backend["required"] = enable_position_backend
        if enable_position_backend:
            position_backend["base_url"] = _prompt("Position backend base URL", default=str(position_backend.get("base_url") or "http://127.0.0.1:8080"))
            position_backend["token_env"] = _prompt(
                "Position backend token env var",
                default=str(position_backend.get("token_env") or "CONFINIA_POSITION_BACKEND_TOKEN"),
            )
        enable_alpha_lab = _prompt_bool(
            "Enable alpha-lab integration",
            default=bool(alpha_lab_cfg.get("enabled", False) or alpha_lab_root),
        )
        alpha_lab_cfg["enabled"] = enable_alpha_lab
        if enable_alpha_lab:
            alpha_lab_root = _prompt("Alpha-lab runtime root", default=alpha_lab_root or str(default_alpha_lab_root))
        else:
            alpha_lab_root = None
            _set_guardian_service(
                raw_program,
                name="alpha_lab",
                values={
                    "name": "alpha_lab",
                    "enabled": False,
                    "mode": "file_json",
                },
            )
        if chosen_mode == "oss":
            oss_provider = _prompt("Local provider (ollama/lmstudio)", default=oss_provider or "ollama")
            model = _prompt("Default model", default=model or "qwen3-coder")
            base_url = _prompt("Base URL", default=base_url or ("http://127.0.0.1:11434" if (oss_provider or "ollama") == "ollama" else "http://127.0.0.1:1234"))
        elif chosen_mode == "openai_compatible":
            model = _prompt("Default model", default=model or "")
            base_url = _prompt("Base URL", default=base_url or "")
            env_key = _prompt("API key env var", default=env_key or "")
        else:
            model = _prompt("Default model", default=model or "gpt-5.4")
        notifier_secret_env_path = _prompt(
            "Secret file path",
            default=notifier_secret_env_path or str(resolve_home().secrets_env_path),
        )
        notifier_enabled = _prompt_bool("Enable Telegram operator alerts", default=bool((raw_program.get("notifier") or {}).get("enabled", False)))
        if notifier_enabled:
            telegram_bot_token = _prompt("Telegram bot token", default=telegram_bot_token or "")
            telegram_chat_id = _prompt(
                "Telegram chat id (optional; leave blank to auto-discover after you DM the bot)",
                default=telegram_chat_id or "",
            )
        secret_backend = _prompt("Secret backend (auto/keychain/file/env)", default=secret_backend or "auto")

    if alpha_lab_root not in (None, ""):
        alpha_lab_cfg["enabled"] = True
    elif bool(alpha_lab_cfg.get("enabled", False)):
        alpha_lab_root = str(default_alpha_lab_root)

    if price_symbol not in (None, "") and asset_label in (None, ""):
        asset_label = _derive_asset_label(str(price_symbol), fallback=str(domain_cfg.get("asset_label") or "PRIMARY"))

    for key, value in {
        "asset_label": asset_label,
        "price_symbol": price_symbol,
        "exchange_id": exchange_id,
        "position_backend_label": position_backend_label,
        "perp_label": perp_label,
        "options_label": options_label,
        "put_structure_label": put_structure_label,
        "call_structure_label": call_structure_label,
    }.items():
        if value not in (None, ""):
            domain_cfg[key] = str(value)

    if market_core_dsn_env not in (None, ""):
        market_core["dsn_env"] = str(market_core_dsn_env)
    if market_indicator_dsn_env not in (None, ""):
        market_indicator["dsn_env"] = str(market_indicator_dsn_env)

    if macro_enabled is not None:
        macro["enabled"] = bool(macro_enabled)
        macro["required"] = bool(macro_enabled)
    if macro_dsn_env not in (None, ""):
        macro["dsn_env"] = str(macro_dsn_env)

    if options_enabled is not None:
        options["enabled"] = bool(options_enabled)
        options["required"] = bool(options_enabled)
    if options_dsn_env not in (None, ""):
        options["dsn_env"] = str(options_dsn_env)
    if options_health_json_path not in (None, ""):
        options["health_json_path"] = str(options_health_json_path)

    if position_backend_enabled is not None:
        position_backend["enabled"] = bool(position_backend_enabled)
        position_backend["required"] = bool(position_backend_enabled)
    if position_backend_base_url not in (None, ""):
        position_backend["base_url"] = str(position_backend_base_url)
    if position_backend_token_env not in (None, ""):
        position_backend["token_env"] = str(position_backend_token_env)

    if alpha_lab_enabled is not None:
        alpha_lab_cfg["enabled"] = bool(alpha_lab_enabled)
        if not alpha_lab_enabled:
            alpha_lab_root = None

    # Rebuild derived ids after any overrides.
    raw_program["data"] = program_data
    raw_data_sources["market_core"] = market_core
    raw_data_sources["market_indicator"] = market_indicator
    raw_data_sources["macro"] = macro
    raw_data_sources["options"] = options
    raw_data_sources["position_backend"] = position_backend
    raw_data_sources["alpha_lab"] = alpha_lab_cfg
    raw_program["domain"] = domain_cfg
    domain_cfg = build_domain_profile(raw_program=raw_program, raw_data_sources=raw_data_sources)

    program_data["symbol"] = str(domain_cfg["asset_label"])
    market_core["symbol"] = str(domain_cfg["price_symbol"])
    market_indicator["symbol"] = str(domain_cfg["price_symbol"])
    raw_program["data"] = program_data
    raw_program["domain"] = domain_cfg
    raw_data_sources["market_core"] = market_core
    raw_data_sources["market_indicator"] = market_indicator

    agent_runtime = dict(raw_program.get("agent_runtime") or {})
    profiles = dict(agent_runtime.get("profiles") or {})
    profile = dict(profiles.get(chosen_profile) or {})
    profile.update(
        {
            "backend": "codex_cli",
            "provider_mode": chosen_mode,
            "codex_bin": str(profile.get("codex_bin") or "codex"),
        }
    )
    if model:
        profile["model"] = str(model)
    if chosen_mode == "oss":
        provider = str(oss_provider or profile.get("oss_provider") or "ollama").strip()
        profile["oss_provider"] = provider
        profile["base_url"] = str(base_url or profile.get("base_url") or ("http://127.0.0.1:11434" if provider == "ollama" else "http://127.0.0.1:1234"))
        profile["health_url"] = str(profile.get("health_url") or (f"{profile['base_url'].rstrip('/')}/api/tags" if provider == "ollama" else f"{profile['base_url'].rstrip('/')}/v1/models"))
    elif chosen_mode == "openai_compatible":
        if base_url:
            profile["base_url"] = str(base_url)
        if env_key:
            profile["env_key"] = str(env_key)
        profile["wire_api"] = str(profile.get("wire_api") or "responses")
    else:
        for key in ("base_url", "env_key", "wire_api", "oss_provider", "health_url"):
            profile.pop(key, None)
    profiles[chosen_profile] = profile
    agent_runtime["default_backend"] = "codex_cli"
    agent_runtime["default_profile"] = chosen_profile
    agent_runtime["profiles"] = profiles
    agent_runtime.setdefault("role_profiles", {})
    agent_runtime.setdefault("control", {"host": "127.0.0.1", "port": 8765, "open_browser": True})
    raw_program["agent_runtime"] = agent_runtime
    if clear_secret_refs:
        _clear_secret_refs(raw_program, raw_data_sources, profile_name=chosen_profile)

    notifier = dict(raw_program.get("notifier") or {})
    notifier_path = Path(str(notifier_secret_env_path or secret_file_path)).expanduser()
    notifier["secret_env_path"] = str(notifier_path.resolve())
    if notifier_enabled is not None:
        notifier["enabled"] = bool(notifier_enabled)
    raw_program["notifier"] = notifier

    overlay = materialize_domain_overlay(
        runtime_root=resolved_runtime_root,
        kernel_root=asset_root,
        raw_program=raw_program,
        raw_data_sources=raw_data_sources,
    )

    alpha_lab_runtime = None
    resolved_alpha_lab_root = Path(str(alpha_lab_root)).expanduser().resolve() if alpha_lab_root else None
    if bool(raw_data_sources.get("alpha_lab", {}).get("enabled", False)) and resolved_alpha_lab_root is not None:
        source_alpha_lab_root = (
            resolved_alpha_lab_root
            if (resolved_alpha_lab_root / "config" / "alpha_lab.toml").exists()
            else bundled_alpha_lab_root.resolve()
        )
        alpha_lab_runtime = _materialize_alpha_lab_runtime(
            alpha_lab_root=resolved_alpha_lab_root,
            source_alpha_lab_root=source_alpha_lab_root,
            profile=overlay["profile"],
            env_path=shared_env_path,
        )
        _wire_alpha_lab_paths(
            raw_program,
            raw_data_sources,
            runtime_root=resolved_runtime_root,
            alpha_lab_root=resolved_alpha_lab_root,
            alpha_lab_config_path=Path(alpha_lab_runtime["config_path"]),
        )
    else:
        alpha_lab_cfg["enabled"] = False
        raw_data_sources["alpha_lab"] = alpha_lab_cfg
        _set_guardian_service(
            raw_program,
            name="alpha_lab",
            values={
                "name": "alpha_lab",
                "enabled": False,
                "mode": "file_json",
            },
        )

    program_path.parent.mkdir(parents=True, exist_ok=True)
    data_sources_path.parent.mkdir(parents=True, exist_ok=True)
    inline_secret_values = {
        "market_core.dsn": str(market_core_dsn or ""),
        "market_indicator.dsn": str(market_indicator_dsn or ""),
        "macro.dsn": str(macro_dsn or ""),
        "options.dsn": str(options_dsn or ""),
        "position_backend.token": str(position_backend_token or ""),
        f"agent_runtime.{chosen_profile}.api_key": str(runtime_api_key or ""),
        "notifier.telegram_bot_token": str(telegram_bot_token or ""),
        "notifier.telegram_chat_id": str(telegram_chat_id or ""),
    }
    secret_manifest = _materialize_secret_refs(
        raw_program=raw_program,
        raw_data_sources=raw_data_sources,
        secret_backend=str(secret_backend or "auto"),
        secret_file_path=notifier_path,
        inline_values=inline_secret_values,
    )
    program_path.write_text(render_toml_document(raw_program), encoding="utf-8")
    data_sources_path.write_text(render_toml_document(raw_data_sources), encoding="utf-8")
    support_env = {}
    if shared_env_path.exists():
        support_env["CONFINIA_RUNTIME_ENV_READY"] = "1"
    captured_env = _capture_runtime_support_env(
        path=shared_env_path,
        assignments=support_env,
    )
    available_env_keys = set(captured_env) | _env_file_keys(shared_env_path)

    program = load_program(program_path)
    data_sources = load_data_sources(data_sources_path)
    health = runtime_health(program)
    notifier_cfg = dict(program.notifier or {})
    source_env_checks = [
        ("market_core", data_sources.market_core, True),
        ("market_indicator", data_sources.market_indicator, True),
        ("macro", data_sources.macro, bool(data_sources.macro.get("enabled", True) and data_sources.macro.get("required", False))),
        ("options", data_sources.options, bool(data_sources.options.get("enabled", True) and data_sources.options.get("required", False))),
    ]
    env_presence = {
        "runtime_env_path_exists": shared_env_path.exists(),
        "secret_store_ready": bool(secret_manifest["refs"]) or secret_manifest["backend"] == "env",
        "secret_backend": secret_manifest["backend"],
    }
    missing_envs = []
    for name, cfg, required in source_env_checks:
        env_name = str(cfg.get("dsn_env") or "")
        present = bool(str(cfg.get("dsn_secret_ref") or "").strip()) or bool(os.environ.get(env_name) or env_name in available_env_keys)
        env_presence[name] = present
        if required and not present:
            missing_envs.append(env_name or name)
    notifier_mode = (
        "disabled"
        if not bool(notifier_cfg.get("enabled", False))
        else ("env" if str(secret_manifest["backend"] or "").strip() == "env" else "secure")
    )
    notifier_token_ready = bool(
        str(notifier_cfg.get("telegram_token_secret_ref") or "").strip()
        or os.environ.get("TELEGRAM_BOT_TOKEN")
    )
    notifier_chat_ready = bool(
        str(notifier_cfg.get("telegram_chat_id_secret_ref") or "").strip()
        or os.environ.get("TELEGRAM_CHAT_ID")
    )
    return {
        "program_path": str(program_path),
        "data_sources_path": str(data_sources_path),
        "runtime_root": str(resolved_runtime_root),
        "runtime_env_path": str(shared_env_path),
        "flow": selected_flow,
        "runtime_profile": chosen_profile,
        "provider_mode": chosen_mode,
        "runtime_health": health,
        "env_presence": env_presence,
        "missing_envs": missing_envs,
        "ready_for_preflight": bool(health.get("ok")) and not missing_envs,
        "domain_profile": dict(overlay["profile"]),
        "domain_profile_path": overlay["profile_path"],
        "domain_generated_root": overlay["generated_root"],
        "domain_manifest_path": overlay["manifest_path"],
        "captured_env_keys": captured_env,
        "captured_secret_refs": dict(secret_manifest["refs"]),
        "secret_backend": secret_manifest["backend"],
        "alpha_lab_runtime": alpha_lab_runtime,
        "notifier_setup": {
            "enabled": bool(notifier_cfg.get("enabled", False)),
            "mode": notifier_mode,
            "token_configured": notifier_token_ready,
            "chat_id_configured": notifier_chat_ready,
            "chat_id_discovery_pending": bool(notifier_cfg.get("enabled", False)) and not notifier_chat_ready,
        },
    }


def _symbol_validator(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return "A symbol is required."
    if not any(ch.isalnum() for ch in text):
        return "Enter a symbol like BTC-USD."
    return None


def _url_validator(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return "A URL is required."
    if "://" not in text:
        return "Enter a full URL like http://127.0.0.1:8080."
    return None


def _profile_name_for_provider(
    *,
    selected_provider: str,
    current_profile_name: str,
    current_provider_mode: str,
) -> str:
    if selected_provider == "openai_auth" and current_provider_mode == "openai_auth" and current_profile_name:
        return current_profile_name
    if selected_provider == "openai_compatible" and current_provider_mode == "openai_compatible" and current_profile_name:
        return current_profile_name
    if selected_provider == "local_ollama" and current_provider_mode == "oss" and current_profile_name:
        return current_profile_name
    if selected_provider == "openai_compatible":
        return "gateway"
    if selected_provider == "local_ollama":
        return "local_ollama"
    return "openai_auth"


def _data_footprint_value(*, macro_enabled: bool, options_enabled: bool) -> str:
    if options_enabled:
        return "core_macro_options"
    if macro_enabled:
        return "core_macro"
    return "core_only"


def _existing_secret_mode(
    *,
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any],
    profile_name: str,
) -> str:
    for section_name in ("market_core", "market_indicator", "macro", "options"):
        if str((raw_data_sources.get(section_name) or {}).get("dsn_secret_ref") or "").strip():
            return "secure"
    if str((raw_data_sources.get("position_backend") or {}).get("token_secret_ref") or "").strip():
        return "secure"
    profile = (((raw_program.get("agent_runtime") or {}).get("profiles") or {}).get(profile_name) or {})
    if str(profile.get("api_key_secret_ref") or "").strip():
        return "secure"
    return "env"


def run_onboarding_wizard(
    *,
    program_path: Path,
    data_sources_path: Path,
    runtime_root: Path | None = None,
    flow: str | None = None,
    prompter: OnboardingPrompter | None = None,
) -> Dict[str, Any]:
    wizard = prompter or OnboardingPrompter()
    resolved_runtime_root = _runtime_root(program_path, explicit_root=runtime_root)
    asset_root = _asset_root(resolved_runtime_root)
    program_example = asset_root / "ops" / "confinia" / "config" / "program.example.toml"
    data_sources_example = asset_root / "ops" / "confinia" / "config" / "data_sources.example.toml"
    raw_program = _load_or_template(program_path, program_example)
    raw_data_sources = _load_or_template(data_sources_path, data_sources_example)
    _normalize_program_seed(
        raw_program,
        runtime_root=resolved_runtime_root,
        data_sources_path=data_sources_path,
    )

    current_profile_name = str((raw_program.get("agent_runtime") or {}).get("default_profile") or "openai_auth").strip() or "openai_auth"
    current_profile = (((raw_program.get("agent_runtime") or {}).get("profiles") or {}).get(current_profile_name) or {})
    current_provider_mode = str(current_profile.get("provider_mode") or "openai_auth").strip() or "openai_auth"
    domain_cfg = build_domain_profile(raw_program=raw_program, raw_data_sources=raw_data_sources)
    existing_config = program_path.exists() or data_sources_path.exists()

    wizard.note(
        "Confinia onboarding writes a real supervised desk runtime: configs, domain overlays, alpha-lab wiring, and secret refs.",
        "Confinia Onboard",
    )
    if existing_config:
        wizard.note(
            "\n".join(
                [
                f"Program config: {program_path}",
                f"Data sources:  {data_sources_path}",
                "",
                "Existing values are used as defaults. Blank secret prompts keep current stored secrets.",
                ]
            ),
            "Existing Config",
        )

    selected_flow = str(flow or "").strip().lower()
    if selected_flow not in {"quickstart", "advanced"}:
        selected_flow = wizard.select(
            "Setup mode",
            options=[
                MenuOption(
                    "quickstart",
                    "Quickstart",
                    "Recommended. Keeps the real desk but disables advanced daemons and quant engineering until after first success.",
                ),
                MenuOption(
                    "advanced",
                    "Advanced",
                    "Expose more knobs and keep more of the example runtime shape intact.",
                ),
            ],
            default="quickstart",
        )

    selected_provider = wizard.select(
        "Runtime provider",
        options=[
            MenuOption("openai_auth", "OpenAI Auth", "Recommended. Uses the built-in Codex/OpenAI auth flow."),
            MenuOption("openai_compatible", "OpenAI-Compatible", "Use a custom Responses-compatible base URL and API key."),
            *(
                [MenuOption("local_ollama", "Local Ollama", "Advanced. Uses a local OSS model via Ollama.")]
                if selected_flow == "advanced"
                else []
            ),
        ],
        default="openai_auth" if current_provider_mode == "openai_auth" else (
            "openai_compatible" if current_provider_mode == "openai_compatible" else "openai_auth"
        ),
    )
    profile_name = _profile_name_for_provider(
        selected_provider=selected_provider,
        current_profile_name=current_profile_name,
        current_provider_mode=current_provider_mode,
    )
    credential_mode = wizard.select(
        "Credential source",
        options=[
            MenuOption("secure", "Secure local store", "Recommended. Stores secrets via Confinia secret refs."),
            MenuOption("env", "Existing environment variables", "Reference env var names instead of storing values."),
        ],
        default=(
            _existing_secret_mode(raw_program=raw_program, raw_data_sources=raw_data_sources, profile_name=profile_name)
            if existing_config
            else "secure"
        ),
    )

    market_core = dict(raw_data_sources.get("market_core") or {})
    market_indicator = dict(raw_data_sources.get("market_indicator") or {})
    macro = dict(raw_data_sources.get("macro") or {})
    options = dict(raw_data_sources.get("options") or {})
    position_backend = dict(raw_data_sources.get("position_backend") or {})
    alpha_lab_cfg = dict(raw_data_sources.get("alpha_lab") or {})

    default_symbol = str(domain_cfg.get("price_symbol") or "").strip()
    if default_symbol == "PRIMARY-USD" and not existing_config:
        default_symbol = ""
    price_symbol = wizard.text(
        "Primary market symbol",
        default=default_symbol,
        validator=_symbol_validator,
    )

    default_asset_label = str(domain_cfg.get("asset_label") or "").strip()
    derived_asset_label = _derive_asset_label(price_symbol, fallback=default_asset_label or "PRIMARY")
    asset_label = (
        wizard.text("Primary asset label", default=derived_asset_label)
        if selected_flow == "advanced"
        else derived_asset_label
    )

    footprint = wizard.select(
        "Evidence footprint",
        options=[
            MenuOption("core_only", "Market + indicators", "Smallest viable research packet."),
            MenuOption("core_macro", "Market + indicators + macro", "Adds macro context."),
            MenuOption("core_macro_options", "Market + indicators + macro + options", "Fuller packet if you have the data."),
        ],
        default=_data_footprint_value(
            macro_enabled=bool(macro.get("enabled", False)),
            options_enabled=bool(options.get("enabled", False)),
        ),
    )
    macro_enabled = footprint in {"core_macro", "core_macro_options"}
    options_enabled = footprint == "core_macro_options"
    position_backend_enabled = wizard.confirm(
        "Enable external position backend?",
        default=bool(position_backend.get("enabled", False)),
    )

    alpha_lab_default = bool(alpha_lab_cfg.get("enabled", False)) or (asset_root / "alpha-lab" / "config" / "alpha_lab.toml").exists()
    alpha_lab_enabled = (
        wizard.confirm("Enable alpha-lab integration?", default=alpha_lab_default)
        if selected_flow == "advanced"
        else alpha_lab_default
    )
    alpha_lab_root = None
    if alpha_lab_enabled and selected_flow == "advanced":
        alpha_lab_root = wizard.text(
            "Alpha-lab runtime root",
            default=str((resolved_runtime_root / "alpha-lab").resolve()),
        )

    model = None
    base_url = None
    env_key = None
    runtime_api_key = None
    oss_provider = None
    if selected_provider == "openai_auth":
        if selected_flow == "advanced":
            model = wizard.select(
                "Default model",
                options=[
                    MenuOption("gpt-5.4", "gpt-5.4", "Recommended."),
                    MenuOption("gpt-5.4-mini", "gpt-5.4-mini", "Lower cost / smaller."),
                ],
                default=str(current_profile.get("model") or "gpt-5.4"),
            )
        else:
            model = str(current_profile.get("model") or "gpt-5.4")
    elif selected_provider == "openai_compatible":
        base_url = wizard.text(
            "Provider base URL",
            default=str(current_profile.get("base_url") or "http://127.0.0.1:4000/v1"),
            validator=_url_validator,
        )
        env_key = wizard.text(
            "API key env var name",
            default=str(current_profile.get("env_key") or "OPENAI_API_KEY"),
        )
        model = wizard.text(
            "Default model",
            default=str(current_profile.get("model") or "openai/gpt-5.4"),
        )
        if credential_mode == "secure":
            runtime_api_key = wizard.secret(
                "Provider API key (leave blank to keep current)",
                allow_blank=bool(str(current_profile.get("api_key_secret_ref") or "").strip()),
            )
    else:
        oss_provider = "ollama"
        base_url = wizard.text(
            "Ollama base URL",
            default=str(current_profile.get("base_url") or "http://127.0.0.1:11434"),
            validator=_url_validator,
        )
        model = wizard.text(
            "Default model",
            default=str(current_profile.get("model") or "qwen3-coder"),
        )

    market_core_dsn_env = str(market_core.get("dsn_env") or "CONFINIA_MARKET_CORE_DSN")
    market_indicator_dsn_env = str(market_indicator.get("dsn_env") or "CONFINIA_MARKET_INDICATOR_DSN")
    macro_dsn_env = str(macro.get("dsn_env") or "CONFINIA_MACRO_DSN")
    options_dsn_env = str(options.get("dsn_env") or "CONFINIA_OPTIONS_DSN")
    position_backend_token_env = str(position_backend.get("token_env") or "CONFINIA_POSITION_BACKEND_TOKEN")
    market_core_dsn = None
    market_indicator_dsn = None
    macro_dsn = None
    options_dsn = None
    position_backend_token = None
    position_backend_base_url = None

    if credential_mode == "env":
        market_core_dsn_env = wizard.text("Market core DSN env var", default=market_core_dsn_env)
        market_indicator_dsn_env = wizard.text("Indicator/context DSN env var", default=market_indicator_dsn_env)
        if macro_enabled:
            macro_dsn_env = wizard.text("Macro DSN env var", default=macro_dsn_env)
        if options_enabled:
            options_dsn_env = wizard.text("Options DSN env var", default=options_dsn_env)
        if position_backend_enabled:
            position_backend_token_env = wizard.text(
                "Position backend token env var",
                default=position_backend_token_env,
            )
    else:
        market_core_dsn = wizard.secret(
            "Market core DSN (leave blank to keep current)",
            allow_blank=bool(str(market_core.get("dsn_secret_ref") or "").strip()),
        )
        market_indicator_dsn = wizard.secret(
            "Indicator/context DSN (leave blank to keep current)",
            allow_blank=bool(str(market_indicator.get("dsn_secret_ref") or "").strip()),
        )
        if macro_enabled:
            macro_dsn = wizard.secret(
                "Macro DSN (leave blank to keep current)",
                allow_blank=bool(str(macro.get("dsn_secret_ref") or "").strip()),
            )
        if options_enabled:
            options_dsn = wizard.secret(
                "Options DSN (leave blank to keep current)",
                allow_blank=bool(str(options.get("dsn_secret_ref") or "").strip()),
            )

    if position_backend_enabled:
        position_backend_base_url = wizard.text(
            "Position backend base URL",
            default=str(position_backend.get("base_url") or "http://127.0.0.1:8080"),
            validator=_url_validator,
        )
        if credential_mode == "secure":
            position_backend_token = wizard.secret(
                "Position backend token (leave blank to keep current)",
                allow_blank=bool(str(position_backend.get("token_secret_ref") or "").strip()),
            )

    notifier_cfg = dict(raw_program.get("notifier") or {})
    notifier_enabled = wizard.confirm(
        "Enable Telegram operator alerts?",
        default=bool(notifier_cfg.get("enabled", False)),
    )
    telegram_bot_token = None
    telegram_chat_id = None
    if notifier_enabled:
        if credential_mode == "secure":
            telegram_bot_token = wizard.secret(
                "Telegram bot token (leave blank to keep current)",
                allow_blank=bool(str(notifier_cfg.get("telegram_token_secret_ref") or "").strip()),
            )
            telegram_chat_id = wizard.secret(
                "Telegram chat id (optional; leave blank to keep current or auto-discover)",
                allow_blank=True,
            )
        else:
            wizard.note(
                "\n".join(
                    [
                        "Confinia will read TELEGRAM_BOT_TOKEN from the environment.",
                        "TELEGRAM_CHAT_ID is optional. If it is unset, DM the bot once and the notifier can discover it.",
                    ]
                ),
                "Telegram Alerts",
            )

    return onboard_runtime(
        program_path=program_path,
        data_sources_path=data_sources_path,
        runtime_root=resolved_runtime_root,
        flow=selected_flow,
        profile_name=profile_name,
        provider_mode="oss" if selected_provider == "local_ollama" else selected_provider,
        model=model,
        base_url=base_url,
        env_key=env_key,
        runtime_api_key=runtime_api_key,
        oss_provider=oss_provider,
        notifier_enabled=notifier_enabled,
        telegram_bot_token=telegram_bot_token,
        telegram_chat_id=telegram_chat_id,
        secret_backend="env" if credential_mode == "env" else "file",
        clear_secret_refs=credential_mode == "env",
        asset_label=asset_label,
        price_symbol=price_symbol,
        alpha_lab_root=alpha_lab_root,
        alpha_lab_enabled=alpha_lab_enabled,
        market_core_dsn_env=market_core_dsn_env,
        market_core_dsn=market_core_dsn,
        market_indicator_dsn_env=market_indicator_dsn_env,
        market_indicator_dsn=market_indicator_dsn,
        macro_enabled=macro_enabled,
        macro_dsn_env=macro_dsn_env,
        macro_dsn=macro_dsn,
        options_enabled=options_enabled,
        options_dsn_env=options_dsn_env,
        options_dsn=options_dsn,
        options_health_json_path=str(options.get("health_json_path") or ""),
        position_backend_enabled=position_backend_enabled,
        position_backend_base_url=position_backend_base_url,
        position_backend_token_env=position_backend_token_env,
        position_backend_token=position_backend_token,
    )


def render_onboarding_summary(payload: Dict[str, Any]) -> str:
    managed_install = infer_install_root() is not None
    alpha_lab_run_cmd = (
        f"alpha-lab run-once --config {payload.get('alpha_lab_runtime', {}).get('config_path')}"
        if managed_install
        else f"uv run --directory alpha-lab alpha-lab run-once --config {payload.get('alpha_lab_runtime', {}).get('config_path')}"
    )
    preflight_cmd = (
        f"confinia preflight --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
        if managed_install
        else f"uv run confinia preflight --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
    )
    cycle_cmd = (
        f"confinia run cycle --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
        if managed_install
        else f"uv run confinia run cycle --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
    )
    notifier_install_cmd = (
        f"confinia services install notifier --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
        if managed_install
        else f"uv run confinia services install notifier --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
    )
    notifier_start_cmd = (
        f"confinia services start notifier --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
        if managed_install
        else f"uv run confinia services start notifier --program {payload.get('program_path')} --data-sources {payload.get('data_sources_path')}"
    )
    runtime_health = dict(payload.get("runtime_health") or {})
    profiles = list(runtime_health.get("profiles") or [])
    notifier_setup = dict(payload.get("notifier_setup") or {})
    profile_row = next(
        (row for row in profiles if str(row.get("profile_name") or "") == str(payload.get("runtime_profile") or "")),
        None,
    )
    lines = [
        "Confinia onboarding complete",
        "",
        f"Flow: {payload.get('flow') or '-'}",
        f"Program config: {payload.get('program_path') or '-'}",
        f"Data sources:   {payload.get('data_sources_path') or '-'}",
        f"Runtime root:   {payload.get('runtime_root') or '-'}",
        f"Profile:        {payload.get('runtime_profile') or '-'}",
        f"Provider mode:  {payload.get('provider_mode') or '-'}",
    ]
    if profile_row:
        lines.append(
            "Runtime health: "
            f"{'ok' if profile_row.get('ok') else 'needs attention'}"
            + (
                f" | model={profile_row.get('model') or '-'}"
                if profile_row.get("model") is not None
                else ""
            )
        )
    if payload.get("alpha_lab_runtime"):
        lines.append(f"Alpha-lab config: {payload['alpha_lab_runtime'].get('config_path') or '-'}")
    if notifier_setup.get("enabled"):
        lines.append(
            "Operator alerts: telegram"
            + (
                f" | mode={notifier_setup.get('mode')}"
                if notifier_setup.get("mode")
                else ""
            )
        )
    missing_envs = [str(item) for item in list(payload.get("missing_envs") or []) if str(item).strip()]
    if missing_envs:
        lines.extend(
            [
                "",
                "Missing environment variables:",
                *[f"- {item}" for item in missing_envs],
            ]
        )
    lines.extend(["", "Next:"])
    if str(payload.get("provider_mode") or "") == "openai_auth":
        lines.append("- Authenticate the runtime profile if needed: `codex login`")
    if payload.get("alpha_lab_runtime"):
        lines.append(
            "- Run alpha-lab once: "
            f"`{alpha_lab_run_cmd}`"
        )
    lines.append(
        "- Validate the desk runtime: "
        f"`{preflight_cmd}`"
    )
    lines.append(
        "- Run one Confinia cycle: "
        f"`{cycle_cmd}`"
    )
    if notifier_setup.get("enabled"):
        if not notifier_setup.get("token_configured"):
            lines.append("- Export `TELEGRAM_BOT_TOKEN` before starting the notifier.")
        if notifier_setup.get("chat_id_discovery_pending"):
            lines.append("- DM your Telegram bot once so Confinia can discover the chat id.")
        lines.append(
            "- Start continuous alerts when ready: "
            f"`{notifier_install_cmd}` then `{notifier_start_cmd}`"
        )
    if payload.get("ready_for_preflight"):
        lines.append("- The generated config is ready for preflight.")
    return "\n".join(lines).rstrip()
