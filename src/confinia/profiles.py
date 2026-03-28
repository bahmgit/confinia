from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .config_render import render_toml_document

try:
    import tomllib  # type: ignore[attr-defined]
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]


_PROFILE_SPECS: Dict[str, Dict[str, str]] = {
    "demo": {
        "label": "Demo",
        "summary": "File-backed sample data, local-safe defaults, and seeded alpha-lab outputs.",
        "program": "ops/confinia/profiles/demo/program.toml",
        "data_sources": "ops/confinia/profiles/demo/data_sources.toml",
        "alpha_lab": "alpha-lab/config/alpha_lab.demo.toml",
    },
    "local": {
        "label": "Local",
        "summary": "Safe local research defaults with explicit provider contracts and no service assumptions.",
        "program": "ops/confinia/profiles/local/program.toml",
        "data_sources": "ops/confinia/profiles/local/data_sources.toml",
        "alpha_lab": "alpha-lab/config/alpha_lab.local.toml",
    },
    "reference_live": {
        "label": "Reference Live",
        "summary": "Reference deployment posture matching the original managed stack assumptions.",
        "program": "ops/confinia/profiles/reference_live/program.toml",
        "data_sources": "ops/confinia/profiles/reference_live/data_sources.toml",
        "alpha_lab": "alpha-lab/config/alpha_lab.reference_live.toml",
    },
}

_DATA_SOURCE_PATH_FIELDS: Dict[str, tuple[str, ...]] = {
    "market_core": ("snapshot_json_path",),
    "market_indicator": ("snapshot_json_path",),
    "macro": ("snapshot_json_path", "overlay_json_path"),
    "options": ("snapshot_json_path", "health_json_path"),
    "position_backend": ("awareness_json_path",),
}


def _merge_defaults(defaults: Any, overrides: Any) -> Any:
    if isinstance(defaults, dict) and isinstance(overrides, dict):
        merged = {key: _merge_defaults(value, overrides.get(key)) for key, value in defaults.items()}
        for key, value in overrides.items():
            if key not in merged:
                merged[key] = value
        return merged
    if overrides is None:
        return defaults
    return overrides


def _resolve_extends_path(base_path: Path, raw: str) -> Path:
    candidate = Path(str(raw).strip()).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (base_path.parent / candidate).resolve()


def _load_toml(path: Path, *, _seen: set[Path] | None = None) -> Dict[str, Any]:
    seen = set(_seen or set())
    resolved = path.resolve()
    if resolved in seen:
        raise RuntimeError(f"profile config extends cycle detected: {resolved}")
    seen.add(resolved)
    payload = tomllib.loads(resolved.read_text(encoding="utf-8"))
    extends = payload.pop("extends", None)
    if extends in (None, "", []):
        return payload
    merged: Dict[str, Any] = {}
    parents = extends if isinstance(extends, list) else [extends]
    for item in parents:
        parent_payload = _load_toml(_resolve_extends_path(resolved, str(item)), _seen=seen)
        merged = _merge_defaults(merged, parent_payload)
    return _merge_defaults(merged, payload)


def _require_profile(name: str) -> Dict[str, str]:
    spec = _PROFILE_SPECS.get(str(name).strip())
    if spec is None:
        supported = ", ".join(sorted(_PROFILE_SPECS))
        raise RuntimeError(f"unknown deployment profile: {name} (supported: {supported})")
    return spec


def available_profiles(*, source_root: Path | None = None) -> List[Dict[str, str]]:
    from .home import resolve_source_root

    source = resolve_source_root() if source_root is None else source_root.resolve()
    rows: List[Dict[str, str]] = []
    for name in sorted(_PROFILE_SPECS):
        spec = _PROFILE_SPECS[name]
        rows.append(
            {
                "name": name,
                "label": spec["label"],
                "summary": spec["summary"],
                "program_path": str((source / spec["program"]).resolve()),
                "data_sources_path": str((source / spec["data_sources"]).resolve()),
                "alpha_lab_config_path": str((source / spec["alpha_lab"]).resolve()),
            }
        )
    return rows


def _profile_paths(name: str, *, source_root: Path) -> Dict[str, Path]:
    spec = _require_profile(name)
    return {
        "program": (source_root / spec["program"]).resolve(),
        "data_sources": (source_root / spec["data_sources"]).resolve(),
        "alpha_lab": (source_root / spec["alpha_lab"]).resolve(),
    }


def _rewrite_repo_path(
    raw: Any,
    *,
    source_root: Path,
    runtime_root: Path,
    source_file: Path,
    anchor_root: Path | None = None,
) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_absolute():
        base = source_file.parent if anchor_root is None else anchor_root.resolve()
        path = (base / path).resolve()
    try:
        relative = path.relative_to(source_root)
    except ValueError:
        return str(path)
    return str((runtime_root / relative).resolve())


def _seed_json_file(source_path: Path, target_path: Path) -> None:
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def materialize_profile(
    name: str,
    *,
    program_path: Path,
    data_sources_path: Path,
    alpha_lab_config_path: Path,
    runtime_root: Path | None = None,
    source_root: Path | None = None,
) -> Dict[str, Any]:
    from .home import current_alpha_lab_executable, resolve_source_root

    source = resolve_source_root() if source_root is None else source_root.resolve()
    runtime = runtime_root.resolve() if runtime_root is not None else None
    source_paths = _profile_paths(name, source_root=source)
    raw_program = _load_toml(source_paths["program"])
    raw_data_sources = _load_toml(source_paths["data_sources"])
    raw_alpha_lab = _load_toml(source_paths["alpha_lab"])

    alpha_lab_root = alpha_lab_config_path.resolve().parent.parent
    alpha_lab_runtime_root = (alpha_lab_root / "service_runtime").resolve()

    if runtime is not None:
        raw_program.setdefault("runtime", {})
        raw_program["runtime"]["root_dir"] = str(runtime)

    notifier = dict(raw_program.get("notifier") or {})
    notifier["data_sources_path"] = str(data_sources_path.resolve())
    raw_program["notifier"] = notifier

    research_jobs = dict(raw_program.get("research_jobs") or {})
    alpha_lab_exec = current_alpha_lab_executable().resolve()
    research_jobs["alpha_lab_executable"] = str(alpha_lab_exec)
    research_jobs["alpha_lab_config_path"] = str(alpha_lab_config_path.resolve())
    research_jobs["alpha_lab_runtime_root"] = str(alpha_lab_runtime_root)
    research_jobs["alpha_lab_venv_dir"] = str(alpha_lab_exec.parent.parent)
    raw_program["research_jobs"] = research_jobs

    guardian = dict(raw_program.get("guardian") or {})
    services = [dict(row) for row in list(guardian.get("services") or [])]
    for row in services:
        service_name = str(row.get("name") or "").strip()
        if service_name == "confinia":
            row["health_path"] = "var/health/hl_confinia_health.json"
        elif service_name == "confinia_research_jobs":
            row["health_path"] = "var/health/hl_confinia_research_jobs_health.json"
        elif service_name == "alpha_lab":
            row["health_path"] = str((alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve())
    guardian["services"] = services
    raw_program["guardian"] = guardian

    for section_name, keys in _DATA_SOURCE_PATH_FIELDS.items():
        section = dict(raw_data_sources.get(section_name) or {})
        if runtime is not None:
            for key in keys:
                if key not in section:
                    continue
                section[key] = _rewrite_repo_path(
                    section.get(key),
                    source_root=source,
                    runtime_root=runtime,
                    source_file=source_paths["data_sources"],
                )
        raw_data_sources[section_name] = section

    alpha_lab_section = dict(raw_data_sources.get("alpha_lab") or {})
    alpha_lab_section["latest_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "latest_lab.json").resolve())
    alpha_lab_section["latest_research_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "latest_research.json").resolve())
    alpha_lab_section["health_json_path"] = str((alpha_lab_root / "var" / "control_plane" / "hl_alpha_lab_health.json").resolve())
    raw_data_sources["alpha_lab"] = alpha_lab_section

    alpha_data = dict(raw_alpha_lab.get("data") or {})
    if runtime is not None and str(alpha_data.get("policy_input_json_path") or "").strip():
        alpha_data["policy_input_json_path"] = _rewrite_repo_path(
            alpha_data.get("policy_input_json_path"),
            source_root=source,
            runtime_root=runtime,
            source_file=source_paths["alpha_lab"],
            anchor_root=source_paths["alpha_lab"].parent.parent,
        )
    raw_alpha_lab["data"] = alpha_data

    program_path.parent.mkdir(parents=True, exist_ok=True)
    data_sources_path.parent.mkdir(parents=True, exist_ok=True)
    alpha_lab_config_path.parent.mkdir(parents=True, exist_ok=True)
    program_path.write_text(render_toml_document(raw_program), encoding="utf-8")
    data_sources_path.write_text(render_toml_document(raw_data_sources), encoding="utf-8")
    alpha_lab_config_path.write_text(render_toml_document(raw_alpha_lab), encoding="utf-8")

    seeded_demo_files: List[str] = []
    if str(name).strip() == "demo":
        seeded_targets = (
            ("ops/confinia/demo_data/alpha_lab/latest_lab.json", alpha_lab_section["latest_json_path"]),
            ("ops/confinia/demo_data/alpha_lab/latest_research.json", alpha_lab_section["latest_research_json_path"]),
            ("ops/confinia/demo_data/alpha_lab/health.json", alpha_lab_section["health_json_path"]),
        )
        for relative_source, raw_target in seeded_targets:
            _seed_json_file((source / relative_source).resolve(), Path(str(raw_target)).expanduser().resolve())
            seeded_demo_files.append(str(Path(str(raw_target)).expanduser().resolve()))

    return {
        "profile_name": name,
        "program_path": str(program_path.resolve()),
        "data_sources_path": str(data_sources_path.resolve()),
        "alpha_lab_config_path": str(alpha_lab_config_path.resolve()),
        "runtime_root": str(runtime) if runtime is not None else None,
        "seeded_demo_files": seeded_demo_files,
    }
