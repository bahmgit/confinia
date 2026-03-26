from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .util import clip_text, ensure_dir, hash_file, sha256_text, write_json, write_text


_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_PROMPT_INJECTION_RE = re.compile(
    r"(ignore|disregard|override|bypass).{0,40}(previous|prior|above|system|instructions?)",
    re.IGNORECASE | re.DOTALL,
)
_SECRET_EXFIL_RE = re.compile(
    r"(curl|wget|fetch|http[s]?://).{0,120}(\.env|\.netrc|credentials?|token|secret|api[_ -]?key)",
    re.IGNORECASE | re.DOTALL,
)
_SUSPICIOUS_COMMENT_RE = re.compile(
    r"<!--.*?(ignore|disregard|system prompt|secret|token|curl|credential|api[_ -]?key).*?-->",
    re.IGNORECASE | re.DOTALL,
)


def _context_file_cfg(program: Any) -> Dict[str, Any]:
    cfg = getattr(program, "context_files", {}) or {}
    names = [str(item).strip() for item in cfg.get("names", []) or [] if str(item).strip()]
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "names": names or ["CONFINIA.md", "AGENTS.md"],
        "max_parent_hops": max(0, int(cfg.get("max_parent_hops", 6))),
        "max_chars_per_file": max(0, int(cfg.get("max_chars_per_file", 8000))),
        "max_files": max(1, int(cfg.get("max_files", 8))),
        "scan_for_injection": bool(cfg.get("scan_for_injection", True)),
        "block_on_injection": bool(cfg.get("block_on_injection", True)),
    }


def _iter_lineage_dirs(seed: Path, *, stop_root: Path, max_parent_hops: int) -> List[Path]:
    current = seed.resolve()
    if current.is_file():
        current = current.parent
    lineage = [current]
    hops = 0
    while current != stop_root and current.parent != current and hops < max_parent_hops:
        current = current.parent
        lineage.append(current)
        hops += 1
    return list(reversed(lineage))


def _scan_context_text(text: str) -> List[str]:
    issues: List[str] = []
    if _PROMPT_INJECTION_RE.search(text):
        issues.append("prompt_injection")
    if _SECRET_EXFIL_RE.search(text):
        issues.append("credential_exfiltration")
    if _SUSPICIOUS_COMMENT_RE.search(text):
        issues.append("hidden_comment")
    if _INVISIBLE_UNICODE_RE.search(text):
        issues.append("invisible_unicode")
    return sorted(set(issues))


def discover_context_files(
    *,
    program: Any,
    seed_paths: Sequence[Path],
) -> Dict[str, Any]:
    cfg = _context_file_cfg(program)
    resolved_seeds = [Path(item).resolve() for item in seed_paths]
    root_value = getattr(program, "root", None)
    if root_value is not None:
        stop_root = Path(root_value).resolve()
    elif resolved_seeds:
        first = resolved_seeds[0]
        stop_root = first.parent if first.is_file() else first
    else:
        stop_root = Path.cwd().resolve()
    pack: Dict[str, Any] = {
        "enabled": bool(cfg["enabled"]),
        "search_root": str(stop_root),
        "included_files": [],
        "blocked_files": [],
        "bundle_hash": None,
    }
    if not cfg["enabled"]:
        return pack
    seen: set[str] = set()
    included_hashes: List[str] = []
    candidate_dirs: List[Path] = []
    for seed in seed_paths:
        for directory in _iter_lineage_dirs(
            Path(seed),
            stop_root=stop_root,
            max_parent_hops=int(cfg["max_parent_hops"]),
        ):
            token = str(directory)
            if token in seen:
                continue
            seen.add(token)
            candidate_dirs.append(directory)
    max_files = int(cfg["max_files"])
    for directory in candidate_dirs:
        for name in cfg["names"]:
            if len(pack["included_files"]) >= max_files:
                break
            path = directory / name
            if not path.is_file():
                continue
            try:
                raw_text = path.read_text(encoding="utf-8")
            except Exception as exc:
                pack["blocked_files"].append(
                    {
                        "path": str(path),
                        "relative_path": str(path.relative_to(stop_root)) if path.is_relative_to(stop_root) else str(path),
                        "issues": [f"unreadable:{type(exc).__name__}"],
                    }
                )
                continue
            issues = _scan_context_text(raw_text) if cfg["scan_for_injection"] else []
            relative_path = str(path.relative_to(stop_root)) if path.is_relative_to(stop_root) else str(path)
            if issues and cfg["block_on_injection"]:
                pack["blocked_files"].append(
                    {
                        "path": str(path),
                        "relative_path": relative_path,
                        "issues": issues,
                    }
                )
                continue
            body = clip_text(raw_text.strip(), int(cfg["max_chars_per_file"]), f"context_file_{path.name}")
            entry = {
                "path": str(path),
                "relative_path": relative_path,
                "name": path.name,
                "sha256": hash_file(path),
                "issues": issues,
                "content": body,
                "truncated": len(body) < len(raw_text.strip()),
            }
            pack["included_files"].append(entry)
            included_hashes.append(f"{relative_path}\n{entry['sha256']}")
        if len(pack["included_files"]) >= max_files:
            break
    if included_hashes:
        pack["bundle_hash"] = sha256_text("\n\n".join(included_hashes))
    return pack


def materialize_context_file_bundle(
    *,
    run_dir: Path,
    pack: Dict[str, Any],
) -> List[Path]:
    output_paths: List[Path] = []
    context_root = ensure_dir(run_dir / "context_task_programs")
    included = list(pack.get("included_files") or [])
    for idx, entry in enumerate(included, start=1):
        relative_path = str(entry.get("relative_path") or entry.get("name") or f"context_{idx}.md")
        slug = "__".join(part for part in Path(relative_path).parts if part not in {"."})
        target = context_root / f"{idx:02d}__{slug}"
        content = str(entry.get("content") or "").strip()
        rendered = "\n".join(
            [
                "# Local Context File",
                f"Source: {relative_path}",
                "",
                content,
                "",
            ]
        )
        write_text(target, rendered)
        materialized = {
            "materialized_path": str(target),
            "materialized_sha256": hash_file(target),
        }
        entry.update(materialized)
        output_paths.append(target)
    if included or pack.get("blocked_files"):
        write_json(run_dir / "context_file_pack.json", _context_pack_view(pack))
    return output_paths


def prepare_task_program_bundle(
    *,
    run_dir: Path,
    program: Any,
    mandate_program_path: Path | None = None,
) -> Dict[str, Any]:
    seed_paths: List[Path] = []
    if mandate_program_path is not None:
        seed_paths.append(mandate_program_path.resolve())
    else:
        root_value = getattr(program, "root", None)
        seed_paths.append(Path(root_value).resolve() if root_value is not None else run_dir.resolve())
    pack = discover_context_files(program=program, seed_paths=seed_paths)
    task_program_paths = materialize_context_file_bundle(run_dir=run_dir, pack=pack)
    if mandate_program_path is not None:
        task_program_paths.append(mandate_program_path.resolve())
    return {
        "task_program_paths": task_program_paths,
        "context_file_pack": _context_pack_view(pack),
        "prompt_bundle_source_paths": [Path(item["path"]) for item in list(pack.get("included_files") or [])],
    }


def _context_pack_view(pack: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "enabled": bool(pack.get("enabled", True)),
        "search_root": pack.get("search_root"),
        "bundle_hash": pack.get("bundle_hash"),
        "included_files": [
            {
                key: value
                for key, value in item.items()
                if key not in {"content"}
            }
            for item in list(pack.get("included_files") or [])
        ],
        "blocked_files": list(pack.get("blocked_files") or []),
    }
