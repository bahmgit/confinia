from __future__ import annotations

from typing import Any, Dict, List

from .util import excerpt, stable_key


def _publishability_checks(finding: Dict[str, Any]) -> Dict[str, bool]:
    return {
        "candidate_flag": bool(finding.get("publication_candidate")),
        "evidence_backed": bool(finding.get("evidence")),
        "specific_title": bool(str(finding.get("title", "")).strip()),
        "non_empty_finding": bool(str(finding.get("finding", "")).strip()),
        "actionable": bool(str(finding.get("recommended_action", "")).strip()),
    }


def derive_process_publications(process_report: Dict[str, Any], limit: int = 24) -> List[Dict[str, Any]]:
    publications: List[Dict[str, Any]] = []
    findings = process_report.get("process_findings")
    if findings is None:
        findings = process_report.get("findings", [])
    cycle_decision = str(process_report.get("cycle_decision") or "unknown").strip() or "unknown"
    created_at_utc = process_report.get("created_at_utc") or process_report.get("generated_at_utc")
    for finding in findings:
        checks = _publishability_checks(finding)
        if not all(checks.values()):
            continue
        recommended_action = str(finding.get("recommended_action", "")).strip()
        publication_target = {
            "publish_external": "external",
            "publish_internal": "internal",
        }.get(recommended_action, "internal")
        publication_key = stable_key(
            process_report["run_id"],
            str(finding.get("title", "")),
            str(finding.get("finding", "")),
            max_slug_len=40,
        )
        source_role = str(finding.get("source_role") or "unknown").strip() or "unknown"
        publication = {
            "publication_key": publication_key,
            "run_id": process_report["run_id"],
            "publication_lane": "process",
            "source_kind": "process_report",
            "status": "candidate",
            "title": finding["title"],
            "summary": excerpt(str(finding.get("finding", "")), 240),
            "body_markdown": str(finding.get("finding", "")).strip(),
            "source_role": source_role,
            "recommended_action": recommended_action,
            "publication_target": publication_target,
            "evidence": list(finding.get("evidence", [])),
            "tags": ["process", source_role, cycle_decision, publication_target],
            "publishability_checks": checks,
            "created_at_utc": created_at_utc,
            "report_json_path": process_report.get("report_json_path"),
            "report_md_path": process_report.get("report_md_path"),
        }
        publications.append(publication)
        if len(publications) >= limit:
            break
    return publications


def derive_frontier_publications(frontier_report: Dict[str, Any], limit: int = 24) -> List[Dict[str, Any]]:
    publications: List[Dict[str, Any]] = []
    for finding in frontier_report.get("publication_candidates", []):
        title = str(finding.get("title", "")).strip()
        summary = str(finding.get("summary", "")).strip()
        body_markdown = str(finding.get("body_markdown", "")).strip()
        publication_target = str(finding.get("publication_target", "internal")).strip() or "internal"
        if not title or not summary or not body_markdown:
            continue
        publication_key = stable_key(
            frontier_report["frontier_run_id"],
            title,
            body_markdown,
            max_slug_len=40,
        )
        publications.append(
            {
                "publication_key": publication_key,
                "run_id": frontier_report["frontier_run_id"],
                "source_run_id": frontier_report["source_run_id"],
                "publication_lane": "frontier",
                "source_kind": "frontier_report",
                "status": "candidate",
                "title": title,
                "summary": excerpt(summary, 240),
                "body_markdown": body_markdown,
                "source_role": "frontier_explorer",
                "recommended_action": "publish_external" if publication_target == "external" else "publish_internal",
                "publication_target": publication_target,
                "evidence": list(finding.get("evidence", [])),
                "tags": list(dict.fromkeys(["frontier", *finding.get("tags", []), publication_target])),
                "created_at_utc": frontier_report.get("created_at_utc"),
                "report_json_path": frontier_report.get("report_json_path"),
                "report_md_path": frontier_report.get("report_md_path"),
            }
        )
        if len(publications) >= limit:
            break
    return publications
