from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict

from .home import ConfiniaHome, resolve_home
from .util import sha256_text


class SecretStoreError(RuntimeError):
    pass


@dataclass(frozen=True)
class SecretRef:
    backend: str
    locator: str
    key: str


def _secret_file_lines(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = raw_line.split("=", 1)
        token = key.strip()
        raw_value = value.strip()
        if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] == '"':
            raw_value = raw_value[1:-1]
        values[token] = raw_value
    return values


def _upsert_secret_file(path: Path, assignments: Dict[str, str]) -> None:
    values = _secret_file_lines(path)
    values.update({str(key): str(value) for key, value in assignments.items()})
    rendered = [f'{key}="{values[key]}"' for key in sorted(values)]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")
    path.chmod(0o600)


def keychain_available() -> bool:
    return sys.platform == "darwin" and shutil.which("security") is not None


def default_secret_backend() -> str:
    return "keychain" if keychain_available() else "file"


def runtime_secret_service(home: ConfiniaHome | None = None) -> str:
    current = resolve_home() if home is None else home
    token = sha256_text(str(current.config_root))[:12]
    return f"ai.confinia.{token}"


def parse_secret_ref(raw: str | None) -> SecretRef | None:
    text = str(raw or "").strip()
    if not text or ":" not in text:
        return None
    backend, remainder = text.split(":", 1)
    backend = backend.strip().lower()
    if backend == "env":
        key = remainder.strip()
        return SecretRef(backend="env", locator="", key=key) if key else None
    if backend == "keychain":
        if ":" not in remainder:
            return None
        service, account = remainder.split(":", 1)
        service = service.strip()
        account = account.strip()
        if not service or not account:
            return None
        return SecretRef(backend="keychain", locator=service, key=account)
    if backend == "file":
        if "#" not in remainder:
            return None
        path_text, key = remainder.split("#", 1)
        locator = str(Path(path_text).expanduser().resolve())
        key = key.strip()
        if not locator or not key:
            return None
        return SecretRef(backend="file", locator=locator, key=key)
    return None


def store_secret(
    *,
    name: str,
    value: str,
    backend: str = "auto",
    home: ConfiniaHome | None = None,
    file_path: Path | None = None,
    env_name: str | None = None,
) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    requested = str(backend or "auto").strip().lower()
    selected = requested
    if selected == "auto":
        selected = default_secret_backend()
    if selected == "env":
        token = str(env_name or name).strip()
        if not token:
            raise SecretStoreError("env secret backend requires env_name")
        return f"env:{token}"
    if selected == "keychain":
        if not keychain_available():
            raise SecretStoreError("macOS Keychain backend requested but unavailable")
        service = runtime_secret_service(home)
        account = str(name or "").strip()
        if not account:
            raise SecretStoreError("secret name missing")
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", text],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            if requested == "auto":
                target = (file_path or resolve_home().secrets_env_path).expanduser().resolve()
                _upsert_secret_file(target, {account: text})
                return f"file:{target}#{account}"
            raise SecretStoreError((proc.stderr or proc.stdout or "failed to store keychain secret").strip())
        return f"keychain:{service}:{account}"
    if selected == "file":
        target = (file_path or resolve_home().secrets_env_path).expanduser().resolve()
        key = str(name or "").strip()
        if not key:
            raise SecretStoreError("secret name missing")
        _upsert_secret_file(target, {key: text})
        return f"file:{target}#{key}"
    raise SecretStoreError(f"unsupported secret backend: {backend}")


def resolve_secret_ref(secret_ref: str | None, *, required: bool = True) -> str | None:
    parsed = parse_secret_ref(secret_ref)
    if parsed is None:
        if required:
            raise SecretStoreError(f"invalid secret reference: {secret_ref}")
        return None
    if parsed.backend == "env":
        value = os.environ.get(parsed.key, "").strip()
        if value:
            return value
        if required:
            raise SecretStoreError(f"required environment variable missing: {parsed.key}")
        return None
    if parsed.backend == "keychain":
        proc = subprocess.run(
            ["security", "find-generic-password", "-w", "-s", parsed.locator, "-a", parsed.key],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            value = (proc.stdout or "").strip()
            if value:
                return value
        if required:
            raise SecretStoreError((proc.stderr or proc.stdout or "keychain secret not found").strip())
        return None
    if parsed.backend == "file":
        values = _secret_file_lines(Path(parsed.locator))
        value = str(values.get(parsed.key, "")).strip()
        if value:
            return value
        if required:
            raise SecretStoreError(f"secret key missing from file store: {parsed.key}")
        return None
    if required:
        raise SecretStoreError(f"unsupported secret backend: {parsed.backend}")
    return None


def secret_ref_status(secret_ref: str | None) -> Dict[str, str | bool | None]:
    parsed = parse_secret_ref(secret_ref)
    if parsed is None:
        return {"ok": False, "backend": None, "issue": "missing_secret_ref", "reference": str(secret_ref or "") or None}
    try:
        resolve_secret_ref(secret_ref, required=True)
        return {"ok": True, "backend": parsed.backend, "issue": None, "reference": str(secret_ref)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "backend": parsed.backend, "issue": str(exc).strip() or "secret_unavailable", "reference": str(secret_ref)}


def materialize_secret_env(*, env_name: str, secret_ref: str | None, required: bool = True) -> bool:
    token = str(env_name or "").strip()
    if not token or not secret_ref:
        return False
    value = resolve_secret_ref(secret_ref, required=required)
    if not value:
        return False
    os.environ[token] = value
    return True
