from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence

from .truth_intelligence import compact_truth_scorecard
from .util import ensure_dir, stable_key, utc_timestamp, write_json, write_text


def _html_shell(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
body {{ margin:0; padding:24px; font-family: Menlo, Monaco, monospace; background:#07111f; color:#e2e8f0; }}
main {{ max-width:1120px; margin:0 auto; }}
section {{ background:#0f172a; border:1px solid rgba(148,163,184,0.16); border-radius:18px; padding:18px; margin-bottom:18px; }}
h1,h2,h3 {{ margin-top:0; }}
pre {{ white-space:pre-wrap; overflow-wrap:anywhere; background:rgba(2,6,23,0.55); padding:12px; border-radius:12px; }}
table {{ width:100%; border-collapse:collapse; }}
th,td {{ border-bottom:1px solid rgba(148,163,184,0.16); text-align:left; padding:8px; vertical-align:top; }}
</style>
</head>
<body><main>{body}</main></body></html>"""


def _proposal_outcome_summary(outcomes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    settled = [row for row in outcomes if row.get("status") == "settled"]
    if not settled:
        return {"settled_count": 0, "avg_signed_return_bps": None, "hit_rate": None}
    signed = [float(row["signed_return_bps"]) for row in settled if row.get("signed_return_bps") is not None]
    hits = [1.0 for row in settled if row.get("hit") is True]
    return {
        "settled_count": len(settled),
        "avg_signed_return_bps": (sum(signed) / len(signed)) if signed else None,
        "hit_rate": (sum(hits) / len(settled)) if settled else None,
    }


def _trace_summary(role_executions: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "role_count": len(role_executions),
        "total_duration_sec": sum(float(item.get("duration_sec") or 0.0) for item in role_executions),
        "command_count": sum(int(item.get("command_count") or 0) for item in role_executions),
        "web_search_count": sum(int(item.get("web_search_count") or 0) for item in role_executions),
        "agent_message_count": sum(int(item.get("agent_message_count") or 0) for item in role_executions),
        "roles": [
            {
                "role_name": item["role_name"],
                "duration_sec": float(item.get("duration_sec") or 0.0),
                "command_count": int(item.get("command_count") or 0),
                "web_search_count": int(item.get("web_search_count") or 0),
            }
            for item in role_executions
        ],
    }


def _evidence_graph(
    *,
    run_id: str,
    proposals: Sequence[Dict[str, Any]],
    case_reports: Sequence[Dict[str, Any]],
    analysis_reports: Sequence[Dict[str, Any]],
    research_jobs: Sequence[Dict[str, Any]],
    adjudications: Sequence[Dict[str, Any]],
    contracts: Sequence[Dict[str, Any]],
    latest_research: Dict[str, Any] | None,
) -> Dict[str, Any]:
    nodes: List[Dict[str, Any]] = [{"id": f"run:{run_id}", "kind": "run", "label": run_id}]
    edges: List[Dict[str, Any]] = []
    for row in case_reports:
        node_id = f"case:{row['case_key']}"
        nodes.append({"id": node_id, "kind": "case_report", "label": row["title"], "summary": row["summary"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
    for row in proposals:
        node_id = f"proposal:{row['proposal_key']}"
        nodes.append({"id": node_id, "kind": "proposal", "label": f"{row['action']} {row['venue']}", "summary": row["summary"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
        if row.get("case_key"):
            edges.append({"from": f"case:{row['case_key']}", "to": node_id, "kind": "supports"})
    for row in analysis_reports:
        node_id = f"analysis:{row['request_key']}"
        nodes.append({"id": node_id, "kind": "analysis_report", "label": row["request_title"], "summary": row["summary"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
    for row in research_jobs:
        node_id = f"job:{row['job_key']}"
        nodes.append({"id": node_id, "kind": "research_job", "label": row["title"], "summary": row.get("summary") or row["objective"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
    for row in adjudications:
        node_id = f"adj:{row['id']}"
        nodes.append({"id": node_id, "kind": "adjudication", "label": row["disposition"], "summary": row["provisional_truth"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
        if row.get("hypothesis_key"):
            for proposal in proposals:
                if proposal.get("hypothesis_key") == row.get("hypothesis_key"):
                    edges.append({"from": f"proposal:{proposal['proposal_key']}", "to": node_id, "kind": "adjudicated_by"})
    for row in contracts:
        node_id = f"contract:{row['contract_key']}"
        nodes.append({"id": node_id, "kind": "forecast_contract", "label": row["contract_kind"], "summary": row["question"]})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
        if row.get("hypothesis_key"):
            for proposal in proposals:
                if proposal.get("hypothesis_key") == row.get("hypothesis_key"):
                    edges.append({"from": f"proposal:{proposal['proposal_key']}", "to": node_id, "kind": "tested_by"})
    if latest_research:
        node_id = f"lab_research:{latest_research.get('research_key') or 'latest'}"
        nodes.append({"id": node_id, "kind": "lab_research", "label": "latest lab research", "summary": latest_research.get("summary")})
        edges.append({"from": f"run:{run_id}", "to": node_id, "kind": "contains"})
        for proposal in proposals:
            edges.append({"from": f"proposal:{proposal['proposal_key']}", "to": node_id, "kind": "numeric_context"})
    return {"nodes": nodes, "edges": edges}


def _render_run_audit_markdown(pack: Dict[str, Any]) -> str:
    lines = [
        f"# Run Audit Pack {pack['run_id']}",
        "",
        f"- Generated at: {pack['generated_at_utc']}",
        f"- Cycle decision: {pack['cycle_decision']}",
        f"- Executive summary: {pack['executive_summary']}",
        f"- Process summary: {pack['process_summary']}",
        "",
        "## Proposal Scorecard",
    ]
    truth_scorecard = compact_truth_scorecard(pack.get("truth_scorecard") or {})
    if truth_scorecard.get("contract_count"):
        lines[8:8] = [
            "## Truth Scorecard",
            (
                f"- contracts={truth_scorecard.get('contract_count')} open={truth_scorecard.get('open_count')} "
                f"resolved={truth_scorecard.get('resolved_count')}"
            ),
            (
                f"- overall_accuracy={(truth_scorecard.get('overall') or {}).get('accuracy')} "
                f"chief_accuracy={(truth_scorecard.get('chief_accuracy') or {}).get('accuracy')} "
                f"abstention_precision={(truth_scorecard.get('abstention_precision') or {}).get('accuracy')}"
            ),
            (
                f"- skeptic_rescue_rate={((truth_scorecard.get('skeptic_rescue') or {}).get('rescue_rate'))} "
                f"drift_delta={((truth_scorecard.get('drift') or {}).get('accuracy_delta'))}"
            ),
            "",
        ]
    for row in pack.get("proposal_scorecard", {}).get("by_horizon", []):
        lines.append(
            f"- {row['horizon_hours']}h | settled={row['settled_count']} | hit_rate={row.get('hit_rate')} | avg_signed_return_bps={row.get('avg_signed_return_bps')}"
        )
    lines.extend(["", "## Proposals"])
    if not pack.get("proposals"):
        lines.append("- None.")
    for row in pack.get("proposals", []):
        summary = row.get("outcome_summary") or {}
        lines.append(
            f"- {row['action']} {row['venue']} | conf={row['confidence']:.2f} | settled={summary.get('settled_count')} | hit_rate={summary.get('hit_rate')}"
        )
        lines.append(f"  {row['thesis']}")
    lines.extend(["", "## Trace Summary"])
    trace = pack.get("trace_summary") or {}
    lines.append(f"- roles={trace.get('role_count')} duration_sec={trace.get('total_duration_sec')}")
    lines.append("")
    return "\n".join(lines)


def _render_proposal_audit_markdown(pack: Dict[str, Any]) -> str:
    proposal = pack["proposal"]
    adjudication = pack.get("adjudication") or {}
    lines = [
        f"# Proposal Audit Pack {proposal['proposal_key']}",
        "",
        f"- Action: {proposal['action']}",
        f"- Venue: {proposal['venue']}",
        f"- Expression: {proposal['expression']}",
        f"- Confidence: {proposal['confidence']:.2f}",
        f"- Novelty: {proposal['novelty_score']:.2f}",
        "",
        "## Thesis",
        proposal["thesis"],
        "",
        "## Why Now",
        proposal["why_now"],
        "",
        "## Numeric Evidence",
        proposal["numeric_evidence_summary"],
        "",
        "## Challenge Record",
        f"- Strongest dissent: {adjudication.get('strongest_dissent') or 'None'}",
        f"- Provisional truth: {adjudication.get('provisional_truth') or 'None'}",
        "",
        "## Outcomes",
    ]
    if not pack.get("outcomes"):
        lines.append("- None.")
    for row in pack.get("outcomes", []):
        lines.append(
            f"- {row['horizon_hours']}h | {row['status']} | signed_return_bps={row.get('signed_return_bps')} | max_favorable_bps={row.get('max_favorable_bps')} | max_adverse_bps={row.get('max_adverse_bps')}"
        )
    lines.extend(["", "## Analysis Reports"])
    if not pack.get("analysis_reports"):
        lines.append("- None.")
    for row in pack.get("analysis_reports", []):
        lines.append(f"- {row['request_title']}: {row['summary']}")
    lines.append("")
    return "\n".join(lines)


def _render_simple_html(title: str, markdown: str) -> str:
    sections = "".join(f"<p>{line}</p>" if line and not line.startswith("#") else f"<h2>{line.lstrip('# ').strip()}</h2>" for line in markdown.splitlines())
    return _html_shell(title, sections)


def build_audit_packs(
    *,
    storage,
    run_id: str,
    run_dir: Path,
    packet: Dict[str, Any],
    chief_output: Dict[str, Any],
    process_report: Dict[str, Any],
) -> Dict[str, Any]:
    audit_root = ensure_dir(run_dir / "audit")
    proposals = storage.load_run_proposals(run_id)
    for row in proposals:
        row["outcomes"] = storage.load_proposal_outcomes(row["proposal_key"])
        row["outcome_summary"] = _proposal_outcome_summary(row["outcomes"])
    case_reports = storage.load_run_case_reports(run_id)
    analysis_reports = storage.load_run_analysis_reports(run_id)
    research_jobs = storage.load_run_research_jobs(run_id)
    adjudications = storage.load_run_adjudications(run_id)
    contracts = storage.load_run_forecast_contracts(run_id)
    flaws = storage.load_run_flaw_assessments(run_id)
    role_assessments = storage.load_run_role_assessments(run_id)
    role_executions = storage.load_run_role_executions(run_id)
    run_events = storage.load_run_events(run_id)
    latest_research = ((packet.get("alpha_lab_pack") or {}).get("latest_research")) if isinstance(packet, dict) else None

    graph = _evidence_graph(
        run_id=run_id,
        proposals=proposals,
        case_reports=case_reports,
        analysis_reports=analysis_reports,
        research_jobs=research_jobs,
        adjudications=adjudications,
        contracts=contracts,
        latest_research=latest_research,
    )
    run_pack = {
        "generated_at_utc": utc_timestamp(),
        "run_id": run_id,
        "cycle_decision": chief_output["cycle_decision"],
        "executive_summary": chief_output["executive_summary"],
        "provisional_truth_summary": chief_output.get("provisional_truth_summary"),
        "process_summary": process_report.get("summary"),
        "proposal_scorecard": storage.load_proposal_scorecard(),
        "truth_scorecard": storage.load_truth_scorecard(),
        "trace_summary": _trace_summary(role_executions),
        "proposals": proposals,
        "case_reports": case_reports,
        "analysis_reports": analysis_reports,
        "research_jobs": research_jobs,
        "adjudications": adjudications,
        "forecast_contracts": contracts,
        "flaw_assessments": flaws,
        "role_assessments": role_assessments,
        "recent_events": run_events[-16:],
        "latest_research": latest_research,
        "evidence_graph": graph,
    }
    run_json = audit_root / "run_audit_pack.json"
    run_md = audit_root / "run_audit_pack.md"
    run_html = audit_root / "run_audit_pack.html"
    run_md_text = _render_run_audit_markdown(run_pack)
    write_json(run_json, run_pack)
    write_text(run_md, run_md_text)
    write_text(run_html, _render_simple_html(f"Run Audit {run_id}", run_md_text))
    run_audit_key = stable_key(run_id, "run_audit")
    storage.record_audit_pack(
        audit_key=run_audit_key,
        run_id=run_id,
        case_key=None,
        proposal_key=None,
        scope_kind="run",
        title=f"Run audit {run_id}",
        summary=chief_output["executive_summary"],
        report_json_path=run_json,
        report_md_path=run_md,
        report_html_path=run_html,
    )

    proposal_audits: List[Dict[str, Any]] = []
    proposal_root = ensure_dir(audit_root / "proposals")
    for proposal in proposals:
        linked_analysis = [
            item
            for item in analysis_reports
            if item.get("hypothesis_key") == proposal.get("hypothesis_key") or item.get("case_key") == proposal.get("case_key")
        ]
        linked_jobs = [
            item
            for item in research_jobs
            if item.get("source_hypothesis_key") == proposal.get("hypothesis_key") or item.get("source_case_key") == proposal.get("case_key")
        ]
        linked_contracts = [
            item
            for item in contracts
            if item.get("hypothesis_key") in (proposal.get("hypothesis_key"), None)
        ]
        adjudication = next(
            (item for item in adjudications if item.get("hypothesis_key") == proposal.get("hypothesis_key")),
            None,
        )
        linked_case = next((item for item in case_reports if item.get("case_key") == proposal.get("case_key")), None)
        proposal_pack = {
            "generated_at_utc": utc_timestamp(),
            "run_id": run_id,
            "proposal": proposal,
            "case_report": linked_case,
            "adjudication": adjudication,
            "analysis_reports": linked_analysis,
            "research_jobs": linked_jobs,
            "forecast_contracts": linked_contracts,
            "flaw_assessments": [
                item
                for item in flaws
                if item.get("hypothesis_key") == proposal.get("hypothesis_key") or item.get("case_key") == proposal.get("case_key")
            ],
            "latest_research": latest_research,
            "outcomes": proposal.get("outcomes", []),
            "outcome_summary": proposal.get("outcome_summary", {}),
            "evidence_graph": _evidence_graph(
                run_id=run_id,
                proposals=[proposal],
                case_reports=[linked_case] if linked_case else [],
                analysis_reports=linked_analysis,
                research_jobs=linked_jobs,
                adjudications=[adjudication] if adjudication else [],
                contracts=linked_contracts,
                latest_research=latest_research,
            ),
        }
        proposal_dir = ensure_dir(proposal_root / proposal["proposal_key"])
        proposal_json = proposal_dir / "proposal_audit_pack.json"
        proposal_md = proposal_dir / "proposal_audit_pack.md"
        proposal_html = proposal_dir / "proposal_audit_pack.html"
        proposal_md_text = _render_proposal_audit_markdown(proposal_pack)
        write_json(proposal_json, proposal_pack)
        write_text(proposal_md, proposal_md_text)
        write_text(proposal_html, _render_simple_html(f"Proposal Audit {proposal['proposal_key']}", proposal_md_text))
        audit_key = stable_key(run_id, proposal["proposal_key"], "proposal_audit")
        storage.record_audit_pack(
            audit_key=audit_key,
            run_id=run_id,
            case_key=proposal.get("case_key"),
            proposal_key=proposal["proposal_key"],
            scope_kind="proposal",
            title=f"Proposal audit {proposal['proposal_key']}",
            summary=proposal["summary"],
            report_json_path=proposal_json,
            report_md_path=proposal_md,
            report_html_path=proposal_html,
        )
        proposal_audits.append(
            {
                "audit_key": audit_key,
                "proposal_key": proposal["proposal_key"],
                "report_json_path": str(proposal_json),
                "report_md_path": str(proposal_md),
                "report_html_path": str(proposal_html),
            }
        )
    manifest = {
        "generated_at_utc": utc_timestamp(),
        "run_id": run_id,
        "run_audit_key": run_audit_key,
        "proposal_audits": proposal_audits,
        "run_report_json_path": str(run_json),
        "run_report_md_path": str(run_md),
        "run_report_html_path": str(run_html),
    }
    write_json(audit_root / "audit_manifest.json", manifest)
    return manifest
