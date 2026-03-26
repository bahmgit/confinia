from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .util import canonical_json, ensure_dir, hash_file, sha256_text, stable_key, write_json, write_text


def request_kind(request: Dict[str, Any]) -> str:
    explicit = str(request.get("request_kind") or "").strip().lower()
    if explicit:
        return explicit
    if request.get("experiment_spec"):
        return "lab_research"
    if request.get("scenario_spec"):
        return "scenario_lab"
    return "analysis"


def analysis_request_key(request: Dict[str, Any]) -> str:
    kind = request_kind(request)
    return stable_key(
        str(request.get("hypothesis_key") or request.get("context_key") or "global"),
        kind,
        request["title"],
        request["objective"],
        canonical_json(request.get("scenario_spec") or {}) if kind == "scenario_lab" else "",
    )


def is_lab_research_request(request: Dict[str, Any]) -> bool:
    kind = request_kind(request)
    if kind == "lab_research":
        return True
    if kind == "scenario_lab":
        return False
    if request.get("experiment_spec"):
        return True
    preferred_methods = [str(item).strip().lower() for item in request.get("preferred_methods", [])]
    experiment_markers = {
        "walk_forward_research",
        "feature_ablation",
        "regime_scorecard",
        "challenger_retirement_review",
        "alpha_lab_research",
    }
    return any(item in experiment_markers for item in preferred_methods)


def is_scenario_request(request: Dict[str, Any]) -> bool:
    return request_kind(request) == "scenario_lab"


def _merge_text(left: str, right: str) -> str:
    left = left.strip()
    right = right.strip()
    if not left:
        return right
    if not right or right == left:
        return left
    if len(right) > len(left):
        return right
    return left


def _dedupe_strings(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for value in values:
        value = value.strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def _dedupe_sources(values: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    out: List[Dict[str, Any]] = []
    for value in values:
        key = sha256_text(
            "|".join(
                [
                    str(value.get("source_type") or ""),
                    str(value.get("label") or ""),
                    str(value.get("claim") or ""),
                    str(value.get("url") or ""),
                ]
            )
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
    return out


def _merge_array(values: Iterable[str]) -> List[str]:
    return _dedupe_strings(values)


def _merge_scenario_spec(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any]:
    merged = {**left}
    for key, value in right.items():
        if isinstance(value, list):
            merged[key] = _merge_array(list(merged.get(key, [])) + [str(item) for item in value])
        elif value not in (None, ""):
            merged[key] = value
    return merged


def collect_analysis_requests(
    reports: Dict[str, Dict[str, Any]], *, max_requests: int
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for role_name, report in reports.items():
        for request in report.get("analysis_requests", []):
            if is_lab_research_request(request):
                continue
            request_key = analysis_request_key(request)
            existing = merged.get(request_key)
            if existing is None:
                merged[request_key] = {
                    **request,
                    "request_kind": request_kind(request),
                    "request_key": request_key,
                    "context_key": request.get("context_key"),
                    "requested_by_roles": [role_name],
                    "preferred_methods": list(request.get("preferred_methods", [])),
                    "preferred_deliverables": list(request.get("preferred_deliverables", [])),
                    "data_sources": list(request.get("data_sources", [])),
                    "cited_sources": list(request.get("cited_sources", [])),
                    "scenario_spec": dict(request.get("scenario_spec") or {}),
                }
                continue
            existing["requested_by_roles"] = _dedupe_strings(existing["requested_by_roles"] + [role_name])
            existing["priority"] = max(int(existing.get("priority", 1)), int(request.get("priority", 1)))
            existing["scope_markdown"] = _merge_text(existing.get("scope_markdown", ""), request.get("scope_markdown", ""))
            existing["preferred_methods"] = _dedupe_strings(existing.get("preferred_methods", []) + list(request.get("preferred_methods", [])))
            existing["preferred_deliverables"] = _dedupe_strings(existing.get("preferred_deliverables", []) + list(request.get("preferred_deliverables", [])))
            existing["data_sources"] = _dedupe_strings(existing.get("data_sources", []) + list(request.get("data_sources", [])))
            existing["cited_sources"] = _dedupe_sources(existing.get("cited_sources", []) + list(request.get("cited_sources", [])))
            existing["context_key"] = existing.get("context_key") or request.get("context_key")
            existing["scenario_spec"] = _merge_scenario_spec(
                dict(existing.get("scenario_spec") or {}),
                dict(request.get("scenario_spec") or {}),
            )
    ordered = sorted(
        merged.values(),
        key=lambda item: (-int(item.get("priority", 1)), -len(item.get("requested_by_roles", [])), item["request_key"]),
    )
    return ordered[: max(0, max_requests)]


def collect_lab_research_requests(
    reports: Dict[str, Dict[str, Any]], *, max_requests: int
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for role_name, report in reports.items():
        for request in report.get("analysis_requests", []):
            if not is_lab_research_request(request):
                continue
            request_key = analysis_request_key(request)
            existing = merged.get(request_key)
            if existing is None:
                merged[request_key] = {
                    **request,
                    "request_kind": request_kind(request),
                    "request_key": request_key,
                    "requested_by_roles": [role_name],
                    "preferred_methods": list(request.get("preferred_methods", [])),
                    "preferred_deliverables": list(request.get("preferred_deliverables", [])),
                    "data_sources": list(request.get("data_sources", [])),
                    "cited_sources": list(request.get("cited_sources", [])),
                    "experiment_spec": dict(request.get("experiment_spec") or {}),
                }
                continue
            existing["requested_by_roles"] = _dedupe_strings(existing["requested_by_roles"] + [role_name])
            existing["priority"] = max(int(existing.get("priority", 1)), int(request.get("priority", 1)))
            existing["scope_markdown"] = _merge_text(existing.get("scope_markdown", ""), request.get("scope_markdown", ""))
            existing["preferred_methods"] = _dedupe_strings(existing.get("preferred_methods", []) + list(request.get("preferred_methods", [])))
            existing["preferred_deliverables"] = _dedupe_strings(existing.get("preferred_deliverables", []) + list(request.get("preferred_deliverables", [])))
            existing["data_sources"] = _dedupe_strings(existing.get("data_sources", []) + list(request.get("data_sources", [])))
            existing["cited_sources"] = _dedupe_sources(existing.get("cited_sources", []) + list(request.get("cited_sources", [])))
            existing["experiment_spec"] = {**existing.get("experiment_spec", {}), **dict(request.get("experiment_spec") or {})}
    ordered = sorted(
        merged.values(),
        key=lambda item: (-int(item.get("priority", 1)), -len(item.get("requested_by_roles", [])), item["request_key"]),
    )
    return ordered[: max(0, max_requests)]


def prepare_analysis_workspace(
    *,
    analysis_root: Path,
    request: Dict[str, Any],
    packet_view: Dict[str, Any],
    forum_context: str,
    source_policy: Dict[str, Any],
    data_access: Dict[str, Any],
) -> Path:
    workspace_dir = ensure_dir(analysis_root / request["request_key"])
    write_json(workspace_dir / "analysis_request.json", request)
    write_json(workspace_dir / "research_packet_view.json", packet_view)
    write_text(workspace_dir / "forum_context.md", forum_context)
    write_json(workspace_dir / "source_policy.json", source_policy)
    write_json(workspace_dir / "data_access.json", data_access)
    write_text(
        workspace_dir / "README.md",
        "\n".join(
            [
                f"# Analysis Workspace {request['request_key']}",
                "",
                "This workspace is the only writable surface for the analysis worker.",
                "",
                "Allowed:",
                "- create markdown/json/notebook/image/html/csv artifacts here",
                "- run read-only SQL against the configured data sources",
                "- use web research only when it materially improves the analysis",
                "",
                "Forbidden:",
                "- editing source code, prompts, configs, or docs",
                "- writing outside this directory",
                "- mutating any database or backend state",
            ]
        ),
    )
    return workspace_dir


def verify_created_artifacts(report: Dict[str, Any], workspace_dir: Path) -> List[Dict[str, Any]]:
    verified: List[Dict[str, Any]] = []
    workspace_dir = workspace_dir.resolve()
    for item in report.get("created_artifacts", []):
        relative_path = str(item["relative_path"])
        artifact_path = (workspace_dir / relative_path).resolve()
        if workspace_dir not in artifact_path.parents and artifact_path != workspace_dir:
            raise RuntimeError(f"analysis artifact escapes workspace: {relative_path}")
        if not artifact_path.exists() or not artifact_path.is_file():
            raise RuntimeError(f"analysis artifact missing: {relative_path}")
        verified.append(
            {
                **item,
                "path": str(artifact_path),
                "sha256": hash_file(artifact_path),
            }
        )
    return verified


def build_workspace_manifest(workspace_dir: Path) -> Dict[str, Any]:
    workspace_dir = workspace_dir.resolve()
    files: List[Dict[str, Any]] = []
    for path in sorted(p for p in workspace_dir.rglob('*') if p.is_file()):
        files.append(
            {
                "relative_path": str(path.relative_to(workspace_dir)),
                "size_bytes": path.stat().st_size,
                "sha256": hash_file(path),
            }
        )
    return {
        "workspace_dir": str(workspace_dir),
        "file_count": len(files),
        "files": files,
    }


def render_analysis_report(report: Dict[str, Any], verified_artifacts: Sequence[Dict[str, Any]]) -> str:
    lines = [
        f"# Analysis Report {report['request_key']}",
        "",
        f"- Request: {report['request_title']}",
        f"- Hypothesis: {report.get('hypothesis_key') or 'global'}",
        f"- Status: {report['status']}",
        f"- Summary: {report['summary']}",
        "",
        "## Methodology",
    ]
    if not report.get("methodology"):
        lines.append("- None recorded.")
    for item in report.get("methodology", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Key Findings"])
    if not report.get("key_findings"):
        lines.append("- None recorded.")
    for item in report.get("key_findings", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Follow-up Questions"])
    if not report.get("follow_up_questions"):
        lines.append("- None.")
    for item in report.get("follow_up_questions", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Artifacts"])
    if not verified_artifacts:
        lines.append("- None created.")
    for item in verified_artifacts:
        lines.append(f"- {item['artifact_kind']}: {item['description']} ({item['path']})")
    lines.extend(["", "## Sources"])
    if not report.get("cited_sources"):
        lines.append("- None recorded.")
    for item in report.get("cited_sources", []):
        lines.append(f"- {item['source_type']} | {item['label']}: {item['claim']}")
        if item.get("url"):
            lines.append(f"  {item['url']}")
    lines.append("")
    return "\n".join(lines)
