from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Sequence

from .config import load_program
from .home import current_python_executable, resolve_home


_DEFAULT_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
_SERVICE_MANAGERS = {"auto", "launchd", "systemd-user", "manual"}
_SERVICE_NAME_ALIASES = {
    "confinia": "desk",
    "confinia_research_jobs": "research_jobs",
}
_MANAGED_SERVICE_NAMES = {"desk", "guardian", "notifier", "research_jobs", "frontier", "alpha_lab"}


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    label: str
    command: List[str]
    log_path: Path
    run_at_load: bool = True
    keep_alive: bool = True
    extra_env: Dict[str, str] | None = None
    description: str | None = None


def normalize_service_manager(manager: str | None) -> str:
    token = str(manager or "auto").strip().lower() or "auto"
    if token not in _SERVICE_MANAGERS:
        raise RuntimeError(f"unsupported service backend: {manager}")
    return token


def detect_service_manager() -> str:
    if sys.platform == "darwin" and shutil.which("launchctl") and shutil.which("plutil"):
        return "launchd"
    if shutil.which("systemctl"):
        return "systemd-user"
    return "manual"


def selected_service_manager(program=None, *, override: str | None = None) -> str:
    token = normalize_service_manager(override or (((getattr(program, "guardian", {}) or {}).get("service_manager"))))
    if token == "auto":
        return detect_service_manager()
    return token


def service_unit_name(label: str) -> str:
    token = str(label or "").strip()
    if not token:
        raise RuntimeError("service label required")
    return token if token.endswith(".service") else f"{token}.service"


def service_label(service: Dict[str, Any]) -> str:
    explicit = str(service.get("service_label") or service.get("launchd_label") or "").strip()
    if explicit:
        return explicit
    prefix = str(service.get("service_label_prefix") or "ai.confinia").strip().strip(".")
    name = str(service.get("name") or "").strip()
    if not name:
        raise RuntimeError("guardian service missing name/label")
    return f"{prefix}.{name}" if prefix else name


def canonical_service_name(name: str | None) -> str:
    token = str(name or "").strip()
    if not token:
        return ""
    return _SERVICE_NAME_ALIASES.get(token, token)


def default_managed_service(program, service: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(service)
    explicit_identity = any(str(service.get(key) or "").strip() for key in ("service_manager", "service_label", "launchd_label", "systemd_unit"))
    canonical_name = canonical_service_name(service.get("name"))
    if explicit_identity or canonical_name not in _MANAGED_SERVICE_NAMES:
        return merged
    merged["name"] = canonical_name
    guardian_cfg = getattr(program, "guardian", {}) or {}
    merged["service_manager"] = str(guardian_cfg.get("service_manager") or "auto")
    prefix = str(guardian_cfg.get("service_label_prefix") or "").strip()
    if prefix:
        merged["service_label_prefix"] = prefix
    return merged


def default_service_label(program, name: str) -> str:
    prefix = str((getattr(program, "guardian", {}) or {}).get("service_label_prefix") or "ai.confinia").strip().strip(".")
    token = str(name or "").strip()
    if not token:
        raise RuntimeError("service name required")
    return f"{prefix}.{token}" if prefix else token


def service_manager_identity(service: Dict[str, Any], *, default_manager: str | None = None) -> Dict[str, str]:
    manager = selected_service_manager(override=str(service.get("service_manager") or default_manager or "auto"))
    label = service_label(service)
    unit = str(service.get("systemd_unit") or "").strip() or service_unit_name(label)
    return {
        "manager": manager,
        "label": label,
        "unit": unit,
    }


def _domain_target(label: str, *, domain: str | None = None) -> str:
    launchd_domain = str(domain or f"gui/{os.getuid()}").strip()
    return f"{launchd_domain}/{label}"


def _launchd_domain(domain: str | None = None) -> str:
    return str(domain or f"gui/{os.getuid()}").strip()


def _systemd_description(spec: ServiceSpec) -> str:
    if spec.description:
        return spec.description
    return f"Confinia {spec.name.replace('_', ' ')}"


def _service_command(program_path: Path, data_sources_path: Path, program) -> List[ServiceSpec]:
    python = current_python_executable()
    runtime_root = program.root
    log_dir = (runtime_root / "var" / "logs").resolve()
    log_dir.mkdir(parents=True, exist_ok=True)

    base_env = {
        "PATH": os.environ.get("PATH", _DEFAULT_PATH),
        "PYTHONUNBUFFERED": "1",
    }
    if os.environ.get("CONFINIA_HOME"):
        base_env["CONFINIA_HOME"] = str(os.environ["CONFINIA_HOME"])
    if os.environ.get("CONFINIA_SOURCE_ROOT"):
        base_env["CONFINIA_SOURCE_ROOT"] = str(os.environ["CONFINIA_SOURCE_ROOT"])

    specs: List[ServiceSpec] = [
        ServiceSpec(
            name="desk",
            label=default_service_label(program, "desk"),
            command=[
                str(python),
                "-m",
                "confinia.cli",
                "run",
                "daemon",
                "--program",
                str(program_path.resolve()),
                "--data-sources",
                str(data_sources_path.resolve()),
            ],
            log_path=log_dir / "confinia.log",
            extra_env=base_env,
            description="Confinia supervisory desk daemon",
        ),
    ]
    if bool(program.guardian.get("enabled", True)):
        specs.append(
            ServiceSpec(
                name="guardian",
                label=default_service_label(program, "guardian"),
                command=[str(python), "-m", "confinia.cli", "service-process", "guardian", "--program", str(program_path.resolve())],
                log_path=log_dir / "confinia_guardian.log",
                extra_env=base_env,
                description="Confinia guardian service",
            )
        )
    if bool(program.notifier.get("enabled", True)):
        specs.append(
            ServiceSpec(
                name="notifier",
                label=default_service_label(program, "notifier"),
                command=[str(python), "-m", "confinia.cli", "service-process", "notifier", "--program", str(program_path.resolve())],
                log_path=log_dir / "confinia_notifier.log",
                extra_env=base_env,
                description="Confinia notifier service",
            )
        )
    if bool(program.research_jobs.get("enabled", True)):
        specs.append(
            ServiceSpec(
                name="research_jobs",
                label=default_service_label(program, "research_jobs"),
                command=[str(python), "-m", "confinia.cli", "service-process", "research-jobs", "--program", str(program_path.resolve())],
                log_path=log_dir / "confinia_research_jobs.log",
                extra_env=base_env,
                description="Confinia async research-job service",
            )
        )
    if bool(program.frontier.get("enabled", False)):
        specs.append(
            ServiceSpec(
                name="frontier",
                label=default_service_label(program, "frontier"),
                command=[
                    str(python),
                    "-m",
                    "confinia.cli",
                    "service-process",
                    "frontier",
                    "--program",
                    str(program_path.resolve()),
                    "--data-sources",
                    str(data_sources_path.resolve()),
                ],
                log_path=log_dir / "confinia_frontier.log",
                extra_env=base_env,
                description="Confinia frontier daemon",
            )
        )

    alpha_lab_cfg = dict(program.research_jobs or {})
    alpha_lab_config_path = str(alpha_lab_cfg.get("alpha_lab_config_path") or "").strip()
    alpha_lab_runtime_root = str(alpha_lab_cfg.get("alpha_lab_runtime_root") or "").strip()
    if alpha_lab_config_path:
        extra_env = dict(base_env)
        if alpha_lab_runtime_root:
            extra_env["ALPHA_LAB_RUNTIME_ROOT"] = alpha_lab_runtime_root
        extra_env["ALPHA_LAB_CONFIG"] = alpha_lab_config_path
        specs.append(
            ServiceSpec(
                name="alpha_lab",
                label=default_service_label(program, "alpha_lab"),
                command=[
                    str(python),
                    "-m",
                    "alpha_lab.cli",
                    "daemon",
                    "--config",
                    alpha_lab_config_path,
                ],
                log_path=(runtime_root / "alpha-lab" / "var" / "logs" / "service.log").resolve(),
                extra_env=extra_env,
                description="Confinia alpha-lab daemon",
            )
        )

    for spec in specs:
        spec.log_path.parent.mkdir(parents=True, exist_ok=True)
    return specs


def _command_script(spec: ServiceSpec, *, shared_env_path: Path) -> str:
    exports = []
    for key, value in sorted((spec.extra_env or {}).items()):
        exports.append(f"export {key}={shlex.quote(str(value))}")
    source_env = (
        f"if [[ -f {shlex.quote(str(shared_env_path.resolve()))} ]]; then "
        f"set -a; source {shlex.quote(str(shared_env_path.resolve()))}; set +a; fi"
    )
    exec_line = "exec " + " ".join(shlex.quote(part) for part in spec.command)
    return "; ".join([*exports, source_env, exec_line])


def _select_services(specs: Sequence[ServiceSpec], names: Sequence[str] | None) -> List[ServiceSpec]:
    requested = {canonical_service_name(str(name).strip()) for name in list(names or []) if str(name).strip()}
    if not requested:
        return list(specs)
    return [spec for spec in specs if spec.name in requested]


def _plist_path(label: str) -> Path:
    return resolve_home().launch_agents_dir / f"{label}.plist"


def _systemd_unit_path(unit_name: str) -> Path:
    return resolve_home().systemd_user_dir / unit_name


def _require_launchd_tools() -> None:
    if not shutil.which("launchctl"):
        raise RuntimeError("launchd service management is only available when launchctl is installed")
    if not shutil.which("plutil"):
        raise RuntimeError("launchd plist validation requires plutil")


def _require_systemd_user_tools() -> None:
    if not shutil.which("systemctl"):
        raise RuntimeError("systemd user service management requires systemctl")


def _install_launchd_services(
    specs: Sequence[ServiceSpec],
    *,
    shared_env_path: Path,
    working_directory: Path,
) -> List[Dict[str, Any]]:
    _require_launchd_tools()
    home = resolve_home()
    home.launch_agents_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for spec in specs:
        plist_path = _plist_path(spec.label)
        payload = {
            "Label": spec.label,
            "ProgramArguments": ["/bin/zsh", "-lc", _command_script(spec, shared_env_path=shared_env_path)],
            "WorkingDirectory": str(working_directory),
            "RunAtLoad": spec.run_at_load,
            "KeepAlive": spec.keep_alive,
            "EnvironmentVariables": dict(spec.extra_env or {}),
            "StandardOutPath": str(spec.log_path),
            "StandardErrorPath": str(spec.log_path),
        }
        with plist_path.open("wb") as handle:
            plistlib.dump(payload, handle, sort_keys=False)
        lint = subprocess.run(["plutil", "-lint", str(plist_path)], capture_output=True, text=True, check=False)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "launchd",
                "path": str(plist_path),
                "plist_path": str(plist_path),
                "lint_ok": lint.returncode == 0,
                "lint_output": (lint.stdout or lint.stderr or "").strip() or None,
            }
        )
    return rows


def _systemd_unit_text(spec: ServiceSpec, *, shared_env_path: Path, working_directory: Path) -> str:
    shell_script = _command_script(spec, shared_env_path=shared_env_path) + f" >> {shlex.quote(str(spec.log_path))} 2>&1"
    return "\n".join(
        [
            "[Unit]",
            f"Description={_systemd_description(spec)}",
            "After=network-online.target",
            "Wants=network-online.target",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={working_directory}",
            f"ExecStart=/bin/sh -lc {shlex.quote(shell_script)}",
            "Restart=always" if spec.keep_alive else "Restart=no",
            "RestartSec=5",
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
    )


def _install_systemd_user_services(
    specs: Sequence[ServiceSpec],
    *,
    shared_env_path: Path,
    working_directory: Path,
) -> List[Dict[str, Any]]:
    _require_systemd_user_tools()
    home = resolve_home()
    home.systemd_user_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for spec in specs:
        unit_name = service_unit_name(spec.label)
        unit_path = _systemd_unit_path(unit_name)
        unit_path.write_text(_systemd_unit_text(spec, shared_env_path=shared_env_path, working_directory=working_directory), encoding="utf-8")
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "systemd-user",
                "path": str(unit_path),
                "unit_path": str(unit_path),
                "lint_ok": True,
                "lint_output": None,
                "unit_name": unit_name,
            }
        )
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True, check=False)
    return rows


def _manual_wrapper_text(spec: ServiceSpec, *, shared_env_path: Path) -> str:
    return "\n".join(
        [
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            _command_script(spec, shared_env_path=shared_env_path),
            "",
        ]
    )


def _install_manual_services(specs: Sequence[ServiceSpec], *, shared_env_path: Path, working_directory: Path) -> List[Dict[str, Any]]:
    home = resolve_home()
    scripts_root = working_directory / "var" / "services"
    scripts_root.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for spec in specs:
        script_path = scripts_root / f"{spec.name}.sh"
        script_path.write_text(_manual_wrapper_text(spec, shared_env_path=shared_env_path), encoding="utf-8")
        script_path.chmod(0o755)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "manual",
                "path": str(script_path),
                "script_path": str(script_path),
                "lint_ok": True,
                "lint_output": "manual backend writes runnable wrapper scripts only",
            }
        )
    return rows


def available_services(program_path: Path, data_sources_path: Path) -> List[ServiceSpec]:
    program = load_program(program_path)
    return _service_command(program_path.resolve(), data_sources_path.resolve(), program)


def install_services(
    program_path: Path,
    data_sources_path: Path,
    *,
    names: Sequence[str] | None = None,
    backend: str | None = None,
) -> List[Dict[str, Any]]:
    program = load_program(program_path)
    manager = selected_service_manager(program, override=backend)
    shared_env_path = program_path.parent / "runtime.env"
    specs = _select_services(available_services(program_path, data_sources_path), names)
    if manager == "launchd":
        return _install_launchd_services(specs, shared_env_path=shared_env_path, working_directory=program.root)
    if manager == "systemd-user":
        return _install_systemd_user_services(specs, shared_env_path=shared_env_path, working_directory=program.root)
    return _install_manual_services(specs, shared_env_path=shared_env_path, working_directory=program.root)


def _start_launchd_services(specs: Sequence[ServiceSpec], *, domain: str | None = None) -> List[Dict[str, Any]]:
    _require_launchd_tools()
    home = resolve_home()
    launchd_domain = _launchd_domain(domain)
    rows = []
    for spec in specs:
        plist_path = _plist_path(spec.label)
        target = _domain_target(spec.label, domain=domain)
        subprocess.run(["launchctl", "bootout", target], capture_output=True, text=True, check=False)
        bootstrap = subprocess.run(["launchctl", "bootstrap", launchd_domain, str(plist_path)], capture_output=True, text=True, check=False)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "launchd",
                "path": str(home.launch_agents_dir / f"{spec.label}.plist"),
                "bootstrap_ok": bootstrap.returncode == 0,
                "bootstrap_output": (bootstrap.stdout or bootstrap.stderr or "").strip() or None,
            }
        )
    return rows


def _start_systemd_user_services(specs: Sequence[ServiceSpec]) -> List[Dict[str, Any]]:
    _require_systemd_user_tools()
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True, check=False)
    rows = []
    for spec in specs:
        unit_name = service_unit_name(spec.label)
        enable = subprocess.run(["systemctl", "--user", "enable", unit_name], capture_output=True, text=True, check=False)
        start = subprocess.run(["systemctl", "--user", "restart", unit_name], capture_output=True, text=True, check=False)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "systemd-user",
                "unit_name": unit_name,
                "enable_ok": enable.returncode == 0,
                "enable_output": (enable.stdout or enable.stderr or "").strip() or None,
                "start_ok": start.returncode == 0,
                "start_output": (start.stdout or start.stderr or "").strip() or None,
            }
        )
    return rows


def _start_manual_services(specs: Sequence[ServiceSpec], *, working_directory: Path) -> List[Dict[str, Any]]:
    scripts_root = working_directory / "var" / "services"
    rows = []
    for spec in specs:
        script_path = scripts_root / f"{spec.name}.sh"
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "manual",
                "script_path": str(script_path),
                "start_ok": False,
                "start_output": f"manual backend: run {script_path}",
            }
        )
    return rows


def start_services(
    program_path: Path,
    data_sources_path: Path,
    *,
    names: Sequence[str] | None = None,
    domain: str | None = None,
    backend: str | None = None,
) -> List[Dict[str, Any]]:
    program = load_program(program_path)
    manager = selected_service_manager(program, override=backend)
    specs = _select_services(available_services(program_path, data_sources_path), names)
    if manager == "launchd":
        return _start_launchd_services(specs, domain=domain)
    if manager == "systemd-user":
        return _start_systemd_user_services(specs)
    return _start_manual_services(specs, working_directory=program.root)


def _stop_launchd_services(specs: Sequence[ServiceSpec], *, domain: str | None = None) -> List[Dict[str, Any]]:
    _require_launchd_tools()
    rows = []
    for spec in specs:
        target = _domain_target(spec.label, domain=domain)
        proc = subprocess.run(["launchctl", "bootout", target], capture_output=True, text=True, check=False)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "launchd",
                "stopped": proc.returncode == 0,
                "output": (proc.stdout or proc.stderr or "").strip() or None,
            }
        )
    return rows


def _stop_systemd_user_services(specs: Sequence[ServiceSpec]) -> List[Dict[str, Any]]:
    _require_systemd_user_tools()
    rows = []
    for spec in specs:
        unit_name = service_unit_name(spec.label)
        proc = subprocess.run(["systemctl", "--user", "stop", unit_name], capture_output=True, text=True, check=False)
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "systemd-user",
                "unit_name": unit_name,
                "stopped": proc.returncode == 0,
                "output": (proc.stdout or proc.stderr or "").strip() or None,
            }
        )
    return rows


def stop_services(
    program_path: Path,
    data_sources_path: Path,
    *,
    names: Sequence[str] | None = None,
    domain: str | None = None,
    backend: str | None = None,
) -> List[Dict[str, Any]]:
    program = load_program(program_path)
    manager = selected_service_manager(program, override=backend)
    specs = _select_services(available_services(program_path, data_sources_path), names)
    if manager == "launchd":
        return _stop_launchd_services(specs, domain=domain)
    if manager == "systemd-user":
        return _stop_systemd_user_services(specs)
    return [
        {
            "name": spec.name,
            "label": spec.label,
            "manager": "manual",
            "stopped": False,
            "output": "manual backend does not manage background processes",
        }
        for spec in specs
    ]


def uninstall_services(
    program_path: Path,
    data_sources_path: Path,
    *,
    names: Sequence[str] | None = None,
    domain: str | None = None,
    backend: str | None = None,
) -> List[Dict[str, Any]]:
    program = load_program(program_path)
    manager = selected_service_manager(program, override=backend)
    specs = _select_services(available_services(program_path, data_sources_path), names)
    stop_rows = stop_services(program_path, data_sources_path, names=names, domain=domain, backend=manager)
    stop_index = {row["name"]: row for row in stop_rows}
    if manager == "launchd":
        rows = []
        for spec in specs:
            plist_path = _plist_path(spec.label)
            removed = False
            if plist_path.exists():
                plist_path.unlink()
                removed = True
            rows.append(
                {
                    "name": spec.name,
                    "label": spec.label,
                    "manager": "launchd",
                    "removed": removed,
                    "path": str(plist_path),
                    "stop": stop_index.get(spec.name),
                }
            )
        return rows
    if manager == "systemd-user":
        _require_systemd_user_tools()
        rows = []
        for spec in specs:
            unit_name = service_unit_name(spec.label)
            disable = subprocess.run(["systemctl", "--user", "disable", unit_name], capture_output=True, text=True, check=False)
            unit_path = _systemd_unit_path(unit_name)
            removed = False
            if unit_path.exists():
                unit_path.unlink()
                removed = True
            rows.append(
                {
                    "name": spec.name,
                    "label": spec.label,
                    "manager": "systemd-user",
                    "unit_name": unit_name,
                    "removed": removed,
                    "path": str(unit_path),
                    "disable_ok": disable.returncode == 0,
                    "disable_output": (disable.stdout or disable.stderr or "").strip() or None,
                    "stop": stop_index.get(spec.name),
                }
            )
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True, check=False)
        return rows
    scripts_root = program.root / "var" / "services"
    rows = []
    for spec in specs:
        script_path = scripts_root / f"{spec.name}.sh"
        removed = False
        if script_path.exists():
            script_path.unlink()
            removed = True
        rows.append(
            {
                "name": spec.name,
                "label": spec.label,
                "manager": "manual",
                "removed": removed,
                "path": str(script_path),
                "stop": stop_index.get(spec.name),
            }
        )
    return rows
