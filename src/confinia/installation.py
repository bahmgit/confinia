from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, Iterable, List

from .home import (
    current_python_executable,
    infer_install_root,
    install_manifest_path,
    load_install_manifest,
    resolve_kernel_root,
    resolve_source_root,
)
from .util import hash_bundle, hash_file


_IGNORED_SOURCE_PARTS = {
    ".git",
    ".github",
    ".venv",
    ".runtime",
    "var",
    "__pycache__",
}
_IGNORED_SOURCE_SUFFIXES = {".pyc", ".pyo", ".DS_Store"}


def _managed_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _source_bundle_paths(source_root: Path) -> List[Path]:
    root = source_root.resolve()
    paths: List[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in _IGNORED_SOURCE_PARTS for part in rel_parts):
            continue
        if path.suffix in _IGNORED_SOURCE_SUFFIXES:
            continue
        paths.append(path.resolve())
    return paths


def source_tree_sha256(source_root: Path) -> str:
    return hash_bundle(_source_bundle_paths(source_root), source_root.resolve())


def _git_revision(source_root: Path) -> str | None:
    if not (source_root / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "-C", str(source_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").strip() or None


def _git_is_dirty(source_root: Path) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(source_root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "git status failed").strip())
    return bool((proc.stdout or "").strip())


def _resolve_installed_versions(python: Path) -> Dict[str, str | None]:
    proc = subprocess.run(
        [
            str(python),
            "-c",
            (
                "import json, confinia, alpha_lab; "
                "print(json.dumps({'confinia': getattr(confinia, '__version__', None), "
                "'alpha_lab': getattr(alpha_lab, '__version__', None)}))"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads((proc.stdout or "{}").strip() or "{}")
    return {
        "confinia": payload.get("confinia"),
        "alpha_lab": payload.get("alpha_lab"),
    }


def _write_manifest(path: Path, payload: Dict[str, Any]) -> None:
    if path.exists():
        shutil.copy2(path, path.with_suffix(".previous.json"))
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ensure_pip(python: Path) -> None:
    probe = subprocess.run(
        [str(python), "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return
    subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], check=True)


def install_status() -> Dict[str, Any]:
    install_root = infer_install_root()
    manifest = load_install_manifest() if install_root is not None else None
    source_root = (
        Path(str((manifest or {}).get("source_root") or "")).expanduser().resolve()
        if manifest and (manifest.get("source_root") or "")
        else resolve_source_root()
    )
    return {
        "installed": install_root is not None,
        "install_root": str(install_root) if install_root is not None else None,
        "manifest_path": str(install_manifest_path(install_root)) if install_root is not None else None,
        "source_root": str(source_root),
        "python": str(current_python_executable()),
        "manifest": manifest,
    }


def _checkout_install_ref(source_root: Path, install_ref: str) -> None:
    ref = str(install_ref or "main").strip() or "main"
    subprocess.run(["git", "-C", str(source_root), "fetch", "--tags", "origin"], check=True)
    tag_check = subprocess.run(
        ["git", "-C", str(source_root), "show-ref", "--verify", "--quiet", f"refs/tags/{ref}"],
        check=False,
    )
    if tag_check.returncode == 0:
        subprocess.run(["git", "-C", str(source_root), "checkout", "--detach", ref], check=True)
        return
    subprocess.run(["git", "-C", str(source_root), "checkout", ref], check=True)
    subprocess.run(["git", "-C", str(source_root), "pull", "--ff-only", "origin", ref], check=True)


def update_managed_install() -> Dict[str, Any]:
    status = install_status()
    install_root = status.get("install_root")
    manifest = dict(status.get("manifest") or {})
    if not install_root:
        raise RuntimeError("managed install not detected; use install.sh or set CONFINIA_INSTALL_ROOT")
    if str(manifest.get("install_mode") or "") != "git_checkout":
        raise RuntimeError("managed update requires a git-based install; reinstall from a tagged or branch ref")
    source_root = Path(str(status["source_root"])).resolve()
    if not (source_root / ".git").exists():
        raise RuntimeError(f"managed source tree is not a git checkout: {source_root}")
    if _git_is_dirty(source_root):
        raise RuntimeError("managed source tree has local modifications; commit or discard them before update")
    install_ref = str(manifest.get("install_ref") or "main").strip() or "main"
    before = _git_revision(source_root)
    before_version = str(manifest.get("confinia_version") or "") or None
    _checkout_install_ref(source_root, install_ref)
    python = current_python_executable()
    _ensure_pip(python)
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--upgrade",
            str(resolve_kernel_root(source_root)),
            str(source_root / "alpha-lab"),
        ],
        check=True,
    )
    after = _git_revision(source_root)
    versions = _resolve_installed_versions(python)
    manifest.update(
        {
            "updated_at_utc": _managed_timestamp(),
            "source_root": str(source_root),
            "python": str(python),
            "source_revision": after,
            "source_tree_sha256": source_tree_sha256(source_root),
            "wrapper_sha256": hash_file(Path(str(manifest.get("wrapper_path"))).resolve()) if manifest.get("wrapper_path") else None,
            "confinia_version": versions.get("confinia"),
            "alpha_lab_version": versions.get("alpha_lab"),
            "previous_revision": before,
            "previous_version": before_version,
        }
    )
    _write_manifest(install_manifest_path(Path(install_root)), manifest)
    return {
        **status,
        "source_root": str(source_root),
        "before_revision": before,
        "after_revision": after,
        "before_version": before_version,
        "after_version": versions.get("confinia"),
        "updated": before != after or before_version != versions.get("confinia"),
    }
