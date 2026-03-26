from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict

from .control_plane import build_control_payload, publish_control_plane
from .domain_profile import program_domain_pack, replace_domain_text
from .render import render_forum_snapshot
from .truth_intelligence import compact_truth_scorecard
from .util import ensure_dir, hash_file, load_json, write_json, write_text
from .website_export import export_publications_to_website


def _load_toml(path: Path) -> Dict[str, Any]:
    try:
        import tomllib  # type: ignore[attr-defined]
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _html_shell(title: str, body: str) -> str:
    return f"""
<!doctype html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\" />
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
<title>{title}</title>
<style>
:root {{ color-scheme: dark; --bg:#07111f; --panel:#0f172a; --fg:#e2e8f0; --muted:#94a3b8; --line:rgba(148,163,184,0.16); --accent:#38bdf8; --warm:#f59e0b; }}
body {{ margin:0; font-family: Menlo, Monaco, monospace; background: radial-gradient(circle at top, #10223c, var(--bg) 60%); color:var(--fg); }}
main {{ max-width: 1280px; margin:0 auto; padding: 28px 20px 64px; }}
header, section {{ background: rgba(15,23,42,0.86); border:1px solid var(--line); border-radius: 22px; padding: 22px; margin-bottom: 20px; box-shadow: 0 18px 40px rgba(2,6,23,0.35); }}
a {{ color: var(--accent); }}
code {{ color:#fcd34d; }}
table {{ width:100%; border-collapse:collapse; }}
th, td {{ border-bottom: 1px solid var(--line); text-align:left; padding: 10px 8px; vertical-align:top; }}
small, .muted {{ color:var(--muted); }}
.grid {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }}
.card {{ background: rgba(17,24,39,0.82); border:1px solid rgba(148,163,184,0.12); border-radius: 16px; padding:16px; }}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; background: rgba(2,6,23,0.55); padding: 12px; border-radius: 14px; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def _stage_file(site_root: Path, source_path: str | Path | None, target_rel: str) -> str | None:
    if not source_path:
        return None
    source = Path(source_path)
    if not source.exists() or not source.is_file():
        return None
    destination = site_root / target_rel
    ensure_dir(destination.parent)
    shutil.copy2(source, destination)
    return destination.relative_to(site_root).as_posix()


def _stage_directory_index(site_root: Path, source_dir: str | Path | None, target_rel_dir: str) -> str | None:
    if not source_dir:
        return None
    source = Path(source_dir)
    if not source.exists() or not source.is_dir():
        return None
    destination = site_root / target_rel_dir
    if destination.exists():
        shutil.rmtree(destination)
    ensure_dir(destination.parent)
    shutil.copytree(source, destination)
    index_path = destination / "index.html"
    if not index_path.exists():
        return None
    return index_path.relative_to(site_root).as_posix()


def _decorate_report_links(site_root: Path, rows: list[Dict[str, Any]], publication_kind: str) -> list[Dict[str, Any]]:
    decorated: list[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        run_id = item.get("run_id") or "global"
        report_stem = Path(item.get("report_json_path") or item.get("report_md_path") or f"{publication_kind}.json").stem
        link_stem = item.get("publication_key") or report_stem
        base_rel = f"publications/{publication_kind}/{run_id}/{link_stem}"
        item["public_report_json_href"] = _stage_file(site_root, item.get("report_json_path"), f"{base_rel}.json")
        item["public_report_md_href"] = _stage_file(site_root, item.get("report_md_path"), f"{base_rel}.md")
        decorated.append(item)
    return decorated


def _decorate_audit_links(site_root: Path, rows: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    decorated: list[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        run_id = item.get("run_id") or "global"
        scope_kind = item.get("scope_kind") or "audit"
        stem = item.get("proposal_key") or item.get("audit_key") or "audit_pack"
        base_rel = f"publications/audit/{run_id}/{scope_kind}/{stem}"
        item["public_report_json_href"] = _stage_file(site_root, item.get("report_json_path"), f"{base_rel}.json")
        item["public_report_md_href"] = _stage_file(site_root, item.get("report_md_path"), f"{base_rel}.md")
        item["public_report_html_href"] = _stage_file(site_root, item.get("report_html_path"), f"{base_rel}.html")
        decorated.append(item)
    return decorated


def _latest_run_context(storage, artifact_root: Path, site_root: Path) -> Dict[str, Any]:
    latest = storage.load_latest_run()
    if latest is None:
        return {"run": None}
    run_dir = Path(latest["run_dir"])
    chief = load_json(run_dir / "chief_strategist.json") if (run_dir / "chief_strategist.json").exists() else None
    packet = load_json(run_dir / "research_packet.json") if (run_dir / "research_packet.json").exists() else None
    manifest = load_json(run_dir / "run_manifest.json") if (run_dir / "run_manifest.json").exists() else None
    process_report = load_json(run_dir / "process_report.json") if (run_dir / "process_report.json").exists() else None
    dashboard_rel = _stage_directory_index(
        site_root,
        run_dir / "dashboard",
        f"runs/{latest['run_id']}/dashboard",
    )
    chief_rel = _stage_file(site_root, run_dir / "chief_strategist.json", f"runs/{latest['run_id']}/chief_strategist.json")
    packet_rel = _stage_file(site_root, run_dir / "research_packet.json", f"runs/{latest['run_id']}/research_packet.json")
    manifest_rel = _stage_file(site_root, run_dir / "run_manifest.json", f"runs/{latest['run_id']}/run_manifest.json")
    process_report_rel = _stage_file(site_root, run_dir / "process_report.json", f"runs/{latest['run_id']}/process_report.json")
    dashboard_path = run_dir / "dashboard" / "index.html"
    return {
        "run": latest,
        "run_dir": run_dir,
        "chief": chief,
        "packet": packet,
        "manifest": manifest,
        "process_report": process_report,
        "dashboard_path": str(dashboard_path) if dashboard_path.exists() else None,
        "dashboard_rel": dashboard_rel,
        "chief_rel": chief_rel,
        "packet_rel": packet_rel,
        "manifest_rel": manifest_rel,
        "process_report_rel": process_report_rel,
    }


def publish_site(
    *,
    storage,
    artifact_root: Path,
    publishing_cfg: Dict[str, Any],
    current_run_id: str | None = None,
    website_export_cfg: Dict[str, Any] | None = None,
    program=None,
    runtime_program_path: Path | None = None,
) -> Dict[str, Any]:
    domain_pack = program_domain_pack(program) if program is not None else {}
    site_root = ensure_dir(artifact_root / publishing_cfg.get("site_dir", "site"))
    ensure_dir(site_root / "publications")
    ensure_dir(site_root / "runs")
    recent_runs = storage.load_recent_runs(limit=int(publishing_cfg.get("max_runs", 20)))
    snapshot = storage.load_memory_snapshot(
        max_hypotheses=int(publishing_cfg.get("max_hypotheses", 24)),
        max_posts=int(publishing_cfg.get("max_posts", 48)),
        max_notes=int(publishing_cfg.get("max_notes", 24)),
        max_docket=int(publishing_cfg.get("max_docket", 24)),
        max_events=int(publishing_cfg.get("max_events", 32)),
        max_indicator_requests=int(publishing_cfg.get("max_indicator_requests", 24)),
        max_process_reports=int(publishing_cfg.get("max_process_reports", 12)),
        max_process_publications=int(
            publishing_cfg.get("max_process_publications", publishing_cfg.get("max_process_reports", 12))
        ),
        max_frontier_reports=int(publishing_cfg.get("max_frontier_reports", 12)),
        max_frontier_publications=int(
            publishing_cfg.get("max_frontier_publications", publishing_cfg.get("max_frontier_reports", 12))
        ),
        max_forecast_contracts=int(publishing_cfg.get("max_forecast_contracts", 24)),
        max_proposals=int(publishing_cfg.get("max_proposals", 24)),
        max_audit_packs=int(publishing_cfg.get("max_audit_packs", 12)),
        max_analysis_reports=int(publishing_cfg.get("max_analysis_reports", 12)),
    )
    truth_scorecard_pack = compact_truth_scorecard(snapshot.truth_scorecard)
    case_reports = _decorate_report_links(site_root, snapshot.recent_case_reports, "cases")
    process_reports = _decorate_report_links(site_root, snapshot.recent_process_reports, "process")
    process_publications = _decorate_report_links(site_root, snapshot.recent_process_publications, "process_publications")
    for row in process_publications:
        row["source_report_json_href"] = row.get("public_report_json_href")
        row["source_report_md_href"] = row.get("public_report_md_href")
    frontier_reports = _decorate_report_links(site_root, snapshot.recent_frontier_reports, "frontier")
    frontier_publications = _decorate_report_links(site_root, snapshot.recent_frontier_publications, "frontier_publications")
    for row in frontier_publications:
        row["source_report_json_href"] = row.get("public_report_json_href")
        row["source_report_md_href"] = row.get("public_report_md_href")
    analysis_reports = _decorate_report_links(site_root, snapshot.recent_analysis_reports, "analysis")
    audit_packs = _decorate_audit_links(site_root, snapshot.recent_audit_packs)
    research_jobs = storage.load_recent_research_jobs(limit=int(publishing_cfg.get("max_research_jobs", 24)))
    latest = _latest_run_context(storage, artifact_root, site_root)

    latest_section = "<section><h2>No completed runs yet</h2></section>"
    if latest["run"] is not None:
        chief = latest.get("chief") or {}
        packet = latest.get("packet") or {}
        process_report = latest.get("process_report") or {}
        aggregate = (packet.get("position_awareness_pack") or {}).get("aggregate") or {}
        alpha_lab_pack = (packet.get("alpha_lab_pack") or {}) if isinstance(packet, dict) else {}
        deployment_preview = (packet.get("deployment_preview_pack") or {}) if isinstance(packet, dict) else {}
        proposals = chief.get("ranked_proposals") or []
        proposal_cards = []
        for proposal in proposals[:5]:
            proposal_cards.append(
                f"<div class='card'><h3>{proposal['action']} | {proposal['venue']}</h3><p><strong>{proposal['expression']}</strong></p><p>{proposal['thesis']}</p><p><small>Confidence {proposal['confidence']:.2f} | Novelty {proposal['novelty_score']:.2f}</small></p></div>"
            )
        latest_section = f"""
<section>
  <p class=\"muted\">Latest completed run</p>
  <h1>{latest['run']['run_id']}</h1>
  <p>{chief.get('executive_summary', latest['run'].get('summary', ''))}</p>
  <p><strong>Provisional truth:</strong> {chief.get('provisional_truth_summary', 'None')}</p>
  <table>
    <tr><th>Decision</th><td>{latest['run'].get('chief_decision')}</td></tr>
    <tr><th>Recommended sleep</th><td>{latest['run'].get('recommended_sleep_seconds')}</td></tr>
    <tr><th>Position observation ready</th><td>{aggregate.get('observation_ready')}</td></tr>
    <tr><th>Position execution ready</th><td>{aggregate.get('execution_ready')}</td></tr>
    <tr><th>Decision safe</th><td>{aggregate.get('decision_safe')}</td></tr>
    <tr><th>Completeness state</th><td>{aggregate.get('completeness_state')}</td></tr>
    <tr><th>Unlock state</th><td>{aggregate.get('unlock_state')}</td></tr>
    <tr><th>Issues</th><td>{', '.join(aggregate.get('issues', [])) or 'None'}</td></tr>
    <tr><th>Process summary</th><td>{process_report.get('summary', 'None')}</td></tr>
  </table>
</section>
<section>
  <h2>Current proposals</h2>
  <div class=\"grid\">{''.join(proposal_cards) or '<div class="card"><p>No escalated proposals.</p></div>'}</div>
</section>
"""
        alpha_focus_rows = []
        for row in list(alpha_lab_pack.get("focus", []) or [])[:5]:
            alpha_focus_rows.append(
                f"<tr><td>{row.get('indicator_type')}</td><td>{row.get('timeframe')}</td><td>{row.get('trigger_state')}</td><td>{row.get('proximity_bps')}</td><td>{row.get('promotion_state')}</td><td>{row.get('predicate_summary') or row.get('operative_label') or ''}</td></tr>"
            )
        sleeve_rows = []
        for row in list(alpha_lab_pack.get("sleeves", []) or [])[:5]:
            expr = row.get("active_expression") or {}
            risk = row.get("risk_envelope") or {}
            sleeve_rows.append(
                f"<tr><td>{row.get('promotion_state')}</td><td>{expr.get('indicator_type')}</td><td>{expr.get('timeframe')}</td><td>{expr.get('approach_side')}</td><td>{risk.get('stop_distance_pct')}</td><td>{risk.get('holding_hours')}</td><td>{risk.get('tail_10_bps')}</td><td>{(row.get('monitoring_contract') or {}).get('predicate_summary') or ''}</td></tr>"
            )
        if alpha_lab_pack:
            latest_research = alpha_lab_pack.get("latest_research") or {}
            discovery = ((alpha_lab_pack.get("summary") or {}).get("discovery") or {}) if isinstance(alpha_lab_pack, dict) else {}
            latest_section += f"""
<section>
  <h2>Alpha Lab</h2>
  <table>
    <tr><th>Status</th><td>{alpha_lab_pack.get('status')}</td></tr>
    <tr><th>Evidence mode</th><td>{alpha_lab_pack.get('evidence_mode')}</td></tr>
    <tr><th>Actionability</th><td>{alpha_lab_pack.get('actionability')}</td></tr>
    <tr><th>Validation state</th><td>{alpha_lab_pack.get('validation_state')}</td></tr>
    <tr><th>As of</th><td>{alpha_lab_pack.get('as_of_utc')}</td></tr>
    <tr><th>Mechanism</th><td>{((alpha_lab_pack.get('evaluation_contract') or {}).get('mechanism'))}</td></tr>
    <tr><th>Issues</th><td>{', '.join(alpha_lab_pack.get('issues', [])) or 'None'}</td></tr>
  </table>
  <table>
    <tr><th>Discovery families</th><td>{discovery.get('family_count')}</td></tr>
    <tr><th>Discovery trials</th><td>{discovery.get('trial_count')}</td></tr>
    <tr><th>Promotions</th><td>{discovery.get('promotion_count')}</td></tr>
    <tr><th>Demotions</th><td>{discovery.get('demotion_count')}</td></tr>
    <tr><th>Crowded families</th><td>{discovery.get('crowded_family_count')}</td></tr>
  </table>
  <table>
    <tr><th>Type</th><th>Timeframe</th><th>Trigger</th><th>Proximity (bps)</th><th>Promotion</th><th>Predicate</th></tr>
    {''.join(alpha_focus_rows) or '<tr><td colspan="6">No live alpha-lab focus rows.</td></tr>'}
  </table>
  <table>
    <tr><th>Promotion</th><th>Type</th><th>Timeframe</th><th>Approach</th><th>Stop %</th><th>Hold h</th><th>Tail 10 (bps)</th><th>Predicate</th></tr>
    {''.join(sleeve_rows) or '<tr><td colspan="8">No sleeves.</td></tr>'}
  </table>
  <table>
    <tr><th>Deployment mode</th><td>{deployment_preview.get('deployment_mode')}</td></tr>
    <tr><th>Lab run</th><td>{deployment_preview.get('lab_run_key')}</td></tr>
    <tr><th>Fresh add allowed</th><td>{((deployment_preview.get('inventory_targets') or {}).get('fresh_add_allowed'))}</td></tr>
    <tr><th>Directional bias score</th><td>{((deployment_preview.get('inventory_targets') or {}).get('directional_bias_score'))}</td></tr>
    <tr><th>Existing net delta</th><td>{((deployment_preview.get('inventory_targets') or {}).get('existing_net_delta'))}</td></tr>
    <tr><th>Context flags</th><td>{', '.join((deployment_preview.get('review_triggers') or {}).get('context_flags', [])) or 'None'}</td></tr>
    <tr><th>Latest research</th><td>{latest_research.get('summary') or 'None'}</td></tr>
  </table>
</section>
"""

    dashboard_link = latest.get("dashboard_rel")
    if dashboard_link:
        latest_section += f"<section><h2>Latest dashboard</h2><p><a href=\"{dashboard_link}\">Open run dashboard</a></p></section>"
    run_artifact_links = []
    for label, href in (
        ("Chief strategist output", latest.get("chief_rel")),
        ("Research packet", latest.get("packet_rel")),
        ("Run manifest", latest.get("manifest_rel")),
        ("Process report", latest.get("process_report_rel")),
    ):
        if href:
            run_artifact_links.append(f"<a href=\"{href}\">{label}</a>")
    if run_artifact_links:
        latest_section += f"<section><h2>Latest run artifacts</h2><p>{' | '.join(run_artifact_links)}</p></section>"

    run_rows = []
    for row in recent_runs:
        run_rows.append(
            f"<tr><td><code>{row['run_id']}</code></td><td>{row['started_at_utc']}</td><td>{row.get('chief_decision') or row.get('status')}</td><td>{row.get('recommended_sleep_seconds')}</td><td>{row.get('summary') or ''}</td></tr>"
        )
    open_request_cards = []
    for request in snapshot.indicator_requests:
        open_request_cards.append(
            f"<div class='card'><h3>[{request['status']}] {request['title']}</h3><p><strong>{request['label_namespace']}</strong> via {request['requester_role']}</p><p>{request['objective']}</p><p><small>priority {request['priority']} | owner {request.get('owner_role') or '-'} | target {request['target_repo']}</small></p></div>"
        )
    active_case_cards = []
    for case in snapshot.active_cases:
        active_case_cards.append(
            f"<div class='card'><h3>{case['title']}</h3><p><strong>{case['case_key']}</strong></p><p>{case['summary']}</p><p><small>{case['case_kind']} | {case['status']} | priority {case['priority']}</small></p></div>"
        )
    case_report_cards = []
    for report in case_reports:
        case_report_cards.append(
            f"<div class='card'><h3>{report['title']}</h3><p><strong>{report['case_key']}</strong> [{report['status']}]</p><p>{report['summary']}</p><p><small>{report['case_kind']}</small></p><p><a href='{report.get('public_report_md_href') or '#'}'>markdown</a> | <a href='{report.get('public_report_json_href') or '#'}'>json</a></p></div>"
        )
    process_cards = []
    for report in process_reports:
        process_cards.append(
            f"<div class='card'><h3>{report['run_id']}</h3><p>{report['summary']}</p><p><small>publication candidates {report['publication_candidates']}</small></p><p><a href='{report.get('public_report_md_href') or '#'}'>markdown</a> | <a href='{report.get('public_report_json_href') or '#'}'>json</a></p></div>"
        )
    process_publication_cards = []
    for report in process_publications:
        process_publication_cards.append(
            f"<div class='card'><h3>{report['title']}</h3><p><strong>{report['source_role']}</strong> | {report.get('publication_target', 'internal')}</p><p>{report['summary']}</p><p><small>{report.get('recommended_action') or 'candidate'} | run {report['run_id']}</small></p><p><a href='{report.get('source_report_md_href') or '#'}'>source markdown</a> | <a href='{report.get('source_report_json_href') or '#'}'>source json</a></p></div>"
        )
    frontier_cards = []
    for report in frontier_reports:
        frontier_cards.append(
            f"<div class='card'><h3>{report['frontier_run_id']}</h3><p><strong>source {report['source_run_id']}</strong> | {report['status']}</p><p>{report['summary']}</p><p><small>publications {len(report.get('publication_candidates', []))} | proposals {len(report.get('proposal_candidates', []))}</small></p><p><a href='{report.get('public_report_md_href') or '#'}'>markdown</a> | <a href='{report.get('public_report_json_href') or '#'}'>json</a></p></div>"
        )
    frontier_publication_cards = []
    for report in frontier_publications:
        frontier_publication_cards.append(
            f"<div class='card'><h3>{report['title']}</h3><p><strong>{report['source_role']}</strong> | {report.get('publication_target', 'internal')}</p><p>{report['summary']}</p><p><small>source run {report.get('source_run_id') or report['run_id']}</small></p><p><a href='{report.get('source_report_md_href') or '#'}'>source markdown</a> | <a href='{report.get('source_report_json_href') or '#'}'>source json</a></p></div>"
        )
    analysis_cards = []
    for report in analysis_reports:
        analysis_cards.append(
            f"<div class='card'><h3>[{report['status']}] {report['request_title']}</h3><p>{report['summary']}</p><p><small>{report['request_key']} | workspace {report['workspace_dir']}</small></p><p><a href='{report.get('public_report_md_href') or '#'}'>markdown</a> | <a href='{report.get('public_report_json_href') or '#'}'>json</a></p></div>"
        )
    research_job_cards = []
    for job in research_jobs:
        research_job_cards.append(
            f"<div class='card'><h3>[{job['status']}] {job['title']}</h3><p><strong>{job['job_kind']}</strong> via {job['role_name']}</p><p>{job.get('summary') or job['objective']}</p><p><small>{job['job_key']} | requested by {', '.join(job.get('requested_by_roles', [])) or '-'}</small></p></div>"
        )
    contract_rows = []
    for row in snapshot.open_forecast_contracts:
        contract_rows.append(
            f"<tr><td><code>{row['contract_key']}</code></td><td>{row['owner_role']}</td><td>{row['contract_kind']}</td><td>{row.get('hypothesis_key') or 'global'}</td><td>{row['question']}</td><td>{row.get('settlement_deadline_utc') or 'unbounded'}</td><td>{row['confidence']}</td></tr>"
        )
    proposal_rows = []
    for row in snapshot.recent_proposals:
        proposal_rows.append(
            f"<tr><td><code>{row['proposal_key']}</code></td><td>{row['action']}</td><td>{row['venue']}</td><td>{row['confidence']:.2f}</td><td>{row.get('latest_outcome_status') or 'recorded'}</td><td>{row.get('latest_signed_return_bps')}</td><td>{row['summary']}</td></tr>"
        )
    scorecard_rows = []
    for row in snapshot.proposal_scorecard.get("by_horizon", []):
        scorecard_rows.append(
            f"<tr><td>{row['horizon_hours']}</td><td>{row['settled_count']}</td><td>{row.get('hit_rate')}</td><td>{row.get('avg_signed_return_bps')}</td></tr>"
        )
    truth_watchlist = truth_scorecard_pack.get("watchlist") or {}
    truth_regime_rows = []
    for row in list(truth_watchlist.get("weak_regimes") or [])[:4]:
        truth_regime_rows.append(
            f"<tr><td>{row.get('regime_label') or 'unknown'}</td><td>{row.get('accuracy')}</td><td>{row.get('scorable_count')}</td></tr>"
        )
    truth_trigger_rows = []
    for row in list(truth_watchlist.get("weak_triggers") or [])[:4]:
        truth_trigger_rows.append(
            f"<tr><td>{row.get('trigger_classification') or 'unknown'}</td><td>{row.get('accuracy')}</td><td>{row.get('scorable_count')}</td></tr>"
        )
    audit_cards = []
    for row in audit_packs:
        audit_cards.append(
            f"<div class='card'><h3>{row['title']}</h3><p><strong>{row['scope_kind']}</strong> | run {row['run_id']}</p><p>{row['summary']}</p><p><a href='{row.get('public_report_html_href') or '#'}'>html</a> | <a href='{row.get('public_report_md_href') or '#'}'>markdown</a> | <a href='{row.get('public_report_json_href') or '#'}'>json</a></p></div>"
        )

    forum_markdown = render_forum_snapshot(
        snapshot.recent_posts,
        snapshot.active_hypotheses,
        recent_events=snapshot.recent_events,
        active_cases=snapshot.active_cases,
        recent_case_reports=snapshot.recent_case_reports,
        indicator_requests=snapshot.indicator_requests,
        recent_process_reports=snapshot.recent_process_reports,
        recent_process_publications=process_publications,
        recent_frontier_reports=frontier_reports,
        recent_frontier_publications=frontier_publications,
        open_forecast_contracts=snapshot.open_forecast_contracts,
        recent_proposals=snapshot.recent_proposals,
        proposal_scorecard=snapshot.proposal_scorecard,
        truth_scorecard=truth_scorecard_pack,
        recent_audit_packs=audit_packs,
        recent_analysis_reports=snapshot.recent_analysis_reports,
    )
    body = f"""
<header>
  <p class=\"muted\">Confinia Research Desk</p>
  <h1>Confinia Desk Monitor</h1>
  <p>{replace_domain_text('Continuous PRIMARY research state, active hypotheses, forecast contracts, process research, derived-state engineering queue, and run archive.', domain_pack)}</p>
</header>
{latest_section}
<section>
  <h2>Run archive</h2>
  <table>
    <tr><th>Run</th><th>Started</th><th>Decision</th><th>Sleep</th><th>Summary</th></tr>
    {''.join(run_rows) or '<tr><td colspan="5">No runs.</td></tr>'}
  </table>
</section>
<section>
  <h2>Active cases</h2>
  <div class="grid">{''.join(active_case_cards) or '<div class="card"><p>No active cases.</p></div>'}</div>
</section>
<section>
  <h2>Recent case reports</h2>
  <div class="grid">{''.join(case_report_cards) or '<div class="card"><p>No case reports yet.</p></div>'}</div>
</section>
<section>
  <h2>Open forecast contracts</h2>
  <table>
    <tr><th>Key</th><th>Owner</th><th>Kind</th><th>Hypothesis</th><th>Question</th><th>Deadline</th><th>Confidence</th></tr>
    {''.join(contract_rows) or '<tr><td colspan="7">No open forecast contracts.</td></tr>'}
  </table>
</section>
<section>
  <h2>Proposal ledger</h2>
  <table>
    <tr><th>Key</th><th>Action</th><th>Venue</th><th>Confidence</th><th>Outcome status</th><th>Latest signed bps</th><th>Summary</th></tr>
    {''.join(proposal_rows) or '<tr><td colspan="7">No proposals recorded yet.</td></tr>'}
  </table>
</section>
<section>
  <h2>Proposal scorecard</h2>
  <table>
    <tr><th>Horizon (h)</th><th>Settled</th><th>Hit rate</th><th>Avg signed return (bps)</th></tr>
    {''.join(scorecard_rows) or '<tr><td colspan="4">No settled proposal outcomes yet.</td></tr>'}
  </table>
</section>
<section>
  <h2>Truth scorecard</h2>
  <table>
    <tr><th>Contracts</th><td>{truth_scorecard_pack.get('contract_count')}</td></tr>
    <tr><th>Open contracts</th><td>{truth_scorecard_pack.get('open_count')}</td></tr>
    <tr><th>Overall accuracy</th><td>{(truth_scorecard_pack.get('overall') or {}).get('accuracy')}</td></tr>
    <tr><th>Chief accuracy</th><td>{(truth_scorecard_pack.get('chief_accuracy') or {}).get('accuracy')}</td></tr>
    <tr><th>Abstention precision</th><td>{(truth_scorecard_pack.get('abstention_precision') or {}).get('accuracy')}</td></tr>
    <tr><th>Skeptic rescue rate</th><td>{(truth_scorecard_pack.get('skeptic_rescue') or {}).get('rescue_rate')}</td></tr>
    <tr><th>Accuracy drift delta</th><td>{(truth_scorecard_pack.get('drift') or {}).get('accuracy_delta')}</td></tr>
  </table>
  <table>
    <tr><th>Weak regime</th><th>Accuracy</th><th>Scorable</th></tr>
    {''.join(truth_regime_rows) or '<tr><td colspan="3">No weak regime slices yet.</td></tr>'}
  </table>
  <table>
    <tr><th>Weak trigger</th><th>Accuracy</th><th>Scorable</th></tr>
    {''.join(truth_trigger_rows) or '<tr><td colspan="3">No weak trigger slices yet.</td></tr>'}
  </table>
</section>
<section>
  <h2>Audit packs</h2>
  <div class="grid">{''.join(audit_cards) or '<div class="card"><p>No audit packs yet.</p></div>'}</div>
</section>
<section>
  <h2>Process research</h2>
  <div class=\"grid\">{''.join(process_cards) or '<div class="card"><p>No process reports yet.</p></div>'}</div>
</section>
<section>
  <h2>Process publications</h2>
  <div class=\"grid\">{''.join(process_publication_cards) or '<div class="card"><p>No process publication candidates yet.</p></div>'}</div>
</section>
<section>
  <h2>Frontier research</h2>
  <div class=\"grid\">{''.join(frontier_cards) or '<div class="card"><p>No frontier reports yet.</p></div>'}</div>
</section>
<section>
  <h2>Frontier publications</h2>
  <div class=\"grid\">{''.join(frontier_publication_cards) or '<div class="card"><p>No frontier publication candidates yet.</p></div>'}</div>
</section>
<section>
  <h2>Analysis reports</h2>
  <div class="grid">{''.join(analysis_cards) or '<div class="card"><p>No analysis reports yet.</p></div>'}</div>
</section>
<section>
  <h2>Research jobs</h2>
  <div class="grid">{''.join(research_job_cards) or '<div class="card"><p>No queued or completed research jobs yet.</p></div>'}</div>
</section>
<section>
  <h2>Indicator engineering queue</h2>
  <div class=\"grid\">{''.join(open_request_cards) or '<div class="card"><p>No open indicator requests.</p></div>'}</div>
</section>
<section>
  <h2>Forum snapshot</h2>
  <pre>{forum_markdown}</pre>
</section>
"""
    index_path = site_root / "index.html"
    write_text(index_path, _html_shell("Confinia Desk Monitor", body))

    feed = {
        "generated_from_run_id": current_run_id,
        "latest_run": latest["run"],
        "latest_alpha_lab_pack": (latest.get("packet") or {}).get("alpha_lab_pack") if latest.get("packet") else None,
        "recent_runs": recent_runs,
        "active_cases": snapshot.active_cases,
        "recent_case_reports": case_reports,
        "active_hypotheses": snapshot.active_hypotheses,
        "docket_items": snapshot.docket_items,
        "recent_events": snapshot.recent_events,
        "indicator_requests": snapshot.indicator_requests,
        "recent_process_reports": process_reports,
        "recent_process_publications": process_publications,
        "recent_frontier_reports": frontier_reports,
        "recent_frontier_publications": frontier_publications,
        "open_forecast_contracts": snapshot.open_forecast_contracts,
        "recent_proposals": snapshot.recent_proposals,
        "proposal_scorecard": snapshot.proposal_scorecard,
        "truth_scorecard": truth_scorecard_pack,
        "recent_audit_packs": audit_packs,
        "recent_analysis_reports": analysis_reports,
        "recent_research_jobs": research_jobs,
        "latest_run_artifacts": {
            "dashboard_href": latest.get("dashboard_rel"),
            "chief_href": latest.get("chief_rel"),
            "packet_href": latest.get("packet_rel"),
            "manifest_href": latest.get("manifest_rel"),
            "process_report_href": latest.get("process_report_rel"),
        },
    }
    feed_path = site_root / "feed.json"
    write_json(feed_path, feed)

    hypotheses_path = site_root / "hypotheses.json"
    write_json(hypotheses_path, snapshot.active_hypotheses)
    active_cases_path = site_root / "active_cases.json"
    write_json(active_cases_path, snapshot.active_cases)
    case_reports_path = site_root / "case_reports.json"
    write_json(case_reports_path, case_reports)
    docket_path = site_root / "docket.json"
    write_json(docket_path, snapshot.docket_items)
    requests_path = site_root / "indicator_requests.json"
    write_json(requests_path, snapshot.indicator_requests)
    process_reports_path = site_root / "process_reports.json"
    write_json(process_reports_path, process_reports)
    process_publications_path = site_root / "process_publications.json"
    write_json(process_publications_path, process_publications)
    frontier_reports_path = site_root / "frontier_reports.json"
    write_json(frontier_reports_path, frontier_reports)
    frontier_publications_path = site_root / "frontier_publications.json"
    write_json(frontier_publications_path, frontier_publications)
    forecast_contracts_path = site_root / "forecast_contracts.json"
    write_json(forecast_contracts_path, snapshot.open_forecast_contracts)
    proposals_path = site_root / "proposal_ledger.json"
    write_json(proposals_path, snapshot.recent_proposals)
    proposal_scorecard_path = site_root / "proposal_scorecard.json"
    write_json(proposal_scorecard_path, snapshot.proposal_scorecard)
    truth_scorecard_path = site_root / "truth_scorecard.json"
    write_json(truth_scorecard_path, snapshot.truth_scorecard)
    audit_packs_path = site_root / "audit_packs.json"
    write_json(audit_packs_path, audit_packs)
    analysis_reports_path = site_root / "analysis_reports.json"
    write_json(analysis_reports_path, analysis_reports)
    research_jobs_path = site_root / "research_jobs.json"
    write_json(research_jobs_path, research_jobs)
    control_links: Dict[str, str] = {}
    control_hashes: Dict[str, str] = {}
    if program is not None and runtime_program_path is not None:
        from .runtime_services import doctor_snapshot, guardian_service_snapshot, research_worker_status

        control_payload = build_control_payload(
            storage=storage,
            program=program,
            runtime_program_path=runtime_program_path,
            services_snapshot={
                **guardian_service_snapshot(program, include_queue=True),
                "research_worker": research_worker_status(program, runtime_program_path=runtime_program_path),
            },
            doctor_snapshot=doctor_snapshot(runtime_program_path),
            policy=_load_toml(program.resolve_path(program.prompting["policy_path"])),
        )
        control_links = publish_control_plane(site_root=site_root, payload=control_payload)
        control_hashes = {
            "control_index": hash_file(site_root / control_links["control_index"]),
            "control_manifest": hash_file(site_root / control_links["control_manifest"]),
            "runtime_graph": hash_file(site_root / control_links["runtime_graph"]),
            "institution_graph": hash_file(site_root / control_links["institution_graph"]),
        }

    website_manifest = None
    if website_export_cfg:
        website_manifest = export_publications_to_website(storage=storage, website_cfg=website_export_cfg)

    manifest = {
        "index_path": str(index_path),
        "feed_path": str(feed_path),
        "hypotheses_path": str(hypotheses_path),
        "active_cases_path": str(active_cases_path),
        "case_reports_path": str(case_reports_path),
        "docket_path": str(docket_path),
        "indicator_requests_path": str(requests_path),
        "process_reports_path": str(process_reports_path),
        "process_publications_path": str(process_publications_path),
        "frontier_reports_path": str(frontier_reports_path),
        "frontier_publications_path": str(frontier_publications_path),
        "forecast_contracts_path": str(forecast_contracts_path),
        "proposals_path": str(proposals_path),
        "proposal_scorecard_path": str(proposal_scorecard_path),
        "truth_scorecard_path": str(truth_scorecard_path),
        "audit_packs_path": str(audit_packs_path),
        "analysis_reports_path": str(analysis_reports_path),
        "research_jobs_path": str(research_jobs_path),
        "website_manifest": website_manifest,
        **{f"{key}_path": str(site_root / rel) for key, rel in control_links.items()},
        "hashes": {
            "index_path": hash_file(index_path),
            "feed_path": hash_file(feed_path),
            "hypotheses_path": hash_file(hypotheses_path),
            "active_cases_path": hash_file(active_cases_path),
            "case_reports_path": hash_file(case_reports_path),
            "docket_path": hash_file(docket_path),
            "indicator_requests_path": hash_file(requests_path),
            "process_reports_path": hash_file(process_reports_path),
            "process_publications_path": hash_file(process_publications_path),
            "frontier_reports_path": hash_file(frontier_reports_path),
            "frontier_publications_path": hash_file(frontier_publications_path),
            "forecast_contracts_path": hash_file(forecast_contracts_path),
            "proposals_path": hash_file(proposals_path),
            "proposal_scorecard_path": hash_file(proposal_scorecard_path),
            "truth_scorecard_path": hash_file(truth_scorecard_path),
            "audit_packs_path": hash_file(audit_packs_path),
            "analysis_reports_path": hash_file(analysis_reports_path),
            "research_jobs_path": hash_file(research_jobs_path),
            **control_hashes,
        },
    }
    manifest_path = site_root / "site_manifest.json"
    manifest["manifest_path"] = str(manifest_path)
    write_json(manifest_path, manifest)
    manifest["hashes"]["manifest_path"] = hash_file(manifest_path)
    write_json(manifest_path, manifest)

    storage.record_publication(run_id=current_run_id, publication_kind="site_index", path=index_path, sha256=manifest["hashes"]["index_path"])
    storage.record_publication(run_id=current_run_id, publication_kind="site_feed", path=feed_path, sha256=manifest["hashes"]["feed_path"])
    storage.record_publication(
        run_id=current_run_id,
        publication_kind="site_truth_scorecard",
        path=truth_scorecard_path,
        sha256=manifest["hashes"]["truth_scorecard_path"],
    )
    storage.record_publication(run_id=current_run_id, publication_kind="site_manifest", path=manifest_path, sha256=manifest["hashes"]["manifest_path"])
    if control_links:
        storage.record_publication(
            run_id=current_run_id,
            publication_kind="control_index",
            path=site_root / control_links["control_index"],
            sha256=manifest["hashes"]["control_index"],
        )
        storage.record_publication(
            run_id=current_run_id,
            publication_kind="control_manifest",
            path=site_root / control_links["control_manifest"],
            sha256=manifest["hashes"]["control_manifest"],
        )
    if website_manifest and website_manifest.get("enabled"):
        website_manifest_path = Path(website_manifest["manifest_path"])
        storage.record_publication(
            run_id=current_run_id,
            publication_kind="website_export_manifest",
            path=website_manifest_path,
            sha256=website_manifest["hashes"]["manifest_path"],
        )
    return manifest
