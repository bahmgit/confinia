from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict

from .config_render import render_toml_document


def _expand_dir(raw: str | None, default: Path) -> Path:
    text = str(raw or "").strip()
    if not text:
        return default.resolve()
    return Path(text).expanduser().resolve()


def _xdg_dir(env_name: str, fallback: str) -> Path:
    return _expand_dir(os.environ.get(env_name), Path.home() / fallback)


@dataclass(frozen=True)
class ConfiniaHome:
    config_root: Path
    data_root: Path
    cache_root: Path
    runtime_root: Path
    install_root: Path
    program_path: Path
    data_sources_path: Path
    shared_env_path: Path
    secrets_env_path: Path
    alpha_lab_root: Path
    alpha_lab_config_path: Path
    launch_agents_dir: Path
    systemd_user_dir: Path


def resolve_home() -> ConfiniaHome:
    base_override = str(os.environ.get("CONFINIA_HOME") or "").strip()
    if base_override:
        base = Path(base_override).expanduser().resolve()
        config_root = _expand_dir(os.environ.get("CONFINIA_CONFIG_ROOT"), base / "config")
        data_root = _expand_dir(os.environ.get("CONFINIA_DATA_ROOT"), base / "data")
        cache_root = _expand_dir(os.environ.get("CONFINIA_CACHE_ROOT"), base / "cache")
    else:
        config_root = _expand_dir(os.environ.get("CONFINIA_CONFIG_ROOT"), _xdg_dir("XDG_CONFIG_HOME", ".config") / "confinia")
        data_root = _expand_dir(os.environ.get("CONFINIA_DATA_ROOT"), _xdg_dir("XDG_DATA_HOME", ".local/share") / "confinia")
        cache_root = _expand_dir(os.environ.get("CONFINIA_CACHE_ROOT"), _xdg_dir("XDG_CACHE_HOME", ".cache") / "confinia")
    runtime_root = _expand_dir(os.environ.get("CONFINIA_RUNTIME_ROOT"), data_root / "runtime")
    install_root = _expand_dir(os.environ.get("CONFINIA_INSTALL_ROOT"), data_root / "install")
    launch_agents_dir = _expand_dir(os.environ.get("CONFINIA_LAUNCH_AGENTS_DIR"), Path.home() / "Library" / "LaunchAgents")
    systemd_user_dir = _expand_dir(
        os.environ.get("CONFINIA_SYSTEMD_USER_DIR"),
        _xdg_dir("XDG_CONFIG_HOME", ".config") / "systemd" / "user",
    )
    return ConfiniaHome(
        config_root=config_root,
        data_root=data_root,
        cache_root=cache_root,
        runtime_root=runtime_root,
        install_root=install_root,
        program_path=config_root / "program.toml",
        data_sources_path=config_root / "data_sources.toml",
        shared_env_path=config_root / "runtime.env",
        secrets_env_path=config_root / "secrets.env",
        alpha_lab_root=runtime_root / "alpha-lab",
        alpha_lab_config_path=runtime_root / "alpha-lab" / "config" / "alpha_lab.toml",
        launch_agents_dir=launch_agents_dir,
        systemd_user_dir=systemd_user_dir,
    )

def _kernel_root(path: Path) -> Path | None:
    direct = path / "ops" / "confinia" / "config" / "program.example.toml"
    nested = path / "confinia" / "ops" / "confinia" / "config" / "program.example.toml"
    if direct.exists():
        return path
    if nested.exists():
        return path / "confinia"
    return None


def resolve_kernel_root(source_root: Path) -> Path:
    kernel_root = _kernel_root(source_root.resolve())
    if kernel_root is None:
        raise RuntimeError(f"unable to determine Confinia kernel root from source tree: {source_root}")
    return kernel_root


def _looks_like_source_root(path: Path) -> bool:
    return (
        _kernel_root(path) is not None
        and (path / "alpha-lab" / "config" / "alpha_lab.toml").exists()
    )


def resolve_source_root() -> Path:
    env_source = str(os.environ.get("CONFINIA_SOURCE_ROOT") or "").strip()
    if env_source:
        candidate = Path(env_source).expanduser().resolve()
        if _looks_like_source_root(candidate):
            return candidate
        raise RuntimeError(f"CONFINIA_SOURCE_ROOT is not a valid Confinia source tree: {candidate}")
    current = Path(__file__).resolve()
    for parent in current.parents:
        if _looks_like_source_root(parent):
            return parent
    raise RuntimeError("unable to locate Confinia source tree; set CONFINIA_SOURCE_ROOT")


def ensure_home_dirs(home: ConfiniaHome) -> None:
    for path in (
        home.config_root,
        home.data_root,
        home.cache_root,
        home.runtime_root,
        home.install_root,
        home.runtime_root / "var",
        home.runtime_root / "var" / "logs",
        home.runtime_root / "var" / "health",
        home.runtime_root / "var" / "confinia",
        home.runtime_root / "site",
        home.alpha_lab_root,
        home.alpha_lab_root / "var",
        home.alpha_lab_root / "var" / "control_plane",
        home.alpha_lab_root / "var" / "logs",
    ):
        path.mkdir(parents=True, exist_ok=True)


def _sync_tree(source: Path, target: Path, *, overwrite: bool = True) -> None:
    if not source.exists():
        raise RuntimeError(f"missing source asset tree: {source}")
    for path in source.rglob("*"):
        rel = path.relative_to(source)
        dest = target / rel
        if path.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not overwrite and dest.exists():
            continue
        shutil.copy2(path, dest)


def _materialize_alpha_lab_config(home: ConfiniaHome) -> None:
    path = home.alpha_lab_config_path
    if not path.exists():
        return
    runtime_root = (home.alpha_lab_root / "service_runtime").resolve()
    rendered = path.read_text(encoding="utf-8").replace("${ALPHA_LAB_RUNTIME_ROOT}", str(runtime_root))
    path.write_text(rendered, encoding="utf-8")


def _upsert_runtime_env(path: Path, assignments: Dict[str, str]) -> None:
    existing: Dict[str, str] = {}
    header: list[str] = []
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                header.append(raw_line)
                continue
            key, value = raw_line.split("=", 1)
            existing[key.strip()] = value.strip().strip('"')
    else:
        header = ["# Non-secret runtime environment overrides."]
    existing.update(assignments)
    rendered = [line for line in header if line.strip()]
    if rendered:
        rendered.append("")
    for key in sorted(existing):
        rendered.append(f'{key}="{existing[key]}"')
    path.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")


def seed_runtime_assets(*, home: ConfiniaHome, source_root: Path | None = None, overwrite: bool = True) -> Dict[str, str]:
    ensure_home_dirs(home)
    source = resolve_source_root() if source_root is None else source_root.resolve()
    kernel_root = resolve_kernel_root(source)
    _sync_tree(kernel_root / "ops" / "confinia", home.runtime_root / "ops" / "confinia", overwrite=overwrite)
    _sync_tree(source / "alpha-lab" / "config", home.alpha_lab_root / "config", overwrite=overwrite)
    _materialize_alpha_lab_config(home)
    return {
        "runtime_root": str(home.runtime_root),
        "config_root": str(home.config_root),
        "asset_root": str(home.runtime_root),
        "alpha_lab_root": str(home.alpha_lab_root),
    }


def seed_bootstrap_files(*, home: ConfiniaHome, source_root: Path | None = None) -> Dict[str, str]:
    ensure_home_dirs(home)
    source = resolve_source_root() if source_root is None else source_root.resolve()
    kernel_config = resolve_kernel_root(source) / "ops" / "confinia" / "config"
    seed_runtime_assets(home=home, source_root=source, overwrite=False)
    templates = (
        (kernel_config / "program.example.toml", home.program_path),
        (kernel_config / "data_sources.example.toml", home.data_sources_path),
    )
    for source_path, target_path in templates:
        if not target_path.exists():
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target_path)
    if home.program_path.exists():
        try:
            import tomllib  # type: ignore[attr-defined]
        except ModuleNotFoundError:
            import tomli as tomllib  # type: ignore[no-redef]
        raw_program = tomllib.loads(home.program_path.read_text(encoding="utf-8"))
        runtime = dict(raw_program.get("runtime") or {})
        runtime["root_dir"] = str(home.runtime_root.resolve())
        raw_program["runtime"] = runtime
        notifier = dict(raw_program.get("notifier") or {})
        notifier["data_sources_path"] = str(home.data_sources_path.resolve())
        raw_program["notifier"] = notifier
        research_jobs = dict(raw_program.get("research_jobs") or {})
        research_jobs["alpha_lab_executable"] = str(current_alpha_lab_executable().resolve())
        research_jobs["alpha_lab_config_path"] = str(home.alpha_lab_config_path.resolve())
        research_jobs["alpha_lab_runtime_root"] = str((home.alpha_lab_root / "service_runtime").resolve())
        raw_program["research_jobs"] = research_jobs
        guardian = dict(raw_program.get("guardian") or {})
        services = [dict(row) for row in list(guardian.get("services") or [])]
        for row in services:
            name = str(row.get("name") or "").strip()
            if name == "confinia":
                row["health_path"] = "var/health/hl_confinia_health.json"
            elif name == "confinia_research_jobs":
                row["health_path"] = "var/health/hl_confinia_research_jobs_health.json"
            elif name == "alpha_lab":
                row["health_path"] = str((home.alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve())
        guardian["services"] = services
        raw_program["guardian"] = guardian
        home.program_path.write_text(render_toml_document(raw_program), encoding="utf-8")
    if home.data_sources_path.exists():
        try:
            import tomllib  # type: ignore[attr-defined]
        except ModuleNotFoundError:
            import tomli as tomllib  # type: ignore[no-redef]
        raw_sources = tomllib.loads(home.data_sources_path.read_text(encoding="utf-8"))
        alpha_lab = dict(raw_sources.get("alpha_lab") or {})
        alpha_lab["latest_json_path"] = str((home.alpha_lab_root / "var" / "control_plane" / "latest_lab.json").resolve())
        alpha_lab["latest_research_json_path"] = str((home.alpha_lab_root / "var" / "control_plane" / "latest_research.json").resolve())
        alpha_lab["health_json_path"] = str((home.alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve())
        raw_sources["alpha_lab"] = alpha_lab
        home.data_sources_path.write_text(render_toml_document(raw_sources), encoding="utf-8")
    _upsert_runtime_env(
        home.shared_env_path,
        {"ALPHA_LAB_RUNTIME_ROOT": str((home.alpha_lab_root / "service_runtime").resolve())},
    )
    if not home.secrets_env_path.exists():
        home.secrets_env_path.write_text("# File-backed secrets are stored here only when needed.\n", encoding="utf-8")
    return {
        "program_path": str(home.program_path),
        "data_sources_path": str(home.data_sources_path),
        "runtime_env_path": str(home.shared_env_path),
        "secrets_env_path": str(home.secrets_env_path),
        "runtime_prompt_root": str(home.runtime_root / "ops" / "confinia"),
    }


def current_alpha_lab_executable() -> Path:
    prefix_candidate = Path(sys.prefix).expanduser() / "bin" / "alpha-lab"
    if prefix_candidate.exists():
        return prefix_candidate
    candidate = current_python_executable().with_name("alpha-lab")
    if candidate.exists():
        return candidate
    discovered = shutil.which("alpha-lab")
    if discovered:
        return Path(discovered).expanduser()
    return candidate


def current_python_executable() -> Path:
    prefix_candidate = Path(sys.prefix).expanduser() / "bin" / "python"
    if prefix_candidate.exists():
        return prefix_candidate
    return Path(sys.executable).expanduser()


def infer_install_root() -> Path | None:
    env_root = str(os.environ.get("CONFINIA_INSTALL_ROOT") or "").strip()
    if env_root:
        candidate = Path(env_root).expanduser().resolve()
        if candidate.exists():
            return candidate
    python_path = current_python_executable()
    for parent in python_path.parents:
        manifest = parent / "manifest.json"
        if manifest.exists():
            return parent
    return None


def install_manifest_path(install_root: Path | None = None) -> Path:
    root = install_root.resolve() if install_root is not None else infer_install_root()
    if root is None:
        raise RuntimeError("unable to determine install root")
    return root / "manifest.json"


def load_install_manifest() -> Dict[str, Any]:
    path = install_manifest_path()
    return json.loads(path.read_text(encoding="utf-8"))
