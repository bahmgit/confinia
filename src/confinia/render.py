from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, Iterable, List

from .truth_intelligence import compact_truth_scorecard
from .util import compact_head_tail, excerpt


def _iter_section_rows(rows: Iterable[Dict[str, Any]] | None, *, head: int = 3, tail: int = 3) -> List[Dict[str, Any]]:
    items = [dict(item) for item in (rows or [])]
    compacted = compact_head_tail(items, head=head, tail=tail)
    rendered: List[Dict[str, Any]] = []
    for item in compacted:
        if isinstance(item, dict) and "_prompt_note" in item:
            rendered.append({"_compression_note": str(item["_prompt_note"])})
        elif isinstance(item, dict):
            rendered.append(item)
    return rendered


def render_markdown_brief(brief: Dict[str, Any]) -> str:
    truth_scorecard = compact_truth_scorecard(brief.get("truth_scorecard") or {})
    lines = [
        f"# Confinia Brief {brief.get('brief_date_utc') or brief.get('generated_at_utc') or 'undated'}",
        "",
        "## Executive Summary",
        brief["executive_summary"],
        "",
        "## Provisional Desk Truth",
        brief.get("provisional_truth_summary", "No provisional truth recorded."),
        "",
        "## Scarcity Decision",
        f"- Cycle decision: {brief['cycle_decision']}",
        f"- Scarcity explanation: {brief.get('scarcity_explanation', 'No explicit scarcity explanation recorded.')}",
        f"- Recommended sleep: {brief.get('recommended_sleep_seconds', 0)}s",
        "",
        "## Forum Highlights",
    ]
    if brief.get("settlement_status") or brief.get("settlement_summary"):
        lines[-1:-1] = [
            "## Settlement",
            f"- Status: {brief.get('settlement_status') or 'unspecified'}",
            f"- Summary: {brief.get('settlement_summary') or 'None'}",
            "",
        ]
    if truth_scorecard.get("contract_count"):
        lines[-1:-1] = [
            "## Truth Scorecard",
            f"- Contracts: {truth_scorecard.get('contract_count')} total | open {truth_scorecard.get('open_count')} | resolved {truth_scorecard.get('resolved_count')}",
            (
                f"- Overall accuracy: {(truth_scorecard.get('overall') or {}).get('accuracy')} | "
                f"chief accuracy: {(truth_scorecard.get('chief_accuracy') or {}).get('accuracy')} | "
                f"abstention precision: {(truth_scorecard.get('abstention_precision') or {}).get('accuracy')}"
            ),
            (
                f"- Skeptic rescue rate: {((truth_scorecard.get('skeptic_rescue') or {}).get('rescue_rate'))} | "
                f"accuracy drift delta: {((truth_scorecard.get('drift') or {}).get('accuracy_delta'))}"
            ),
            "",
        ]
    for item in brief.get("forum_highlights", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Case Reports"])
    if not brief.get("case_reports"):
        lines.append("- No active case reports attached.")
    for item in brief.get("case_reports", []):
        lines.extend(
            [
                f"### `{item['case_key']}` [{item['status']}] {item['title']}",
                f"- Kind: {item['case_kind']}",
                f"- Priority: {item['priority']}",
                f"- Decision: {item['cycle_decision']}",
                f"- Summary: {item['executive_summary']}",
                f"- Provisional truth: {item.get('provisional_truth_summary') or 'None'}",
            ]
        )
    lines.extend(["", "## Ranked Proposals"])
    if not brief.get("ranked_proposals"):
        lines.append("- No proposals cleared escalation.")
    for idx, proposal in enumerate(brief.get("ranked_proposals", []), start=1):
        lines.extend(
            [
                f"### {idx}. {proposal['action']} | {proposal['venue']} | {proposal['expression']}",
                f"- Hypothesis: `{proposal['hypothesis_key']}`",
                f"- Thesis: {proposal['thesis']}",
                f"- Why now: {proposal['why_now']}",
                f"- Trigger: {proposal['trigger']}",
                f"- Invalidation: {proposal['invalidation']}",
                f"- Position interaction: {proposal['position_interaction']}",
                f"- Max loss expression: {proposal['max_loss_expression']}",
                f"- Confidence: {proposal['confidence']:.2f}",
                f"- Novelty: {proposal['novelty_score']:.2f}",
            ]
        )
        for warning in proposal.get("missing_context_warnings", []):
            lines.append(f"- Missing context warning: {warning}")
    lines.extend(["", "## Adjudications"])
    if not brief.get("adjudications"):
        lines.append("- No adjudications recorded.")
    for item in brief.get("adjudications", []):
        lines.extend(
            [
                f"### `{item['hypothesis_key']}` [{item['disposition']}]",
                f"- Provisional truth: {item['provisional_truth']}",
                f"- Strongest dissent: {item['strongest_dissent']}",
                f"- Confidence: {item['adjudication_confidence']:.2f}",
                f"- Settlement horizon: {item['settlement_horizon']}",
                f"- Settlement deadline: {item.get('settlement_deadline_utc') or 'unbounded'}",
                f"- Abstention rationale: {item['abstention_rationale']}",
            ]
        )
        for criterion in item.get("settlement_criteria", []):
            lines.append(f"- Settlement criterion: {criterion}")
    lines.extend(["", "## Forecast Contracts"])
    if not brief.get("forecast_contracts"):
        lines.append("- No forecast contracts issued.")
    for item in brief.get("forecast_contracts", []):
        lines.extend(
            [
                f"- {item['owner_role']} | {item['contract_kind']} | {item.get('hypothesis_key') or 'global'}",
                f"  Question: {item['question']}",
                f"  Prediction: {item['prediction']}",
                f"  Deadline: {item.get('settlement_deadline_utc') or 'unbounded'}",
                f"  Confidence: {item['confidence']:.2f}",
            ]
        )
    lines.extend(["", "## Role Assessments"])
    if not brief.get("role_assessments"):
        lines.append("- No role assessments recorded.")
    for item in brief.get("role_assessments", []):
        lines.append(
            f"- {item['subject_role']} | {item['contribution_class']} | credit {item['provisional_credit']:.2f}: {item['rationale']}"
        )
    lines.extend(["", "## Process Findings"])
    if not brief.get("process_findings"):
        lines.append("- No process findings recorded.")
    for item in brief.get("process_findings", []):
        lines.append(f"- {item['title']}: {item['finding']}")
        for evidence in item.get("evidence", []):
            lines.append(f"  Evidence: {evidence}")
        lines.append(
            f"  Action: {item['recommended_action']} | publication candidate: {item['publication_candidate']}"
        )
    lines.extend(["", "## Monitoring Board"])
    for item in brief.get("monitoring_board", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Open Questions"])
    for item in brief.get("open_questions", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Operator Questions"])
    for item in brief.get("operator_questions", []):
        lines.append(f"- {item}")
    if brief.get("indicator_requests"):
        lines.extend(["", "## Indicator Requests"])
        for request in brief["indicator_requests"]:
            lines.append(f"- `{request['label_namespace']}` {request['title']}: {request['objective']}")
    if brief.get("analysis_reports"):
        lines.extend(["", "## Analysis Reports"])
        for report in brief["analysis_reports"]:
            lines.append(f"- [{report['status']}] {report['request_title']} ({report['request_key']}): {report['summary']}")
            for finding in report.get("key_findings", [])[:3]:
                lines.append(f"  Finding: {finding}")
    if brief.get("async_research_jobs") or brief.get("async_failed_jobs"):
        lines.extend(["", "## Async Research Settlement"])
        if not brief.get("async_research_jobs"):
            lines.append("- No completed async research jobs.")
        for job in brief.get("async_research_jobs", []):
            lines.append(f"- [{job.get('job_kind')}] {job.get('title')}: {job.get('summary') or 'None'}")
        failures = list(brief.get("async_failed_jobs", []) or [])
        lines.extend(["", "## Async Research Failures"])
        if not failures:
            lines.append("- None.")
        for job in failures:
            lines.append(
                f"- [{job.get('job_kind')}] {job.get('title')}: {job.get('error_text') or job.get('summary') or 'None'}"
            )
    lines.append("")
    return "\n".join(lines)


def render_forum_snapshot(
    posts: List[Dict[str, Any]],
    hypotheses: List[Dict[str, Any]],
    recent_events: List[Dict[str, Any]] | None = None,
    active_cases: List[Dict[str, Any]] | None = None,
    recent_case_reports: List[Dict[str, Any]] | None = None,
    indicator_requests: List[Dict[str, Any]] | None = None,
    recent_process_reports: List[Dict[str, Any]] | None = None,
    recent_process_publications: List[Dict[str, Any]] | None = None,
    recent_frontier_reports: List[Dict[str, Any]] | None = None,
    recent_frontier_publications: List[Dict[str, Any]] | None = None,
    open_forecast_contracts: List[Dict[str, Any]] | None = None,
    recent_proposals: List[Dict[str, Any]] | None = None,
    proposal_scorecard: Dict[str, Any] | None = None,
    truth_scorecard: Dict[str, Any] | None = None,
    recent_audit_packs: List[Dict[str, Any]] | None = None,
    recent_analysis_reports: List[Dict[str, Any]] | None = None,
) -> str:
    compact_truth = compact_truth_scorecard(truth_scorecard or {})
    lines = ["# Forum Snapshot", "", "## Active Cases"]
    if not active_cases:
        lines.append("- None.")
    for row in _iter_section_rows(active_cases, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- `{row['case_key']}` [{row['status']}] P{row['priority']} {row['title']}")
        lines.append(f"  Kind: {row['case_kind']} | Summary: {excerpt(row['summary'], 220)}")
    lines.extend(["", "## Active Hypotheses"])
    if not hypotheses:
        lines.append("- None.")
    for row in _iter_section_rows(hypotheses, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(
            f"- `{row['hypothesis_key']}` [{row['status']}] support={row['support_votes']} oppose={row['oppose_votes']} watch={row['watch_votes']}: {row['title']}"
        )
        lines.append(f"  {excerpt(row['thesis'], 220)}")
    lines.extend(["", "## Posts"])
    if not posts:
        lines.append("- None.")
    for row in _iter_section_rows(posts, head=4, tail=3):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(
            f"- {row['created_at_utc']} {row['role']} {row['post_type']} {row.get('hypothesis_key') or '-'}: {row['title']}"
        )
        lines.append(f"  {excerpt(row['body_markdown'], 260)}")
    lines.extend(["", "## Events"])
    if not recent_events:
        lines.append("- None.")
    for row in _iter_section_rows(recent_events, head=3, tail=3):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} [{row['severity']}] {row['event_type']}: {row['title']}")
        lines.append(f"  {excerpt(row['body_markdown'], 220)}")
    lines.extend(["", "## Open Forecast Contracts"])
    if not open_forecast_contracts:
        lines.append("- None.")
    for row in _iter_section_rows(open_forecast_contracts, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(
            f"- [{row['status']}] {row['owner_role']} {row['contract_kind']} {row.get('hypothesis_key') or 'global'}"
        )
        lines.append(f"  Q: {excerpt(row['question'], 220)}")
        lines.append(f"  Prediction: {excerpt(row['prediction'], 220)}")
    lines.extend(["", "## Proposal Ledger"])
    if not recent_proposals:
        lines.append("- None.")
    for row in _iter_section_rows(recent_proposals, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(
            f"- {row['created_at_utc']} {row['action']} {row['venue']} conf={row['confidence']:.2f} outcome={row.get('latest_outcome_status') or 'recorded'} key={row['proposal_key']}"
        )
        lines.append(f"  {excerpt(row['summary'], 220)}")
    lines.extend(["", "## Proposal Scorecard"])
    if not proposal_scorecard or not proposal_scorecard.get("by_horizon"):
        lines.append("- None.")
    for row in (proposal_scorecard or {}).get("by_horizon", []):
        lines.append(
            f"- {row['horizon_hours']}h settled={row['settled_count']} hit_rate={row.get('hit_rate')} avg_signed_return_bps={row.get('avg_signed_return_bps')}"
        )
    lines.extend(["", "## Truth Scorecard"])
    if not compact_truth.get("contract_count"):
        lines.append("- None.")
    else:
        lines.append(
            f"- contracts={compact_truth.get('contract_count')} open={compact_truth.get('open_count')} resolved={compact_truth.get('resolved_count')}"
        )
        lines.append(
            f"- overall_accuracy={(compact_truth.get('overall') or {}).get('accuracy')} chief_accuracy={(compact_truth.get('chief_accuracy') or {}).get('accuracy')} abstention_precision={(compact_truth.get('abstention_precision') or {}).get('accuracy')}"
        )
        lines.append(
            f"- skeptic_rescue_rate={((compact_truth.get('skeptic_rescue') or {}).get('rescue_rate'))} drift_delta={((compact_truth.get('drift') or {}).get('accuracy_delta'))}"
        )
        for row in list(((compact_truth.get("watchlist") or {}).get("weak_regimes") or [])[:3]):
            lines.append(
                f"- weak_regime {row.get('regime_label')}: accuracy={row.get('accuracy')} scorable={row.get('scorable_count')}"
            )
        for row in list(((compact_truth.get("watchlist") or {}).get("weak_triggers") or [])[:3]):
            lines.append(
                f"- weak_trigger {row.get('trigger_classification')}: accuracy={row.get('accuracy')} scorable={row.get('scorable_count')}"
            )
    lines.extend(["", "## Audit Packs"])
    if not recent_audit_packs:
        lines.append("- None.")
    for row in _iter_section_rows(recent_audit_packs, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} {row['scope_kind']} {row['title']}")
        lines.append(f"  {excerpt(row['summary'], 220)}")
    lines.extend(["", "## Process Reports"])
    if not recent_process_reports:
        lines.append("- None.")
    for row in _iter_section_rows(recent_process_reports, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} pub={row['publication_candidates']}: {excerpt(row['summary'], 240)}")
    lines.extend(["", "## Process Publications"])
    if not recent_process_publications:
        lines.append("- None.")
    for row in _iter_section_rows(recent_process_publications, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} {row['source_role']} {row['title']}")
        lines.append(f"  {excerpt(row['summary'], 240)}")
    lines.extend(["", "## Frontier Reports"])
    if not recent_frontier_reports:
        lines.append("- None.")
    for row in _iter_section_rows(recent_frontier_reports, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} {row['frontier_run_id']} from {row['source_run_id']}")
        lines.append(f"  {excerpt(row['summary'], 240)}")
    lines.extend(["", "## Frontier Publications"])
    if not recent_frontier_publications:
        lines.append("- None.")
    for row in _iter_section_rows(recent_frontier_publications, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} {row['title']} [{row.get('publication_target', 'internal')}]")
        lines.append(f"  {excerpt(row['summary'], 240)}")
    lines.extend(["", "## Recent Case Reports"])
    if not recent_case_reports:
        lines.append("- None.")
    for row in _iter_section_rows(recent_case_reports, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} {row['case_key']} [{row['status']}] {row['title']}")
        lines.append(f"  {excerpt(row['summary'], 240)}")
    lines.extend(["", "## Indicator Requests"])
    if not indicator_requests:
        lines.append("- None.")
    for row in _iter_section_rows(indicator_requests, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- [{row['status']}] P{row['priority']} `{row['label_namespace']}` {row['title']}")
        lines.append(f"  {excerpt(row['objective'], 220)}")
    lines.extend(["", "## Recent Analysis Reports"])
    if not recent_analysis_reports:
        lines.append("- None.")
    for row in _iter_section_rows(recent_analysis_reports, head=3, tail=2):
        if "_compression_note" in row:
            lines.append(f"- [{row['_compression_note']}]")
            continue
        lines.append(f"- {row['created_at_utc']} [{row['status']}] {row['request_title']} ({row['request_key']})")
        lines.append(f"  {excerpt(row['summary'], 220)}")
    lines.append("")
    return "\n".join(lines)


def render_process_report(report: Dict[str, Any]) -> str:
    metrics = report.get("metrics", {})
    truth_scorecard = compact_truth_scorecard(report.get("truth_scorecard") or {})
    lines = [
        f"# Confinia Process Report {report['run_id']}",
        "",
        f"- Generated at: {report['generated_at_utc']}",
        f"- Cycle decision: {report['cycle_decision']}",
        f"- Summary: {report['summary']}",
        f"- Provisional truth: {report.get('provisional_truth_summary', 'None')}",
        "",
        "## Metrics",
    ]
    async_settlement = report.get("async_settlement") or {}
    truth_settlement = report.get("truth_settlement") or {}
    if async_settlement:
        lines[-1:-1] = [
            "## Async Settlement",
            f"- Summary: {async_settlement.get('summary') or 'None'}",
            f"- Counts: {async_settlement.get('counts') or {}}",
            "",
        ]
    if truth_settlement:
        lines[-1:-1] = [
            "## Truth Settlement",
            f"- Summary: {(truth_settlement.get('settlement_summary') or {}).get('settled_count', 0)} settled from {(truth_settlement.get('settlement_summary') or {}).get('open_count', 0)} open contracts.",
            f"- Expired: {(truth_settlement.get('settlement_summary') or {}).get('expired_count', 0)} | Incorrect: {(truth_settlement.get('settlement_summary') or {}).get('incorrect_count', 0)}",
            "",
        ]
    if truth_scorecard.get("contract_count"):
        lines[-1:-1] = [
            "## Truth Scorecard",
            (
                f"- Contracts: {truth_scorecard.get('contract_count')} total | open {truth_scorecard.get('open_count')} | "
                f"resolved {truth_scorecard.get('resolved_count')}"
            ),
            (
                f"- Overall accuracy: {(truth_scorecard.get('overall') or {}).get('accuracy')} | "
                f"chief accuracy: {(truth_scorecard.get('chief_accuracy') or {}).get('accuracy')} | "
                f"abstention precision: {(truth_scorecard.get('abstention_precision') or {}).get('accuracy')}"
            ),
            (
                f"- Skeptic rescue rate: {((truth_scorecard.get('skeptic_rescue') or {}).get('rescue_rate'))} | "
                f"drift delta: {((truth_scorecard.get('drift') or {}).get('accuracy_delta'))}"
            ),
            "",
        ]
    for key, value in metrics.items():
        lines.append(f"- {key}: {value}")
    lines.extend(["", "## Adjudications"])
    if not report.get("adjudications"):
        lines.append("- None.")
    for item in report.get("adjudications", []):
        lines.append(f"- `{item['hypothesis_key']}` {item['disposition']}: {item['provisional_truth']}")
        lines.append(f"  Dissent: {item['strongest_dissent']}")
    lines.extend(["", "## Flaw Assessments"])
    if not report.get("flaw_assessments"):
        lines.append("- None.")
    for item in report.get("flaw_assessments", []):
        lines.append(
            f"- {item['flaw_class']} sev={item['severity']:.2f} block={item['should_block']}: {item['title']}"
        )
        lines.append(f"  {excerpt(item['body_markdown'], 240)}")
    lines.extend(["", "## Role Assessments"])
    if not report.get("role_assessments"):
        lines.append("- None.")
    for item in report.get("role_assessments", []):
        lines.append(
            f"- {item['subject_role']} {item['contribution_class']} credit={item['provisional_credit']:.2f}: {item['rationale']}"
        )
    lines.extend(["", "## Process Findings"])
    if not report.get("process_findings"):
        lines.append("- None.")
    for item in report.get("process_findings", []):
        source_role = item.get("source_role") or "unknown"
        lines.append(f"- {source_role} | {item['title']}: {item['finding']}")
        for evidence in item.get("evidence", []):
            lines.append(f"  Evidence: {evidence}")
        lines.append(
            f"  Action: {item['recommended_action']} | publication candidate: {item['publication_candidate']}"
        )
    lines.extend(["", "## Open Forecast Contracts"])
    if not report.get("forecast_contracts"):
        lines.append("- None.")
    for item in report.get("forecast_contracts", []):
        lines.append(f"- {item['owner_role']} {item['contract_kind']}: {item['question']}")
        lines.append(f"  Prediction: {item['prediction']}")
        lines.append(f"  Deadline: {item.get('settlement_deadline_utc') or 'unbounded'}")
    lines.extend(["", "## Analysis Reports"])
    if not report.get("analysis_reports"):
        lines.append("- None.")
    for item in report.get("analysis_reports", []):
        lines.append(f"- [{item['status']}] {item['request_title']} ({item['request_key']}): {item['summary']}")
        for finding in item.get("key_findings", [])[:3]:
            lines.append(f"  Finding: {finding}")
    if async_settlement:
        lines.extend(["", "## Async Research Jobs"])
        jobs = list(async_settlement.get("completed_jobs") or [])
        if not jobs:
            lines.append("- None.")
        for item in jobs:
            lines.append(f"- [{item.get('job_kind')}] {item.get('title')}: {item.get('summary') or 'None'}")
        lines.extend(["", "## Async Research Failures"])
        failures = list(async_settlement.get("failed_jobs") or [])
        if not failures:
            lines.append("- None.")
        for item in failures:
            lines.append(f"- [{item.get('job_kind')}] {item.get('title')}: {item.get('error_text') or item.get('summary') or 'None'}")
    lines.append("")
    return "\n".join(lines)


def _series_bounds(values: List[float]) -> tuple[float, float]:
    low = min(values)
    high = max(values)
    if math.isclose(low, high):
        pad = low * 0.01 if low else 1.0
        return low - pad, high + pad
    pad = (high - low) * 0.08
    return low - pad, high + pad


def _polyline(points: List[tuple[float, float]], width: int, height: int, padding: int) -> str:
    if not points:
        return ""
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = _series_bounds(ys)
    coords = []
    usable_w = width - 2 * padding
    usable_h = height - 2 * padding
    for x, y in points:
        x_pos = padding if math.isclose(min_x, max_x) else padding + ((x - min_x) / (max_x - min_x)) * usable_w
        y_pos = padding + usable_h - ((y - min_y) / (max_y - min_y)) * usable_h
        coords.append(f"{x_pos:.1f},{y_pos:.1f}")
    return " ".join(coords)


def render_line_chart_svg(title: str, points: List[tuple[float, float]], overlays: Iterable[Dict[str, Any]] | None = None) -> str:
    width, height, padding = 920, 320, 48
    values = [point[1] for point in points] or [0.0]
    min_y, max_y = _series_bounds(values)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#0b1220" rx="18"/>',
        f'<text x="{padding}" y="32" fill="#f8fafc" font-family="Menlo, monospace" font-size="18">{title}</text>',
        f'<text x="{padding}" y="{height - 16}" fill="#93c5fd" font-family="Menlo, monospace" font-size="12">min {min_y:.2f}</text>',
        f'<text x="{width - 180}" y="{height - 16}" fill="#93c5fd" font-family="Menlo, monospace" font-size="12">max {max_y:.2f}</text>',
        f'<polyline fill="none" stroke="#38bdf8" stroke-width="2.5" points="{_polyline(points, width, height, padding)}"/>',
    ]
    for overlay in overlays or []:
        if overlay.get("value") is None:
            continue
        y_value = float(overlay["value"])
        usable_h = height - 2 * padding
        y_pos = padding + usable_h - ((y_value - min_y) / (max_y - min_y)) * usable_h if not math.isclose(min_y, max_y) else height / 2
        lines.append(f'<line x1="{padding}" y1="{y_pos:.1f}" x2="{width - padding}" y2="{y_pos:.1f}" stroke="#f59e0b" stroke-dasharray="6 6" opacity="0.75"/>')
        label = overlay.get("label", "level")
        lines.append(f'<text x="{width - padding - 180}" y="{max(20, y_pos - 6):.1f}" fill="#fbbf24" font-family="Menlo, monospace" font-size="12">{label}: {y_value:.2f}</text>')
    lines.append("</svg>")
    return "\n".join(lines)


def render_volume_chart_svg(title: str, buckets: List[Dict[str, Any]]) -> str:
    width, height, padding = 920, 260, 48
    values = [float(item.get("total_qty") or 0.0) for item in buckets] or [0.0]
    max_value = max(values) if values else 1.0
    usable_w = width - 2 * padding
    usable_h = height - 2 * padding
    bar_width = usable_w / max(1, len(values))
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#111827" rx="18"/>',
        f'<text x="{padding}" y="32" fill="#f8fafc" font-family="Menlo, monospace" font-size="18">{title}</text>',
    ]
    for idx, value in enumerate(values):
        x = padding + idx * bar_width + 1
        bar_h = 0 if max_value == 0 else (value / max_value) * usable_h
        y = height - padding - bar_h
        lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(1.0, bar_width - 2):.1f}" height="{bar_h:.1f}" fill="#34d399" opacity="0.85"/>')
    lines.append("</svg>")
    return "\n".join(lines)


def render_dashboard_html(
    *,
    title: str,
    executive_summary: str,
    chart_files: List[Path],
    proposals: List[Dict[str, Any]],
    packet_overview: Dict[str, Any],
    provisional_truth_summary: str | None = None,
    process_findings: List[Dict[str, Any]] | None = None,
) -> str:
    cards = []
    for proposal in proposals:
        cards.append(
            "".join(
                [
                    '<section class="proposal-card">',
                    f"<h3>{proposal['action']} | {proposal['venue']} | {proposal['expression']}</h3>",
                    f"<p><strong>Hypothesis</strong> {proposal['hypothesis_key']}</p>",
                    f"<p>{proposal['thesis']}</p>",
                    f"<p><strong>Trigger</strong> {proposal['trigger']}</p>",
                    f"<p><strong>Invalidation</strong> {proposal['invalidation']}</p>",
                    f"<p><strong>Confidence</strong> {proposal['confidence']:.2f} | <strong>Novelty</strong> {proposal['novelty_score']:.2f}</p>",
                    "</section>",
                ]
            )
        )
    findings_cards = []
    for finding in process_findings or []:
        findings_cards.append(
            f"<div class='proposal-card'><h3>{finding['title']}</h3><p>{finding['finding']}</p><p><small>{finding['recommended_action']} | publication {finding['publication_candidate']}</small></p></div>"
        )
    charts_html = "\n".join(path.read_text(encoding="utf-8") for path in chart_files)
    overview_rows = "".join(
        f"<tr><th>{key}</th><td>{value}</td></tr>" for key, value in packet_overview.items()
    )
    truth_block = (
        f"<section><h2>Provisional Desk Truth</h2><p>{provisional_truth_summary}</p></section>"
        if provisional_truth_summary
        else ""
    )
    process_block = (
        f"<section><h2>Process Findings</h2><div class='proposals'>{''.join(findings_cards)}</div></section>"
        if findings_cards
        else ""
    )
    return f"""
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
:root {{ color-scheme: dark; --bg:#07111f; --panel:#0f172a; --panel2:#111827; --fg:#e2e8f0; --muted:#94a3b8; --accent:#38bdf8; --gold:#f59e0b; }}
body {{ margin:0; font-family: Menlo, Monaco, monospace; background: radial-gradient(circle at top, #10223c, var(--bg) 60%); color:var(--fg); }}
main {{ max-width: 1200px; margin: 0 auto; padding: 32px 24px 80px; }}
header, section {{ background: rgba(15,23,42,0.84); border: 1px solid rgba(148,163,184,0.16); border-radius: 24px; padding: 24px; margin-bottom: 24px; box-shadow: 0 18px 50px rgba(2,6,23,0.38); }}
h1,h2,h3 {{ margin-top:0; }}
p, li, td, th {{ line-height:1.5; }}
table {{ width:100%; border-collapse: collapse; }}
th, td {{ border-bottom: 1px solid rgba(148,163,184,0.16); text-align:left; padding:10px 8px; vertical-align: top; }}
.charts svg {{ width:100%; height:auto; display:block; margin-bottom:18px; }}
.proposals {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 18px; }}
.proposal-card {{ background: rgba(17,24,39,0.85); border-radius: 18px; padding: 18px; border: 1px solid rgba(148,163,184,0.12); }}
.muted {{ color: var(--muted); }}
</style>
</head>
<body>
<main>
<header>
  <p class="muted">Confinia Research Desk</p>
  <h1>{title}</h1>
  <p>{executive_summary}</p>
</header>
{truth_block}
<section>
  <h2>Packet Overview</h2>
  <table>{overview_rows}</table>
</section>
<section class="charts">
  <h2>Charts</h2>
  {charts_html}
</section>
<section>
  <h2>Escalated Proposals</h2>
  <div class="proposals">
    {''.join(cards)}
  </div>
</section>
{process_block}
</main>
</body>
</html>
"""


def render_notebook(packet_path: Path, proposal: Dict[str, Any], dashboard_data_path: Path) -> Dict[str, Any]:
    markdown = f"""# Confinia Proposal Notebook\n\nHypothesis: `{proposal['hypothesis_key']}`\n\n## Thesis\n{proposal['thesis']}\n\n## Trigger\n{proposal['trigger']}\n\n## Invalidation\n{proposal['invalidation']}\n\n## Position Interaction\n{proposal['position_interaction']}\n"""
    code = f"""import json\nfrom pathlib import Path\n\npacket = json.loads(Path(r'{packet_path}').read_text())\ndashboard = json.loads(Path(r'{dashboard_data_path}').read_text())\npacket.keys(), dashboard.keys()\n"""
    return {
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": markdown.splitlines(True)},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": code.splitlines(True)},
        ],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def render_proposal_dossier(proposal: Dict[str, Any], chart_paths: List[Path], chief_output: Dict[str, Any] | None = None) -> str:
    adjudication = None
    contracts: List[Dict[str, Any]] = []
    if chief_output is not None:
        for item in chief_output.get("adjudications", []):
            if item.get("hypothesis_key") == proposal["hypothesis_key"]:
                adjudication = item
                break
        contracts = [
            item
            for item in chief_output.get("forecast_contracts", [])
            if item.get("hypothesis_key") in (proposal["hypothesis_key"], None)
        ]

    lines = [
        f"# Proposal Dossier {proposal['hypothesis_key']}",
        "",
        f"- Venue: {proposal['venue']}",
        f"- Expression: {proposal['expression']}",
        f"- Action: {proposal['action']}",
        f"- Confidence: {proposal['confidence']:.2f}",
        f"- Novelty: {proposal['novelty_score']:.2f}",
        "",
        "## Thesis",
        proposal["thesis"],
        "",
        "## Why Now",
        proposal["why_now"],
        "",
        "## Trigger",
        proposal["trigger"],
        "",
        "## Invalidation",
        proposal["invalidation"],
        "",
        "## Position Interaction",
        proposal["position_interaction"],
        "",
        "## Missing Context Warnings",
    ]
    warnings = proposal.get("missing_context_warnings") or ["None."]
    for warning in warnings:
        lines.append(f"- {warning}")
    lines.extend(["", "## Adjudication"])
    if adjudication is None:
        lines.append("- No adjudication recorded for this proposal.")
    else:
        lines.extend(
            [
                f"- Disposition: {adjudication['disposition']}",
                f"- Provisional truth: {adjudication['provisional_truth']}",
                f"- Strongest dissent: {adjudication['strongest_dissent']}",
                f"- Confidence: {adjudication['adjudication_confidence']:.2f}",
                f"- Settlement horizon: {adjudication['settlement_horizon']}",
                f"- Settlement deadline: {adjudication.get('settlement_deadline_utc') or 'unbounded'}",
                f"- Abstention rationale: {adjudication['abstention_rationale']}",
            ]
        )
        for criterion in adjudication.get("settlement_criteria", []):
            lines.append(f"- Settlement criterion: {criterion}")
    lines.extend(["", "## Forecast Contracts"])
    if not contracts:
        lines.append("- No forecast contracts linked to this proposal.")
    for item in contracts:
        lines.append(f"- {item['owner_role']} | {item['contract_kind']}: {item['question']}")
        lines.append(f"  Prediction: {item['prediction']}")
        lines.append(f"  Confidence: {item['confidence']:.2f}")
    lines.extend(["", "## Charts"])
    for chart in chart_paths:
        lines.append(f"- {chart.name}")
    lines.append("")
    return "\n".join(lines)
