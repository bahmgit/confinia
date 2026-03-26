from __future__ import annotations

import json
import math
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Sequence

from .agent_runtime import runtime_health, runtime_routing_rows
from .storage import Storage
from .truth_intelligence import compact_truth_scorecard
from .util import ensure_dir, write_json, write_text


def _html_shell(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
:root {{
  color-scheme: light;
  --bg:#ffffff;
  --panel:#ffffff;
  --fg:#000000;
  --muted:#666666;
  --line:#d0d0d0;
  --line-strong:#000000;
  --good:#000000;
  --warn:#000000;
  --bad:#000000;
  --shade:#f3f3f3;
}}
* {{ box-sizing:border-box; }}
html, body, button, input, select, textarea, summary, table, th, td, pre, code {{
  font-family: Monaco, Menlo, monospace;
  font-size:10px;
  line-height:1.4;
}}
body {{ margin:0; background:var(--bg); color:var(--fg); }}
main {{ max-width:none; margin:0; padding:12px; }}
h1,h2,h3 {{ margin:0; font-weight:700; font-size:10px; text-transform:uppercase; letter-spacing:0.06em; overflow-wrap:anywhere; }}
p {{ margin:0; }}
a {{ color:var(--fg); text-decoration:underline; }}
button {{
  appearance:none;
  border:1px solid var(--line-strong);
  background:var(--bg);
  color:var(--fg);
  padding:4px 8px;
  cursor:pointer;
}}
button.active {{ background:var(--fg); color:var(--bg); }}
input, select {{
  width:100%;
  border:1px solid var(--line-strong);
  background:var(--bg);
  color:var(--fg);
  padding:4px 6px;
}}
pre {{
  margin:0;
  white-space:pre-wrap;
  overflow-wrap:anywhere;
  background:var(--bg);
  border:1px solid var(--line);
  padding:8px;
}}
table {{ width:100%; border-collapse:collapse; }}
th, td {{ text-align:left; padding:7px 0; border-bottom:1px solid var(--line); vertical-align:top; }}
.muted {{ color:var(--muted); }}
.ok {{ color:var(--good); }}
.warn {{ color:var(--warn); }}
.bad {{ color:var(--bad); }}
.header {{
  display:block;
  padding:0 0 10px 0;
  border-bottom:1px solid var(--line-strong);
  margin-bottom:12px;
}}
.eyebrow {{ color:var(--muted); text-transform:uppercase; letter-spacing:0.08em; }}
.summary-strip {{
  display:grid;
  grid-template-columns:repeat(auto-fit, minmax(120px, 1fr));
  gap:6px;
  margin-bottom:12px;
}}
.metric {{
  border:1px solid var(--line);
  padding:6px;
  min-height:40px;
}}
.metric .label {{ color:var(--muted); margin-bottom:4px; text-transform:uppercase; }}
.metric .value {{ font-weight:700; }}
.workspace {{
  display:grid;
  grid-template-columns:minmax(0, 3fr) minmax(320px, 1fr);
  gap:12px;
  align-items:start;
}}
.panel {{
  border:1px solid var(--line);
}}
.graph-panel {{ overflow:hidden; }}
.graph-head {{
  display:flex;
  justify-content:space-between;
  gap:12px;
  align-items:center;
  padding:8px;
  border-bottom:1px solid var(--line);
}}
.graph-head p {{ margin-top:4px; }}
.toolbar {{ display:flex; gap:6px; align-items:center; flex-wrap:wrap; }}
.toolbar-note {{ color:var(--muted); }}
.graph-stage {{
  position:relative;
  min-height:900px;
  background:var(--bg);
}}
#graph-canvas {{
  display:block;
  width:100%;
  height:900px;
  background:var(--bg);
  touch-action:none;
  cursor:grab;
}}
#graph-canvas.dragging {{ cursor:grabbing; }}
.hover-card {{
  position:absolute;
  left:8px;
  bottom:8px;
  width:min(320px, calc(100% - 16px));
  min-height:48px;
  padding:8px;
  border:1px solid var(--line);
  background:var(--bg);
  pointer-events:none;
}}
.detail-stack {{
  display:grid;
  gap:8px;
  position:sticky;
  top:12px;
}}
.detail-card {{
  border:1px solid var(--line);
  padding:8px;
  overflow:hidden;
}}
.detail-card h2, .detail-card h3 {{ margin-bottom:0; }}
.detail-card + .detail-card {{ margin-top:0; }}
.detail-card.collapsed {{ padding-bottom:8px; }}
.card-toggle {{
  width:100%;
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:8px;
  padding:0 0 8px 0;
  border:none;
  background:transparent;
  color:var(--fg);
  text-align:left;
}}
.card-toggle:hover {{ background:transparent; color:var(--fg); }}
.card-toggle-mark {{ color:var(--muted); flex:0 0 auto; }}
.card-body[hidden] {{ display:none !important; }}
.detail-card details {{
  border-top:1px solid var(--line);
  padding-top:8px;
  margin-top:8px;
}}
.detail-card details:first-of-type {{
  border-top:none;
  padding-top:0;
  margin-top:0;
}}
summary {{
  cursor:pointer;
  list-style:none;
  text-transform:uppercase;
  letter-spacing:0.04em;
}}
summary::-webkit-details-marker {{ display:none; }}
.list {{
  display:grid;
  gap:0;
}}
.list-item {{
  padding:8px 0;
  border-top:1px solid var(--line);
  cursor:pointer;
  overflow:hidden;
  overflow-wrap:anywhere;
}}
.list-item:first-child {{ border-top:none; }}
.list-item:hover, .list-item.active {{ background:var(--shade); }}
.list-item-title {{
  display:grid;
  grid-template-columns:minmax(0, 1fr) auto;
  gap:8px;
  margin-bottom:2px;
  align-items:start;
}}
.list-item-title > * {{ min-width:0; overflow-wrap:anywhere; }}
.key-value {{
  display:grid;
  grid-template-columns:minmax(120px, 1fr) minmax(0, 1.3fr);
  gap:4px 8px;
  align-items:start;
}}
.key-value .key {{ color:var(--muted); }}
.key-value > div {{ min-width:0; overflow-wrap:anywhere; }}
.linked-list {{
  display:flex;
  flex-wrap:wrap;
  gap:6px;
}}
.linked-item {{
  border:1px solid var(--line);
  padding:4px 8px;
  cursor:pointer;
  color:var(--muted);
  overflow-wrap:anywhere;
}}
.linked-item:hover {{ border-color:var(--line-strong); color:var(--fg); background:var(--shade); }}
.selection-summary {{ margin-top:8px; }}
.controls-grid {{
  display:grid;
  grid-template-columns:minmax(0, 1fr) minmax(110px, 1fr);
  gap:6px;
}}
.controls-grid .full {{ grid-column:1 / -1; }}
.detail-label {{
  color:var(--muted);
  text-transform:uppercase;
  letter-spacing:0.04em;
  margin-bottom:4px;
}}
td, th, summary, .muted, strong {{ overflow-wrap:anywhere; }}
@media (max-width: 1320px) {{
  .workspace {{ grid-template-columns:1fr; }}
  .detail-stack {{ position:static; }}
}}
</style>
</head>
<body>
<main>{body}</main>
</body>
</html>"""


def _json_script(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=True).replace("</", "<\\/")


def _clip(value: Any, *, max_chars: int = 112) -> str:
    text = str(value or "").strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _clean_label(value: Any, *, fallback: str) -> str:
    text = str(value or "").strip()
    return text or fallback


def _node(
    *,
    node_id: str,
    kind: str,
    label: str,
    cluster: str,
    ring: int,
    detail: Dict[str, Any],
    summary: str = "",
    metrics: Dict[str, Any] | None = None,
    status: str | None = None,
) -> Dict[str, Any]:
    return {
        "id": node_id,
        "kind": kind,
        "label": label,
        "cluster": cluster,
        "ring": ring,
        "summary": _clip(summary, max_chars=144),
        "status": status,
        "metrics": metrics or {},
        "detail": detail,
    }


def _dedupe_nodes(nodes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: Dict[str, Dict[str, Any]] = {}
    for node in nodes:
        deduped.setdefault(str(node["id"]), node)
    return list(deduped.values())


def _layout_nodes(nodes: Sequence[Dict[str, Any]], *, order: Sequence[str], width: int = 1560, height: int = 860) -> List[Dict[str, Any]]:
    center_x = width / 2.0
    center_y = height / 2.0
    groups: Dict[str, List[Dict[str, Any]]] = {}
    roots: List[Dict[str, Any]] = []
    for node in _dedupe_nodes(nodes):
        cluster = str(node.get("cluster") or "other")
        if cluster == "root":
            roots.append(node)
        else:
            groups.setdefault(cluster, []).append(node)
    laid_out: List[Dict[str, Any]] = []
    for idx, node in enumerate(sorted(roots, key=lambda item: str(item.get("label") or item["id"]))):
        laid_out.append({**node, "x": center_x + (idx * 130), "y": center_y})
    visible_groups = [group for group in order if groups.get(group)]
    for extra in groups:
        if extra not in visible_groups:
            visible_groups.append(extra)
    sector_span = (2.0 * math.pi) / max(len(visible_groups), 1)
    for group_index, group in enumerate(visible_groups):
        rows = sorted(groups.get(group, []), key=lambda item: str(item.get("label") or item["id"]))
        if not rows:
            continue
        base_angle = (-math.pi / 2.0) + (group_index * sector_span)
        spread = min(sector_span * 0.82, 0.34 * max(len(rows) - 1, 0) + 0.30)
        start_angle = base_angle - (spread / 2.0)
        for row_index, node in enumerate(rows):
            angle = base_angle if len(rows) == 1 else start_angle + (spread * row_index / max(len(rows) - 1, 1))
            radius = 145 + (max(1, int(node.get("ring") or 1)) - 1) * 118
            laid_out.append(
                {
                    **node,
                    "x": round(center_x + (radius * math.cos(angle)), 2),
                    "y": round(center_y + (radius * math.sin(angle)), 2),
                }
            )
    return laid_out


def _service_status(row: Dict[str, Any]) -> str:
    runtime = row.get("service_runtime") or {}
    if runtime.get("active") is True:
        return "active"
    if row.get("ok"):
        return "ready"
    return "issue"


def _runtime_graph(
    storage: Storage,
    focus_run: Dict[str, Any] | None,
    services: Sequence[Dict[str, Any]],
    research_worker: Dict[str, Any],
    runtime_state: Dict[str, Any],
    doctor_snapshot: Dict[str, Any],
) -> Dict[str, Any]:
    nodes: List[Dict[str, Any]] = [
        _node(
            node_id="root:system",
            kind="root",
            label="Confinia",
            cluster="root",
            ring=0,
            detail={"surface": "system"},
            summary="Live runtime topology across services, data sources, active run execution, and model backends.",
            metrics={
                "services": len(services),
                "profiles": len(runtime_state.get("profiles") or []),
                "data_sources": len(doctor_snapshot.get("data_source_probes") or []),
            },
            status="active",
        )
    ]
    edges: List[Dict[str, Any]] = []
    service_ids: Dict[str, str] = {}
    for row in services:
        service_id = f"service:{row['name']}"
        service_ids[str(row["name"])] = service_id
        health = row.get("health") or {}
        summary = health.get("current_stage") or health.get("status") or row.get("issue") or "service ready"
        nodes.append(
            _node(
                node_id=service_id,
                kind="service",
                label=str(row["name"]),
                cluster="service",
                ring=1,
                detail=row,
                summary=str(summary),
                metrics={
                    "manager": (row.get("service_runtime") or {}).get("manager") or row.get("manager"),
                    "pid": (row.get("service_runtime") or {}).get("pid"),
                },
                status=_service_status(row),
            )
        )
        edges.append({"from": "root:system", "to": service_id, "label": "service"})
    for row in runtime_state.get("profiles") or []:
        profile_name = str(row.get("profile_name") or "runtime")
        nodes.append(
            _node(
                node_id=f"runtime:{profile_name}",
                kind="runtime",
                label=profile_name,
                cluster="runtime",
                ring=2,
                detail=row,
                summary=f"{row.get('backend')} / {row.get('provider_mode')}",
                metrics={"model": row.get("model"), "backend": row.get("backend")},
                status="active" if row.get("ok") else "issue",
            )
        )
        edges.append({"from": "root:system", "to": f"runtime:{profile_name}", "label": "profile"})
    for row in doctor_snapshot.get("data_source_probes") or []:
        name = str(row.get("name") or "data_source")
        node_id = f"datasource:{name}"
        nodes.append(
            _node(
                node_id=node_id,
                kind="datasource",
                label=name,
                cluster="datasource",
                ring=4,
                detail=row,
                summary=row.get("issue") or "reachable",
                metrics={"ok": row.get("ok")},
                status="active" if row.get("ok") else "issue",
            )
        )
        if "options" in name and service_ids.get("confinia"):
            edges.append({"from": node_id, "to": service_ids["confinia"], "label": "feeds"})
        elif "macro" in name and service_ids.get("confinia"):
            edges.append({"from": node_id, "to": service_ids["confinia"], "label": "feeds"})
        else:
            if service_ids.get("confinia"):
                edges.append({"from": node_id, "to": service_ids["confinia"], "label": "feeds"})
            if service_ids.get("alpha_lab"):
                edges.append({"from": node_id, "to": service_ids["alpha_lab"], "label": "feeds"})
    active_jobs = ((research_worker.get("queue") or {}).get("active")) or []
    for row in active_jobs:
        job_key = str(row.get("job_key") or "").strip()
        if not job_key:
            continue
        job_id = f"job:{job_key}"
        nodes.append(
            _node(
                node_id=job_id,
                kind="job",
                label=_clean_label(row.get("title"), fallback=job_key),
                cluster="job",
                ring=3,
                detail=row,
                summary=row.get("status") or row.get("request_kind") or "active research job",
                metrics={"priority": row.get("priority"), "status": row.get("status")},
                status="active",
            )
        )
        if service_ids.get("confinia_research_jobs"):
            edges.append({"from": service_ids["confinia_research_jobs"], "to": job_id, "label": "runs"})
    run_row = None
    live_runs = doctor_snapshot.get("live_runs") or []
    if live_runs:
        focus_run_id = str(live_runs[0].get("run_id") or "").strip()
        run_row = storage.load_run(focus_run_id) if focus_run_id else None
        if run_row is None and focus_run is not None and str(focus_run.get("run_id") or "") == focus_run_id:
            run_row = focus_run
        if run_row is not None:
            run_row = {**run_row, **live_runs[0]}
    elif focus_run is not None:
        run_row = focus_run
    if run_row is not None:
        run_id = str(run_row.get("run_id") or "").strip()
        run_node_id = f"run:{run_id}"
        nodes.append(
            _node(
                node_id=run_node_id,
                kind="run",
                label=run_id,
                cluster="run",
                ring=2,
                detail=run_row,
                summary=run_row.get("summary") or run_row.get("trigger_classification") or run_row.get("status") or "run",
                metrics={"status": run_row.get("status"), "mandate_key": run_row.get("mandate_key")},
                status="active" if run_row.get("status") == "running" else "ready",
            )
        )
        if service_ids.get("confinia"):
            edges.append({"from": service_ids["confinia"], "to": run_node_id, "label": "owns"})
        for row in storage.load_run_case_reports(run_id)[:6]:
            case_key = str(row["case_key"])
            case_id = f"case:{case_key}"
            nodes.append(
                _node(
                    node_id=case_id,
                    kind="case",
                    label=_clean_label(row.get("title"), fallback=case_key),
                    cluster="case",
                    ring=3,
                    detail=row,
                    summary=row.get("summary") or row.get("case_kind") or "case",
                    metrics={"status": row.get("status"), "kind": row.get("case_kind")},
                    status=row.get("status"),
                )
            )
            edges.append({"from": run_node_id, "to": case_id, "label": "case"})
        for row in storage.load_run_role_executions(run_id)[:8]:
            execution_key = str(row["execution_key"])
            role_id = f"role:{execution_key}"
            nodes.append(
                _node(
                    node_id=role_id,
                    kind="role",
                    label=_clean_label(row.get("role_name"), fallback=execution_key),
                    cluster="role",
                    ring=4,
                    detail=row,
                    summary=f"{row.get('runtime_profile') or 'runtime'} / {row.get('duration_sec') or 'n/a'}s",
                    metrics={"profile": row.get("runtime_profile"), "prompt_chars": row.get("prompt_chars")},
                    status="active" if row.get("status") == "running" else "ready",
                )
            )
            edges.append({"from": run_node_id, "to": role_id, "label": "role"})
            case_key = str(row.get("case_key") or "").strip()
            if case_key:
                edges.append({"from": f"case:{case_key}", "to": role_id, "label": "uses"})
        for row in storage.load_run_research_jobs(run_id)[:6]:
            job_key = str(row["job_key"])
            job_id = f"job:{job_key}"
            nodes.append(
                _node(
                    node_id=job_id,
                    kind="job",
                    label=_clean_label(row.get("title"), fallback=job_key),
                    cluster="job",
                    ring=4,
                    detail=row,
                    summary=row.get("status") or row.get("request_kind") or "research job",
                    metrics={"status": row.get("status"), "priority": row.get("priority")},
                    status=row.get("status"),
                )
            )
            edges.append({"from": run_node_id, "to": job_id, "label": "research"})
    return {
        "nodes": _layout_nodes(nodes, order=["service", "runtime", "run", "case", "role", "job", "datasource"]),
        "edges": edges,
        "view": "system",
    }


def _institution_graph(snapshot, truth_scorecard: Dict[str, Any], proposal_scorecard: Dict[str, Any], review_queue: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    nodes: List[Dict[str, Any]] = [
        _node(
            node_id="root:institution",
            kind="root",
            label="Institution",
            cluster="root",
            ring=0,
            detail={"surface": "institution"},
            summary="Active review, hypotheses, sleeves, reports, and truth surfaces from durable state.",
            metrics={
                "reviews": len(review_queue),
                "cases": len(snapshot.active_cases),
                "hypotheses": len(snapshot.active_hypotheses),
            },
            status="active",
        ),
        _node(
            node_id="truth:scorecard",
            kind="truth",
            label="Truth",
            cluster="truth",
            ring=2,
            detail=truth_scorecard,
            summary=f"overall accuracy {truth_scorecard.get('overall', {}).get('accuracy') or 'n/a'} / open {truth_scorecard.get('open_count') or 0}",
            metrics={
                "overall_accuracy": (truth_scorecard.get("overall") or {}).get("accuracy"),
                "open_contracts": truth_scorecard.get("open_count"),
            },
            status="active",
        ),
        _node(
            node_id="truth:proposals",
            kind="truth",
            label="Proposal Outcomes",
            cluster="truth",
            ring=2,
            detail=proposal_scorecard,
            summary=f"settled {proposal_scorecard.get('settled_outcome_count') or 0} / proposals {proposal_scorecard.get('proposal_count') or 0}",
            metrics={
                "proposal_count": proposal_scorecard.get("proposal_count"),
                "settled_outcomes": proposal_scorecard.get("settled_outcome_count"),
            },
            status="ready",
        ),
    ]
    edges: List[Dict[str, Any]] = [
        {"from": "root:institution", "to": "truth:scorecard", "label": "scores"},
        {"from": "root:institution", "to": "truth:proposals", "label": "scores"},
    ]
    for row in list(review_queue)[:8]:
        queue_key = str(row.get("queue_key") or row.get("review_key") or row.get("event_key") or row.get("title") or "")
        node_id = f"review:{queue_key}"
        nodes.append(
            _node(
                node_id=node_id,
                kind="review",
                label=_clean_label(row.get("title"), fallback=queue_key or "review"),
                cluster="review",
                ring=1,
                detail=row,
                summary=row.get("body_markdown") or row.get("review_kind") or "operator review",
                metrics={"severity": row.get("severity"), "kind": row.get("review_kind")},
                status=row.get("severity") or "normal",
            )
        )
        edges.append({"from": "root:institution", "to": node_id, "label": "review"})
        case_key = str(row.get("case_key") or "").strip()
        if case_key:
            edges.append({"from": node_id, "to": f"case:{case_key}", "label": "case"})
    for row in snapshot.active_cases[:8]:
        key = str(row["case_key"])
        nodes.append(
            _node(
                node_id=f"case:{key}",
                kind="case",
                label=_clean_label(row.get("title"), fallback=key),
                cluster="case",
                ring=2,
                detail=row,
                summary=row.get("summary") or row.get("case_kind") or "active case",
                metrics={"status": row.get("status"), "kind": row.get("case_kind")},
                status=row.get("status"),
            )
        )
        edges.append({"from": "root:institution", "to": f"case:{key}", "label": "case"})
    for row in snapshot.active_hypotheses[:8]:
        key = str(row["hypothesis_key"])
        nodes.append(
            _node(
                node_id=f"hypothesis:{key}",
                kind="hypothesis",
                label=_clean_label(row.get("title"), fallback=key),
                cluster="hypothesis",
                ring=3,
                detail=row,
                summary=row.get("summary") or row.get("status") or "hypothesis",
                metrics={"status": row.get("status")},
                status=row.get("status"),
            )
        )
        edges.append({"from": "root:institution", "to": f"hypothesis:{key}", "label": "hypothesis"})
    for row in snapshot.recent_proposals[:8]:
        proposal_key = str(row["proposal_key"])
        label = f"{row.get('action') or 'proposal'}"
        if row.get("expression"):
            label = f"{label} {row['expression']}"
        nodes.append(
            _node(
                node_id=f"proposal:{proposal_key}",
                kind="proposal",
                label=_clip(label, max_chars=28),
                cluster="proposal",
                ring=3,
                detail=row,
                summary=row.get("thesis") or row.get("evaluation_mode") or "proposal",
                metrics={
                    "confidence": row.get("confidence"),
                    "outcome": row.get("latest_outcome_status"),
                },
                status=row.get("latest_outcome_status") or "open",
            )
        )
        edges.append({"from": "root:institution", "to": f"proposal:{proposal_key}", "label": "proposal"})
        case_key = str(row.get("case_key") or "").strip()
        if case_key:
            edges.append({"from": f"case:{case_key}", "to": f"proposal:{proposal_key}", "label": "supports"})
        hypothesis_key = str(row.get("hypothesis_key") or "").strip()
        if hypothesis_key:
            edges.append({"from": f"hypothesis:{hypothesis_key}", "to": f"proposal:{proposal_key}", "label": "thesis"})
    for row in snapshot.deployment_sleeves[:8]:
        sleeve_id = str(row["sleeve_id"])
        nodes.append(
            _node(
                node_id=f"sleeve:{sleeve_id}",
                kind="sleeve",
                label=sleeve_id,
                cluster="sleeve",
                ring=4,
                detail=row,
                summary=row.get("status") or row.get("stage") or "deployment sleeve",
                metrics={"status": row.get("status"), "stage": row.get("stage")},
                status=row.get("status"),
            )
        )
        hypothesis_key = str(row.get("source_hypothesis_key") or "").strip()
        if hypothesis_key:
            edges.append({"from": f"hypothesis:{hypothesis_key}", "to": f"sleeve:{sleeve_id}", "label": "deploys"})
    for row in snapshot.recent_deployment_decisions[:8]:
        decision_key = str(row["decision_key"])
        nodes.append(
            _node(
                node_id=f"decision:{decision_key}",
                kind="decision",
                label=_clean_label(row.get("decision_kind"), fallback=decision_key),
                cluster="decision",
                ring=4,
                detail=row,
                summary=row.get("summary") or row.get("decision_kind") or "deployment decision",
                metrics={"sleeve_id": row.get("sleeve_id"), "case_key": row.get("source_case_key")},
                status=row.get("decision_kind"),
            )
        )
        sleeve_id = str(row.get("sleeve_id") or "").strip()
        if sleeve_id:
            edges.append({"from": f"sleeve:{sleeve_id}", "to": f"decision:{decision_key}", "label": "decision"})
        case_key = str(row.get("source_case_key") or "").strip()
        if case_key:
            edges.append({"from": f"case:{case_key}", "to": f"decision:{decision_key}", "label": "source"})
    report_sources = [
        ("process", snapshot.recent_process_reports[:4]),
        ("analysis", snapshot.recent_analysis_reports[:4]),
        ("frontier", snapshot.recent_frontier_reports[:4]),
        ("case", snapshot.recent_case_reports[:4]),
    ]
    for report_kind, rows in report_sources:
        for row in rows:
            report_key = str(row.get("run_id") or row.get("case_key") or row.get("created_at_utc") or report_kind)
            node_id = f"report:{report_kind}:{report_key}"
            nodes.append(
                _node(
                    node_id=node_id,
                    kind="report",
                    label=_clean_label(row.get("title"), fallback=f"{report_kind} report"),
                    cluster="report",
                    ring=5,
                    detail={**row, "report_kind": report_kind},
                    summary=row.get("summary") or report_kind,
                    metrics={"kind": report_kind, "created_at_utc": row.get("created_at_utc")},
                    status=report_kind,
                )
            )
            edges.append({"from": "root:institution", "to": node_id, "label": report_kind})
            case_key = str(row.get("case_key") or "").strip()
            if case_key:
                edges.append({"from": f"case:{case_key}", "to": node_id, "label": "report"})
    return {
        "nodes": _layout_nodes(nodes, order=["review", "truth", "case", "hypothesis", "proposal", "sleeve", "decision", "report"]),
        "edges": edges,
        "view": "institution",
    }


def _latest_run_causality(storage: Storage, latest_run: Dict[str, Any] | None) -> Dict[str, Any]:
    if latest_run is None:
        return {}
    run_id = str(latest_run.get("run_id") or "").strip()
    if not run_id:
        return {}
    events = storage.load_run_events(run_id)
    case_reports = storage.load_run_case_reports(run_id)
    role_executions = storage.load_run_role_executions(run_id)
    research_jobs = storage.load_run_research_jobs(run_id)
    memory_retrievals = [
        row
        for row in storage.load_memory_retrieval_events(limit=96)
        if str(row.get("source_run_id") or "").strip() == run_id
    ][:24]
    study_events = [
        row
        for row in storage.load_study_events(limit=96)
        if str(row.get("source_run_id") or "").strip() == run_id
    ][:24]
    deployment_decisions = [
        row
        for row in storage.load_recent_deployment_decisions(limit=48)
        if str(row.get("run_id") or "").strip() == run_id
    ][:16]
    return {
        "run_id": run_id,
        "trigger_classification": latest_run.get("trigger_classification"),
        "status": latest_run.get("status"),
        "summary": latest_run.get("summary"),
        "event_count": len(events),
        "case_count": len(case_reports),
        "role_count": len(role_executions),
        "job_count": len(research_jobs),
        "memory_retrieval_count": len(memory_retrievals),
        "study_event_count": len(study_events),
        "deployment_decision_count": len(deployment_decisions),
        "events": [
            {
                "event_type": row.get("event_type"),
                "severity": row.get("severity"),
                "title": row.get("title"),
                "created_at_utc": row.get("created_at_utc"),
            }
            for row in events[:12]
        ],
        "cases": [
            {
                "case_key": row.get("case_key"),
                "title": row.get("title"),
                "case_kind": row.get("case_kind"),
                "status": row.get("status"),
            }
            for row in case_reports[:10]
        ],
        "roles": [
            {
                "role_name": row.get("role_name"),
                "runtime_profile": row.get("runtime_profile"),
                "duration_sec": row.get("duration_sec"),
                "prompt_chars": row.get("prompt_chars"),
            }
            for row in role_executions[:12]
        ],
        "retrievals": [
            {
                "role_name": row.get("role_name"),
                "scope_kind": row.get("scope_kind"),
                "selected_count": len(row.get("selected_node_keys") or []),
                "query_text": row.get("query_text"),
            }
            for row in memory_retrievals[:12]
        ],
        "deployment_decisions": [
            {
                "decision_kind": row.get("decision_kind"),
                "sleeve_id": row.get("sleeve_id"),
                "source_case_key": row.get("source_case_key"),
            }
            for row in deployment_decisions[:8]
        ],
    }


def build_control_payload(*, storage: Storage, program, runtime_program_path: Path, services_snapshot: Dict[str, Any], doctor_snapshot: Dict[str, Any], policy: Dict[str, Any]) -> Dict[str, Any]:
    latest_run = storage.load_latest_run()
    snapshot = storage.load_memory_snapshot(
        max_hypotheses=16,
        max_posts=24,
        max_notes=16,
        max_docket=16,
        max_events=24,
        max_indicator_requests=16,
        max_process_reports=8,
        max_process_publications=8,
        max_frontier_reports=8,
        max_frontier_publications=8,
        max_forecast_contracts=12,
        max_proposals=12,
        max_audit_packs=8,
        max_analysis_reports=8,
        max_case_reports=8,
        max_cases=16,
        max_packets=4,
    )
    runtime_state = runtime_health(program)
    roles = list(program.role_prompt_map().keys())
    model_routing = runtime_routing_rows(program, policy, roles)
    review_queue = storage.load_operator_review_queue(limit=24)
    truth_scorecard = compact_truth_scorecard(snapshot.truth_scorecard)
    proposal_scorecard = snapshot.proposal_scorecard
    live_runs = list(doctor_snapshot.get("live_runs") or [])
    focus_run = latest_run
    if live_runs:
        live_run_id = str(live_runs[0].get("run_id") or "").strip()
        if live_run_id:
            focus_run = storage.load_run(live_run_id) or focus_run
            if focus_run is not None:
                focus_run = {**focus_run, **live_runs[0]}
    latest_run_causality = _latest_run_causality(storage, focus_run)
    services = list(services_snapshot.get("services") or [])
    service_healthy_count = sum(1 for row in services if row.get("ok"))
    return {
        "runtime": runtime_state,
        "model_routing": model_routing,
        "services": services_snapshot,
        "doctor": doctor_snapshot,
        "latest_run": latest_run,
        "focus_run": focus_run,
        "latest_run_causality": latest_run_causality,
        "review_queue": review_queue,
        "summary": {
            "service_count": len(services),
            "service_healthy_count": service_healthy_count,
            "data_source_count": len(doctor_snapshot.get("data_source_probes") or []),
            "active_run_count": len(live_runs),
            "active_case_count": len(snapshot.active_cases),
            "active_hypothesis_count": len(snapshot.active_hypotheses),
            "deployment_sleeve_count": len(snapshot.deployment_sleeves),
            "deployment_decision_count": len(snapshot.recent_deployment_decisions),
            "research_job_running_count": int((((services_snapshot.get("research_jobs") or {}).get("counts") or {}).get("running")) or 0),
            "operator_review_count": len(review_queue),
            "latest_run_memory_retrieval_count": int(latest_run_causality.get("memory_retrieval_count") or 0),
            "truth_open_contract_count": int(truth_scorecard.get("open_count") or 0),
            "truth_accuracy": (truth_scorecard.get("overall") or {}).get("accuracy"),
            "chief_truth_accuracy": (truth_scorecard.get("chief_accuracy") or {}).get("accuracy"),
        },
        "snapshot": {
            "active_cases": snapshot.active_cases,
            "active_hypotheses": snapshot.active_hypotheses,
            "deployment_sleeves": snapshot.deployment_sleeves,
            "recent_deployment_decisions": snapshot.recent_deployment_decisions,
            "recent_proposals": snapshot.recent_proposals,
            "proposal_scorecard": proposal_scorecard,
            "recent_case_reports": snapshot.recent_case_reports,
            "recent_analysis_reports": snapshot.recent_analysis_reports,
            "recent_process_reports": snapshot.recent_process_reports,
            "recent_frontier_reports": snapshot.recent_frontier_reports,
            "open_forecast_contracts": snapshot.open_forecast_contracts,
            "truth_scorecard": truth_scorecard,
        },
        "graphs": {
            "runtime": _runtime_graph(
                storage,
                focus_run,
                services,
                services_snapshot.get("research_worker", {}),
                runtime_state,
                doctor_snapshot,
            ),
            "institution": _institution_graph(snapshot, truth_scorecard, proposal_scorecard, review_queue),
        },
    }


def render_control_plane_html(payload: Dict[str, Any]) -> str:
    data_json = _json_script(payload)
    body = f"""
<section class="header">
  <h1>Confinia</h1>
</section>
<section class="summary-strip" id="summary-strip"></section>
<div class="workspace">
  <section class="panel graph-panel">
    <div class="graph-head">
      <div>
        <div class="eyebrow">Graph</div>
        <h2 id="graph-title">Runtime Graph</h2>
        <p class="muted">drag pan · wheel zoom · hover inspect · click pin</p>
      </div>
      <div id="graph-toolbar" class="toolbar">
        <button data-graph="runtime" class="active">Runtime</button>
        <button data-graph="institution">Institution</button>
        <button id="graph-reset" type="button">Reset View</button>
      </div>
    </div>
    <div class="graph-stage">
      <svg id="graph-canvas" viewBox="0 0 1560 900" preserveAspectRatio="xMidYMid meet"></svg>
      <div class="hover-card" id="graph-hover"><div class="muted">Hover a node for context. Click to pin selection.</div></div>
    </div>
  </section>
  <aside class="detail-stack">
    <section class="detail-card" data-section="selection" id="selection-card">
      <button type="button" class="card-toggle" data-section-toggle="selection" aria-expanded="true">
        <h2>Selection</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="selection" id="selection-body"></div>
    </section>
    <section class="detail-card" data-section="index">
      <button type="button" class="card-toggle" data-section-toggle="index" aria-expanded="true">
        <h2>Index</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="index">
      <div class="controls-grid">
        <div class="full">
          <div class="detail-label">Search</div>
          <input id="index-query" type="search" spellcheck="false" placeholder="search runs cases roles reviews proposals reports services sources" />
        </div>
        <div>
          <div class="detail-label">Scope</div>
          <select id="index-scope">
            <option value="all">all</option>
            <option value="review">review</option>
            <option value="run">run</option>
            <option value="case">case</option>
            <option value="hypothesis">hypothesis</option>
            <option value="proposal">proposal</option>
            <option value="decision">decision</option>
            <option value="report">report</option>
            <option value="runtime">runtime</option>
            <option value="datasource">datasource</option>
            <option value="truth">truth</option>
          </select>
        </div>
        <div>
          <div class="detail-label">Sort</div>
          <select id="index-sort">
            <option value="relevance">relevance</option>
            <option value="newest">newest</option>
            <option value="severity">severity</option>
            <option value="status">status</option>
          </select>
        </div>
      </div>
      <div class="list" id="index-results"></div>
      </div>
    </section>
    <section class="detail-card" data-section="review">
      <button type="button" class="card-toggle" data-section-toggle="review" aria-expanded="true">
        <h2>Review Queue</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="review">
      <div class="list" id="review-list"></div>
      </div>
    </section>
    <section class="detail-card" data-section="run">
      <button type="button" class="card-toggle" data-section-toggle="run" aria-expanded="true">
        <h2>Run Flow</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="run">
      <div id="run-flow"></div>
      </div>
    </section>
    <section class="detail-card" data-section="stances">
      <button type="button" class="card-toggle" data-section-toggle="stances" aria-expanded="true">
        <h2>Stances And Proposals</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="stances">
      <div class="list" id="stance-list"></div>
      </div>
    </section>
    <section class="detail-card" data-section="reports">
      <button type="button" class="card-toggle" data-section-toggle="reports" aria-expanded="true">
        <h2>Reports And Outcomes</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="reports">
      <div class="list" id="report-list"></div>
      </div>
    </section>
    <section class="detail-card" data-section="runtime">
      <button type="button" class="card-toggle" data-section-toggle="runtime" aria-expanded="true">
        <h2>Runtime And Sources</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="runtime">
      <div id="runtime-health"></div>
      </div>
    </section>
    <section class="detail-card" data-section="truth">
      <button type="button" class="card-toggle" data-section-toggle="truth" aria-expanded="true">
        <h2>Truth And Calibration</h2>
        <span class="card-toggle-mark">[-]</span>
      </button>
      <div class="card-body" data-section-body="truth">
      <div id="truth-panel"></div>
      </div>
    </section>
  </aside>
</div>
<script id="control-data" type="application/json">{data_json}</script>
<script>
const DATA = JSON.parse(document.getElementById('control-data').textContent);
const GRAPHS = DATA.graphs || {{}};
const GRAPH_NAMES = ['runtime', 'institution'];
const GRAPH_LABELS = {{ runtime: 'Runtime Graph', institution: 'Institution Graph' }};
const CANVAS_WIDTH = 1560;
const CANVAS_HEIGHT = 900;
const NODE_INDEX = {{}};
const GRAPH_INDEX = {{}};
const LAYOUT_CACHE = {{}};
const VIEW_STATE = Object.fromEntries(GRAPH_NAMES.map((name) => [name, {{ scale: 1, tx: 0, ty: 0 }}]));
const SECTION_STORAGE_KEY = 'confinia.control.sections.v1';
const SECTION_DEFAULTS = {{
  selection: true,
  index: true,
  review: true,
  run: true,
  stances: true,
  reports: true,
  runtime: true,
  truth: true,
}};
GRAPH_NAMES.forEach((graphName) => {{
  const graph = GRAPHS[graphName] || {{ nodes: [], edges: [] }};
  (graph.nodes || []).forEach((node) => {{
    NODE_INDEX[node.id] = node;
    GRAPH_INDEX[node.id] = graphName;
  }});
}});
let currentGraph = 'runtime';
let selectedNodeId = ((GRAPHS.runtime || {{}}).nodes || [])[0]?.id || ((GRAPHS.institution || {{}}).nodes || [])[0]?.id || null;
let dragState = null;

function loadSectionState() {{
  try {{
    const parsed = JSON.parse(window.localStorage.getItem(SECTION_STORAGE_KEY) || '{{}}');
    return {{ ...SECTION_DEFAULTS, ...(parsed || {{}}) }};
  }} catch (_error) {{
    return {{ ...SECTION_DEFAULTS }};
  }}
}}

const SECTION_STATE = loadSectionState();

function esc(value) {{
  return String(value ?? '').replace(/[&<>"]/g, (ch) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[ch]));
}}

function fmt(value) {{
  if (value === null || value === undefined || value === '') return 'n/a';
  return esc(value);
}}

function statusClass(value) {{
  const token = String(value ?? '').toLowerCase();
  if (['ok', 'healthy', 'active', 'running', 'completed', 'ready'].includes(token)) return 'ok';
  if (['warning', 'warn', 'sleep', 'monitor', 'pending', 'queued', 'normal', 'open'].includes(token)) return 'warn';
  return 'bad';
}}

function parseTime(value) {{
  const ts = Date.parse(String(value || ''));
  return Number.isFinite(ts) ? ts : 0;
}}

function severityRank(value) {{
  return {{
    critical: 5,
    high: 4,
    warning: 3,
    warn: 3,
    pending: 2,
    normal: 1,
    low: 0,
  }}[String(value || '').toLowerCase()] ?? 0;
}}

function statusRank(value) {{
  return {{
    issue: 5,
    failed: 5,
    stale: 5,
    pending: 4,
    queued: 4,
    open: 4,
    running: 3,
    active: 3,
    watch: 2,
    ready: 2,
    completed: 1,
    ok: 1,
  }}[String(value || '').toLowerCase()] ?? 0;
}}

function renderSummary() {{
  const grid = document.getElementById('summary-strip');
  const items = [
    ['Health', DATA.doctor.ok ? '<span class="ok">ok</span>' : '<span class="bad">issues</span>'],
    ['Services', `${{DATA.summary.service_healthy_count}} / ${{DATA.summary.service_count}} healthy`],
    ['Data Sources', DATA.summary.data_source_count],
    ['Active Runs', DATA.summary.active_run_count],
    ['Operator Reviews', DATA.summary.operator_review_count],
    ['Active Cases', DATA.summary.active_case_count],
    ['Active Hypotheses', DATA.summary.active_hypothesis_count],
    ['Deployment Sleeves', DATA.summary.deployment_sleeve_count],
    ['Running Research Jobs', DATA.summary.research_job_running_count],
    ['Latest Retrievals', DATA.summary.latest_run_memory_retrieval_count],
    ['Deployment Decisions', DATA.summary.deployment_decision_count],
    ['Open Contracts', DATA.summary.truth_open_contract_count],
    ['Truth Accuracy', DATA.summary.truth_accuracy ?? 'n/a'],
    ['Chief Accuracy', DATA.summary.chief_truth_accuracy ?? 'n/a'],
  ];
  grid.innerHTML = items.map(([title, value]) => `<div class="metric"><div class="label">${{title}}</div><div class="value">${{value}}</div></div>`).join('');
}}

function listItem({{ title, meta, body, nodeId }}) {{
  const graphName = nodeId ? GRAPH_INDEX[nodeId] || '' : '';
  const attrs = nodeId ? ` data-node-id="${{esc(nodeId)}}" data-graph="${{esc(graphName)}}"` : '';
  return `
    <div class="list-item"${{attrs}}>
      <div class="list-item-title">
        <strong>${{esc(title)}}</strong>
        ${{meta ? `<span class="muted">${{esc(meta)}}</span>` : ''}}
      </div>
      ${{body ? `<div class="muted">${{esc(body)}}</div>` : ''}}
    </div>
  `;
}}

function activateLinkedItems() {{
  document.querySelectorAll('[data-node-id]').forEach((element) => {{
    element.classList.toggle('active', element.dataset.nodeId === selectedNodeId);
    element.onclick = () => selectNode(element.dataset.nodeId, element.dataset.graph || null);
  }});
}}

function indexRows() {{
  const rows = [];
  const snapshot = DATA.snapshot || {{}};
  const pushRow = (row) => rows.push({{
    scope: row.scope,
    title: row.title || row.nodeId || row.scope,
    meta: row.meta || '',
    body: row.body || '',
    nodeId: row.nodeId || '',
    ts: row.ts || 0,
    severity: row.severity || '',
    status: row.status || '',
    rank: row.rank || 0,
  }});
  (DATA.review_queue || []).forEach((item) => {{
    const queueKey = item.queue_key || item.review_key || item.event_key || item.title || '';
    pushRow({{
      scope: 'review',
      title: item.title || queueKey,
      meta: `${{item.severity || 'normal'}} · ${{item.review_kind || item.queue_kind || 'review'}}`,
      body: item.body_markdown || '',
      nodeId: `review:${{queueKey}}`,
      ts: parseTime(item.created_at_utc),
      severity: item.severity,
      status: item.review_kind,
      rank: 90,
    }});
  }});
  ((snapshot.active_cases || []).slice(0, 12)).forEach((row) => {{
    pushRow({{
      scope: 'case',
      title: row.title || row.case_key || 'case',
      meta: `${{row.status || 'open'}} · ${{row.case_kind || 'case'}}`,
      body: row.summary || row.case_thesis || '',
      nodeId: `case:${{row.case_key}}`,
      ts: parseTime(row.updated_at_utc || row.created_at_utc),
      status: row.status,
      rank: 80,
    }});
  }});
  ((snapshot.active_hypotheses || []).slice(0, 12)).forEach((row) => {{
    pushRow({{
      scope: 'hypothesis',
      title: row.title || row.hypothesis_key || 'hypothesis',
      meta: row.status || 'hypothesis',
      body: row.summary || '',
      nodeId: `hypothesis:${{row.hypothesis_key}}`,
      ts: parseTime(row.updated_at_utc || row.created_at_utc),
      status: row.status,
      rank: 70,
    }});
  }});
  ((snapshot.recent_proposals || []).slice(0, 16)).forEach((row) => {{
    pushRow({{
      scope: 'proposal',
      title: `${{row.action || 'proposal'}} ${{row.expression || ''}}`.trim(),
      meta: `${{row.latest_outcome_status || 'open'}} · conf=${{row.confidence ?? 'n/a'}}`,
      body: row.thesis || row.evaluation_mode || '',
      nodeId: `proposal:${{row.proposal_key}}`,
      ts: parseTime(row.created_at_utc),
      status: row.latest_outcome_status,
      rank: 75,
    }});
  }});
  ((snapshot.recent_deployment_decisions || []).slice(0, 12)).forEach((row) => {{
    pushRow({{
      scope: 'decision',
      title: row.decision_kind || row.decision_key || 'decision',
      meta: row.sleeve_id || '',
      body: row.summary || row.source_case_key || '',
      nodeId: `decision:${{row.decision_key}}`,
      ts: parseTime(row.created_at_utc),
      status: row.decision_kind,
      rank: 72,
    }});
  }});
  [
    ['report', snapshot.recent_case_reports || [], 'case'],
    ['report', snapshot.recent_process_reports || [], 'process'],
    ['report', snapshot.recent_analysis_reports || [], 'analysis'],
    ['report', snapshot.recent_frontier_reports || [], 'frontier'],
  ].forEach(([scope, items, kind]) => {{
    items.slice(0, 8).forEach((row) => {{
      const reportKey = row.run_id || row.case_key || row.created_at_utc || kind;
      pushRow({{
        scope,
        title: row.title || `${{kind}} report`,
        meta: `${{kind}} · ${{row.created_at_utc || ''}}`,
        body: row.summary || '',
        nodeId: `report:${{kind}}:${{reportKey}}`,
        ts: parseTime(row.created_at_utc),
        status: kind,
        rank: 60,
      }});
    }});
  }});
  (DATA.services.services || []).forEach((row) => {{
    pushRow({{
      scope: 'runtime',
      title: row.name,
      meta: ((row.service_runtime || {{}}).active === true) ? 'active' : (row.ok ? 'ready' : 'issue'),
      body: ((row.health || {{}}).current_stage) || ((row.health || {{}}).status) || row.issue || '',
      nodeId: `service:${{row.name}}`,
      status: ((row.service_runtime || {{}}).active === true) ? 'active' : (row.ok ? 'ready' : 'issue'),
      rank: 65,
    }});
  }});
  (DATA.doctor.data_source_probes || []).forEach((row) => {{
    pushRow({{
      scope: 'datasource',
      title: row.name,
      meta: row.ok ? 'ok' : 'issue',
      body: row.issue || 'reachable',
      nodeId: `datasource:${{row.name}}`,
      status: row.ok ? 'ok' : 'issue',
      rank: 55,
    }});
  }});
  (DATA.runtime.profiles || []).forEach((row) => {{
    pushRow({{
      scope: 'runtime',
      title: row.profile_name,
      meta: row.ok ? 'ok' : 'issue',
      body: `${{row.backend}} / ${{row.provider_mode}} / ${{row.model || 'default'}}`,
      nodeId: `runtime:${{row.profile_name}}`,
      status: row.ok ? 'ok' : 'issue',
      rank: 50,
    }});
  }});
  pushRow({{
    scope: 'truth',
    title: 'Truth scorecard',
    meta: `open=${{(snapshot.truth_scorecard || {{}}).open_count ?? 0}} · acc=${{(snapshot.truth_scorecard || {{}}).overall?.accuracy ?? 'n/a'}}`,
    body: 'forecast contracts, chief accuracy, abstention precision, skeptic rescue, proposal outcomes',
    nodeId: 'truth:scorecard',
    status: 'ready',
    rank: 58,
  }});
  return rows;
}}

const INDEX_ROWS = indexRows();

function searchScore(row, tokens) {{
  if (!tokens.length) return row.rank || 0;
  const hay = `${{row.scope}} ${{row.title}} ${{row.meta}} ${{row.body}}`.toLowerCase();
  const title = String(row.title || '').toLowerCase();
  const meta = String(row.meta || '').toLowerCase();
  let score = 0;
  tokens.forEach((token) => {{
    if (hay.includes(token)) score += 1;
    if (title.includes(token)) score += 2;
    if (meta.includes(token)) score += 1;
  }});
  return score;
}}

function renderIndex() {{
  const query = document.getElementById('index-query').value.trim().toLowerCase();
  const tokens = query ? query.split(/\\s+/).filter(Boolean) : [];
  const scope = document.getElementById('index-scope').value;
  const sortMode = document.getElementById('index-sort').value;
  let rows = INDEX_ROWS
    .map((row) => ({{ ...row, score: searchScore(row, tokens) }}))
    .filter((row) => (scope === 'all' ? true : row.scope === scope))
    .filter((row) => (!tokens.length ? true : row.score > 0));
  rows.sort((left, right) => {{
    if (sortMode === 'newest') {{
      return (right.ts - left.ts) || (right.rank - left.rank) || left.title.localeCompare(right.title);
    }}
    if (sortMode === 'severity') {{
      return (severityRank(right.severity) - severityRank(left.severity)) || (right.ts - left.ts) || left.title.localeCompare(right.title);
    }}
    if (sortMode === 'status') {{
      return (statusRank(right.status) - statusRank(left.status)) || (right.ts - left.ts) || left.title.localeCompare(right.title);
    }}
    return (right.score - left.score) || (right.rank - left.rank) || (right.ts - left.ts) || left.title.localeCompare(right.title);
  }});
  const root = document.getElementById('index-results');
  if (!rows.length) {{
    root.innerHTML = '<p class="muted">No matching operator items.</p>';
    return;
  }}
  root.innerHTML = rows.slice(0, 20).map((row) => listItem({{
    title: row.title,
    meta: `${{row.scope}}${{row.meta ? ` · ${{row.meta}}` : ''}}`,
    body: row.body,
    nodeId: row.nodeId,
  }})).join('');
  activateLinkedItems();
}}

function renderReviewQueue() {{
  const root = document.getElementById('review-list');
  const items = [...(DATA.review_queue || [])].sort((left, right) => {{
    return (severityRank(right.severity) - severityRank(left.severity)) || (parseTime(right.created_at_utc) - parseTime(left.created_at_utc));
  }});
  if (!items.length) {{
    root.innerHTML = '<p class="muted">No operator reviews queued.</p>';
    return;
  }}
  root.innerHTML = items.map((item) => {{
    const queueKey = item.queue_key || item.review_key || item.event_key || item.title || '';
    return listItem({{
      title: item.title || queueKey,
      meta: `${{item.severity || 'normal'}} · ${{item.review_kind || item.queue_kind || 'review'}}`,
      body: item.body_markdown || item.created_at_utc || '',
      nodeId: `review:${{queueKey}}`,
    }});
  }}).join('');
}}

function renderRunFlow() {{
  const root = document.getElementById('run-flow');
  const item = DATA.latest_run_causality || {{}};
  if (!item.run_id) {{
    root.innerHTML = '<p class="muted">No run flow available yet.</p>';
    return;
  }}
  root.innerHTML = `
    <div class="key-value">
      <div class="key">Run</div><div>${{fmt(item.run_id)}}</div>
      <div class="key">Trigger</div><div>${{fmt(item.trigger_classification)}}</div>
      <div class="key">Summary</div><div>${{fmt(item.summary)}}</div>
      <div class="key">Cases</div><div>${{fmt(item.case_count)}}</div>
      <div class="key">Roles</div><div>${{fmt(item.role_count)}}</div>
      <div class="key">Retrievals</div><div>${{fmt(item.memory_retrieval_count)}}</div>
      <div class="key">Decisions</div><div>${{fmt(item.deployment_decision_count)}}</div>
    </div>
    <div class="list" style="margin-top:10px;">
      ${{(item.events || []).slice(0, 4).map((row) => listItem({{ title: row.title || row.event_type || 'event', meta: row.event_type || '', body: row.created_at_utc || '' }})).join('') || '<p class="muted">No wake events recorded.</p>'}}
    </div>
  `;
}}

function renderStances() {{
  const proposals = [...((DATA.snapshot || {{}}).recent_proposals || [])].sort((left, right) => {{
    return (statusRank(right.latest_outcome_status) - statusRank(left.latest_outcome_status)) || ((Number(right.confidence) || 0) - (Number(left.confidence) || 0)) || (parseTime(right.created_at_utc) - parseTime(left.created_at_utc));
  }});
  const decisions = [...((DATA.snapshot || {{}}).recent_deployment_decisions || [])].sort((left, right) => {{
    return parseTime(right.created_at_utc) - parseTime(left.created_at_utc);
  }});
  const root = document.getElementById('stance-list');
  const items = [];
  proposals.slice(0, 8).forEach((row) => {{
    items.push(listItem({{
      title: `${{row.action || 'proposal'}} ${{row.expression || ''}}`.trim(),
      meta: `${{row.latest_outcome_status || 'open'}} · conf=${{row.confidence ?? 'n/a'}}`,
      body: row.thesis || row.evaluation_mode || '',
      nodeId: `proposal:${{row.proposal_key}}`,
    }}));
  }});
  decisions.slice(0, 6).forEach((row) => {{
    items.push(listItem({{
      title: row.decision_kind || row.decision_key || 'decision',
      meta: row.sleeve_id || '',
      body: row.summary || row.source_case_key || '',
      nodeId: `decision:${{row.decision_key}}`,
    }}));
  }});
  root.innerHTML = items.join('') || '<p class="muted">No active proposals or decisions.</p>';
}}

function renderReports() {{
  const root = document.getElementById('report-list');
  const sources = [
    ['case', [...((DATA.snapshot || {{}}).recent_case_reports || [])].sort((left, right) => parseTime(right.created_at_utc) - parseTime(left.created_at_utc))],
    ['process', [...((DATA.snapshot || {{}}).recent_process_reports || [])].sort((left, right) => parseTime(right.created_at_utc) - parseTime(left.created_at_utc))],
    ['analysis', [...((DATA.snapshot || {{}}).recent_analysis_reports || [])].sort((left, right) => parseTime(right.created_at_utc) - parseTime(left.created_at_utc))],
    ['frontier', [...((DATA.snapshot || {{}}).recent_frontier_reports || [])].sort((left, right) => parseTime(right.created_at_utc) - parseTime(left.created_at_utc))],
  ];
  const rows = [];
  sources.forEach(([kind, items]) => {{
    items.slice(0, 4).forEach((row) => {{
      const reportKey = row.run_id || row.case_key || row.created_at_utc || kind;
      rows.push(listItem({{
        title: row.title || `${{kind}} report`,
        meta: `${{kind}} · ${{row.created_at_utc || ''}}`,
        body: row.summary || '',
        nodeId: `report:${{kind}}:${{reportKey}}`,
      }}));
    }});
  }});
  root.innerHTML = rows.join('') || '<p class="muted">No published reports yet.</p>';
}}

function renderRuntimeHealth() {{
  const root = document.getElementById('runtime-health');
  const services = [...(DATA.services.services || [])].sort((left, right) => {{
    return statusRank(((right.service_runtime || {{}}).active === true) ? 'active' : (right.ok ? 'ready' : 'issue')) - statusRank(((left.service_runtime || {{}}).active === true) ? 'active' : (left.ok ? 'ready' : 'issue'));
  }});
  const dataSources = [...(DATA.doctor.data_source_probes || [])].sort((left, right) => {{
    return statusRank(right.ok ? 'ok' : 'issue') - statusRank(left.ok ? 'ok' : 'issue');
  }});
  const profiles = [...(DATA.runtime.profiles || [])].sort((left, right) => {{
    return statusRank(right.ok ? 'ok' : 'issue') - statusRank(left.ok ? 'ok' : 'issue');
  }});
  const routing = (DATA.model_routing || []).slice(0, 10);
  root.innerHTML = `
    <div class="list">
      ${{services.map((row) => listItem({{
        title: row.name,
        meta: ((row.service_runtime || {{}}).active === true) ? 'active' : (row.ok ? 'ready' : 'issue'),
        body: ((row.health || {{}}).current_stage) || ((row.health || {{}}).status) || row.issue || '',
        nodeId: `service:${{row.name}}`,
      }})).join('')}}
      ${{dataSources.map((row) => listItem({{
        title: row.name,
        meta: row.ok ? 'ok' : 'issue',
        body: row.issue || 'reachable',
        nodeId: `datasource:${{row.name}}`,
      }})).join('')}}
      ${{profiles.map((row) => listItem({{
        title: row.profile_name,
        meta: row.ok ? 'ok' : 'issue',
        body: `${{row.backend}} / ${{row.provider_mode}} / ${{row.model || 'default'}}`,
        nodeId: `runtime:${{row.profile_name}}`,
      }})).join('')}}
    </div>
    <div style="margin-top:12px;">
      <table>
        <thead><tr><th>Role</th><th>Profile</th><th>Model</th></tr></thead>
        <tbody>${{routing.map((row) => `<tr><td>${{fmt(row.role_name)}}</td><td>${{fmt(row.profile_name)}}</td><td>${{fmt(row.model)}}</td></tr>`).join('') || '<tr><td colspan="3">No routing rows.</td></tr>'}}</tbody>
      </table>
    </div>
  `;
}}

function renderTruthPanel() {{
  const root = document.getElementById('truth-panel');
  const scorecard = (DATA.snapshot || {{}}).truth_scorecard || {{}};
  const proposalScorecard = (DATA.snapshot || {{}}).proposal_scorecard || {{}};
  const weakRegimes = ((scorecard.watchlist || {{}}).weak_regimes || []).slice(0, 4);
  const weakTriggers = ((scorecard.watchlist || {{}}).weak_triggers || []).slice(0, 4);
  root.innerHTML = `
    <div class="key-value">
      <div class="key">Contracts</div><div>${{fmt(scorecard.contract_count)}}</div>
      <div class="key">Open</div><div>${{fmt(scorecard.open_count)}}</div>
      <div class="key">Overall Accuracy</div><div>${{fmt((scorecard.overall || {{}}).accuracy)}}</div>
      <div class="key">Chief Accuracy</div><div>${{fmt((scorecard.chief_accuracy || {{}}).accuracy)}}</div>
      <div class="key">Abstention Precision</div><div>${{fmt((scorecard.abstention_precision || {{}}).accuracy)}}</div>
      <div class="key">Skeptic Rescue</div><div>${{fmt((scorecard.skeptic_rescue || {{}}).rescue_rate)}}</div>
      <div class="key">Settled Outcomes</div><div>${{fmt(proposalScorecard.settled_outcome_count)}}</div>
      <div class="key">Proposal Count</div><div>${{fmt(proposalScorecard.proposal_count)}}</div>
    </div>
    <div style="margin-top:10px;" class="list">
      ${{weakRegimes.map((row) => listItem({{ title: row.regime_label || 'weak regime', meta: `acc=${{row.accuracy ?? 'n/a'}}`, body: `scorable=${{row.scorable_count || 0}}`, nodeId: 'truth:scorecard' }})).join('')}}
      ${{weakTriggers.map((row) => listItem({{ title: row.trigger_classification || 'weak trigger', meta: `acc=${{row.accuracy ?? 'n/a'}}`, body: `scorable=${{row.scorable_count || 0}}`, nodeId: 'truth:scorecard' }})).join('')}}
    </div>
    <div style="margin-top:12px;">
      <table>
        <thead><tr><th>Horizon</th><th>Settled</th><th>Hit Rate</th><th>Avg Signed Return</th></tr></thead>
        <tbody>${{((proposalScorecard.by_horizon || [])).map((row) => `<tr><td>${{fmt(row.horizon_hours)}}h</td><td>${{fmt(row.settled_count)}}</td><td>${{fmt(row.hit_rate)}}</td><td>${{fmt(row.avg_signed_return_bps)}}</td></tr>`).join('') || '<tr><td colspan="4">No settled proposal outcomes yet.</td></tr>'}}</tbody>
      </table>
    </div>
  `;
}}

function graphColor(kind) {{
  return {{
    root:'#000000',
    service:'#406fb3',
    runtime:'#5b5bb8',
    datasource:'#3d8a63',
    run:'#9a6a1a',
    case:'#8a5a9d',
    role:'#458252',
    job:'#a16039',
    review:'#a54b4b',
    hypothesis:'#3f7899',
    proposal:'#9b5275',
    sleeve:'#87761e',
    decision:'#99606e',
    report:'#666666',
    truth:'#2f7f79',
  }}[kind] || '#666666';
}}

function connectionLabels(graph, nodeId) {{
  const nodeMap = Object.fromEntries((graph.nodes || []).map((node) => [node.id, node]));
  const labels = [];
  (graph.edges || []).forEach((edge) => {{
    if (edge.from !== nodeId && edge.to !== nodeId) return;
    const other = edge.from === nodeId ? nodeMap[edge.to] : nodeMap[edge.from];
    if (!other) return;
    labels.push({{ id: other.id, label: other.label || other.id }});
  }});
  return labels.slice(0, 10);
}}

function renderSelection() {{
  const root = document.getElementById('selection-body');
  const node = selectedNodeId ? NODE_INDEX[selectedNodeId] : null;
  if (!node) {{
    root.innerHTML = '<p class="muted">Select a node from the graph or the operator lists.</p>';
    return;
  }}
  const graph = GRAPHS[GRAPH_INDEX[node.id]] || {{ nodes: [], edges: [] }};
  const metrics = Object.entries(node.metrics || {{}}).map(([key, value]) => `<div class="key">${{esc(key)}}</div><div>${{fmt(value)}}</div>`).join('');
  const links = connectionLabels(graph, node.id).map((row) => `<span class="linked-item" data-node-id="${{esc(row.id)}}" data-graph="${{esc(GRAPH_INDEX[row.id] || '')}}">${{esc(row.label)}}</span>`).join('');
  root.innerHTML = `
    <h3>${{esc(node.label || node.id)}}</h3>
    <div class="muted">${{esc(node.kind)}}${{node.status ? ` · ${{esc(node.status)}}` : ''}}</div>
    <p class="selection-summary muted">${{fmt(node.summary)}}</p>
    <div class="key-value" style="margin-top:8px;">
      <div class="key">Graph</div><div>${{esc(GRAPH_LABELS[GRAPH_INDEX[node.id]] || GRAPH_INDEX[node.id] || '')}}</div>
      <div class="key">Node Id</div><div>${{esc(node.id)}}</div>
      ${{metrics}}
    </div>
    <div style="margin-top:8px;">
      <div class="muted" style="margin-bottom:6px;">Linked</div>
      <div class="linked-list">${{links || '<span class="muted">No direct links.</span>'}}</div>
    </div>
    <details style="margin-top:8px;">
      <summary>Raw Detail</summary>
      <pre style="margin-top:8px;">${{esc(JSON.stringify(node.detail || {{}}, null, 2))}}</pre>
    </details>
  `;
  document.querySelectorAll('.linked-item').forEach((element) => {{
    element.onclick = () => selectNode(element.dataset.nodeId, element.dataset.graph || null);
  }});
}}

function persistSectionState() {{
  try {{
    window.localStorage.setItem(SECTION_STORAGE_KEY, JSON.stringify(SECTION_STATE));
  }} catch (_error) {{
  }}
}}

function applySectionState() {{
  document.querySelectorAll('[data-section]').forEach((card) => {{
    const key = card.dataset.section;
    const expanded = SECTION_STATE[key] !== false;
    const toggle = card.querySelector('[data-section-toggle]');
    const body = card.querySelector('[data-section-body]');
    card.classList.toggle('collapsed', !expanded);
    if (toggle) {{
      toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      const mark = toggle.querySelector('.card-toggle-mark');
      if (mark) mark.textContent = expanded ? '[-]' : '[+]';
    }}
    if (body) body.hidden = !expanded;
  }});
}}

function bindSectionToggles() {{
  document.querySelectorAll('[data-section-toggle]').forEach((button) => {{
    button.addEventListener('click', () => {{
      const key = button.dataset.sectionToggle;
      SECTION_STATE[key] = !(SECTION_STATE[key] !== false);
      persistSectionState();
      applySectionState();
    }});
  }});
}}

function updateHover(node) {{
  const root = document.getElementById('graph-hover');
  if (!node) {{
    root.innerHTML = '<div class="muted">Hover a node for context. Click to pin selection.</div>';
    return;
  }}
  root.innerHTML = `
    <strong>${{esc(node.label || node.id)}}</strong>
    <div class="muted" style="margin-top:4px;">${{esc(node.kind)}}${{node.status ? ` · ${{esc(node.status)}}` : ''}}</div>
    <div style="margin-top:8px;" class="muted">${{fmt(node.summary)}}</div>
  `;
}}

function selectNode(nodeId, graphName = null) {{
  if (!nodeId || !NODE_INDEX[nodeId]) return;
  selectedNodeId = nodeId;
  const targetGraph = graphName || GRAPH_INDEX[nodeId] || currentGraph;
  if (targetGraph !== currentGraph) {{
    currentGraph = targetGraph;
    renderGraph(currentGraph);
  }} else {{
    renderGraph(currentGraph);
  }}
  renderSelection();
  activateLinkedItems();
}}

function resolveLayout(name) {{
  if (LAYOUT_CACHE[name]) return LAYOUT_CACHE[name];
  const graph = GRAPHS[name] || {{ nodes: [], edges: [] }};
  const labelMetrics = (node) => {{
    const text = String(node.label || node.id);
    return Math.max(30, Math.min(260, text.length * 6.2));
  }};
  const labelBox = (node) => {{
    const width = labelMetrics(node);
    const anchor = node.x >= (CANVAS_WIDTH / 2) ? 'start' : 'end';
    const left = anchor === 'start' ? node.x + 12 : node.x - 12 - width;
    const right = anchor === 'start' ? node.x + 12 + width : node.x - 12;
    return {{
      left,
      right,
      top: node.y - 8,
      bottom: node.y + 6,
    }};
  }};
  const nodes = (graph.nodes || []).map((node) => ({{
    ...node,
    x: Number(node.x || CANVAS_WIDTH / 2),
    y: Number(node.y || CANVAS_HEIGHT / 2),
    anchorX: Number(node.x || CANVAS_WIDTH / 2),
    anchorY: Number(node.y || CANVAS_HEIGHT / 2),
    vx: 0,
    vy: 0,
  }}));
  const nodeMap = Object.fromEntries(nodes.map((node) => [node.id, node]));
  for (let step = 0; step < 220; step += 1) {{
    nodes.forEach((node) => {{
      const rootBias = node.kind === 'root' ? 0.32 : 0.042;
      node.fx = (node.anchorX - node.x) * rootBias;
      node.fy = (node.anchorY - node.y) * rootBias;
    }});
    for (let leftIndex = 0; leftIndex < nodes.length; leftIndex += 1) {{
      for (let rightIndex = leftIndex + 1; rightIndex < nodes.length; rightIndex += 1) {{
        const left = nodes[leftIndex];
        const right = nodes[rightIndex];
        let dx = right.x - left.x;
        let dy = right.y - left.y;
        let dist2 = (dx * dx) + (dy * dy);
        if (dist2 < 1) {{
          dx = 1;
          dy = 1;
          dist2 = 2;
        }}
        const dist = Math.sqrt(dist2);
        const force = 6200 / dist2;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        left.fx -= fx;
        left.fy -= fy;
        right.fx += fx;
        right.fy += fy;
        const leftBox = labelBox(left);
        const rightBox = labelBox(right);
        const overlapX = Math.min(leftBox.right, rightBox.right) - Math.max(leftBox.left, rightBox.left);
        const overlapY = Math.min(leftBox.bottom, rightBox.bottom) - Math.max(leftBox.top, rightBox.top);
        if (overlapX > -8 && overlapY > -8) {{
          const labelPush = (Math.max(overlapX, 0) * 0.06) + (Math.max(overlapY, 0) * 0.18) + 0.8;
          const lx = (dx / dist) * labelPush;
          const ly = (dy / dist) * labelPush;
          left.fx -= lx;
          left.fy -= ly;
          right.fx += lx;
          right.fy += ly;
        }}
      }}
    }}
    (graph.edges || []).forEach((edge) => {{
      const from = nodeMap[edge.from];
      const to = nodeMap[edge.to];
      if (!from || !to) return;
      let dx = to.x - from.x;
      let dy = to.y - from.y;
      let dist = Math.sqrt((dx * dx) + (dy * dy));
      if (dist < 1) {{
        dx = 1;
        dy = 1;
        dist = Math.sqrt(2);
      }}
      const ringGap = Math.abs((Number(to.ring) || 1) - (Number(from.ring) || 1));
      const target = 104 + (ringGap * 52);
      const spring = (dist - target) * 0.0052;
      const fx = (dx / dist) * spring;
      const fy = (dy / dist) * spring;
      from.fx += fx;
      from.fy += fy;
      to.fx -= fx;
      to.fy -= fy;
    }});
    nodes.forEach((node) => {{
      if (node.kind === 'root') {{
        node.x = node.anchorX;
        node.y = node.anchorY;
        node.vx = 0;
        node.vy = 0;
        return;
      }}
      node.vx = (node.vx + node.fx) * 0.82;
      node.vy = (node.vy + node.fy) * 0.82;
      node.x = Math.max(120, Math.min(CANVAS_WIDTH - 120, node.x + node.vx));
      node.y = Math.max(28, Math.min(CANVAS_HEIGHT - 28, node.y + node.vy));
    }});
  }}
  LAYOUT_CACHE[name] = {{ nodes, edges: graph.edges || [] }};
  return LAYOUT_CACHE[name];
}}

function graphPoint(event) {{
  const svg = document.getElementById('graph-canvas');
  const rect = svg.getBoundingClientRect();
  return {{
    x: ((event.clientX - rect.left) / rect.width) * CANVAS_WIDTH,
    y: ((event.clientY - rect.top) / rect.height) * CANVAS_HEIGHT,
  }};
}}

function applyGraphTransform(name) {{
  const scene = document.getElementById('graph-scene');
  if (!scene) return;
  const view = VIEW_STATE[name];
  scene.setAttribute('transform', `translate(${{view.tx}} ${{view.ty}}) scale(${{view.scale}})`);
}}

function resetGraphView(name) {{
  VIEW_STATE[name] = {{ scale: 1, tx: 0, ty: 0 }};
  applyGraphTransform(name);
}}

function bindGraphInteractions() {{
  const svg = document.getElementById('graph-canvas');
  if (svg.dataset.bound === '1') return;
  svg.dataset.bound = '1';
  svg.addEventListener('wheel', (event) => {{
    event.preventDefault();
    const point = graphPoint(event);
    const view = VIEW_STATE[currentGraph];
    const nextScale = Math.max(0.65, Math.min(2.8, view.scale * (event.deltaY < 0 ? 1.1 : 0.9)));
    const worldX = (point.x - view.tx) / view.scale;
    const worldY = (point.y - view.ty) / view.scale;
    view.tx = point.x - (worldX * nextScale);
    view.ty = point.y - (worldY * nextScale);
    view.scale = nextScale;
    applyGraphTransform(currentGraph);
  }}, {{ passive: false }});
  svg.addEventListener('mousedown', (event) => {{
    if (event.button !== 0) return;
    dragState = {{
      clientX: event.clientX,
      clientY: event.clientY,
      tx: VIEW_STATE[currentGraph].tx,
      ty: VIEW_STATE[currentGraph].ty,
      width: svg.getBoundingClientRect().width,
      height: svg.getBoundingClientRect().height,
    }};
    svg.classList.add('dragging');
  }});
  window.addEventListener('mousemove', (event) => {{
    if (!dragState) return;
    const view = VIEW_STATE[currentGraph];
    view.tx = dragState.tx + (((event.clientX - dragState.clientX) / dragState.width) * CANVAS_WIDTH);
    view.ty = dragState.ty + (((event.clientY - dragState.clientY) / dragState.height) * CANVAS_HEIGHT);
    applyGraphTransform(currentGraph);
  }});
  window.addEventListener('mouseup', () => {{
    dragState = null;
    svg.classList.remove('dragging');
  }});
  svg.addEventListener('mouseleave', () => updateHover(null));
  svg.addEventListener('dblclick', () => resetGraphView(currentGraph));
}}

function labelEntries(nodes) {{
  return nodes
    .map((node) => {{
      const text = String(node.label || node.id).slice(0, 40);
      const anchor = node.x >= (CANVAS_WIDTH / 2) ? 'start' : 'end';
      return {{
        node,
        anchor,
        text,
        x: node.x + (anchor === 'start' ? 12 : -12),
        y: node.y + 3,
      }};
    }})
    .sort((left, right) => {{
      return (left.node.id === selectedNodeId ? -1 : 0) - (right.node.id === selectedNodeId ? -1 : 0)
        || (statusRank(right.node.status) - statusRank(left.node.status))
        || (left.y - right.y);
    }});
}}

function renderGraph(name) {{
  currentGraph = name;
  document.getElementById('graph-title').textContent = GRAPH_LABELS[name] || name;
  document.querySelectorAll('[data-graph]').forEach((item) => item.classList.toggle('active', item.dataset.graph === name));
  const layout = resolveLayout(name);
  const svg = document.getElementById('graph-canvas');
  svg.innerHTML = '';
  const scene = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  scene.setAttribute('id', 'graph-scene');
  svg.appendChild(scene);
  const nodeMap = Object.fromEntries((layout.nodes || []).map((node) => [node.id, node]));
  const related = new Set();
  if (selectedNodeId) {{
    (layout.edges || []).forEach((edge) => {{
      if (edge.from === selectedNodeId || edge.to === selectedNodeId) {{
        related.add(edge.from);
        related.add(edge.to);
      }}
    }});
  }}
  const edgeLayer = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  edgeLayer.setAttribute('fill', 'none');
  (layout.edges || []).forEach((edge) => {{
    const from = nodeMap[edge.from];
    const to = nodeMap[edge.to];
    if (!from || !to) return;
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('x1', from.x);
    line.setAttribute('y1', from.y);
    line.setAttribute('x2', to.x);
    line.setAttribute('y2', to.y);
    const selected = selectedNodeId && (edge.from === selectedNodeId || edge.to === selectedNodeId);
    line.setAttribute('stroke', selected ? '#000000' : '#b8b8b8');
    line.setAttribute('stroke-width', selected ? '1.2' : '0.8');
    line.setAttribute('opacity', selectedNodeId ? (selected ? '1' : '0.55') : '0.8');
    edgeLayer.appendChild(line);
  }});
  scene.appendChild(edgeLayer);
  const nodeLayer = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  (layout.nodes || []).forEach((node) => {{
    const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    g.style.cursor = 'pointer';
    const highlight = node.id === selectedNodeId;
    const adjacent = related.has(node.id);
    const color = graphColor(node.kind);
    const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    circle.setAttribute('cx', node.x);
    circle.setAttribute('cy', node.y);
    circle.setAttribute('r', node.kind === 'root' ? '6' : (highlight ? '5' : (adjacent ? '4' : '3')));
    circle.setAttribute('fill', node.kind === 'root' ? '#000000' : ((highlight || statusRank(node.status) >= 5) ? color : '#ffffff'));
    circle.setAttribute('stroke', color);
    circle.setAttribute('stroke-width', highlight ? '1.6' : '1');
    circle.setAttribute('opacity', selectedNodeId ? ((highlight || adjacent) ? '1' : '0.7') : '1');
    const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
    title.textContent = `${{node.label || node.id}} · ${{node.summary || node.kind}}`;
    g.appendChild(circle);
    g.appendChild(title);
    g.addEventListener('mouseenter', () => updateHover(node));
    g.addEventListener('click', () => selectNode(node.id, name));
    nodeLayer.appendChild(g);
  }});
  scene.appendChild(nodeLayer);
  const labelLayer = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  labelEntries(layout.nodes || []).forEach((entry) => {{
    const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    label.setAttribute('x', entry.x);
    label.setAttribute('y', entry.y);
    label.setAttribute('text-anchor', entry.anchor);
    label.setAttribute('fill', '#000000');
    label.setAttribute('font-size', '10');
    label.setAttribute('font-family', 'Monaco, Menlo, monospace');
    label.setAttribute('paint-order', 'stroke');
    label.setAttribute('stroke', '#ffffff');
    label.setAttribute('stroke-width', '3');
    label.setAttribute('opacity', entry.node.id === selectedNodeId ? '1' : (related.has(entry.node.id) ? '0.96' : '0.88'));
    label.textContent = entry.text;
    labelLayer.appendChild(label);
  }});
  scene.appendChild(labelLayer);
  bindGraphInteractions();
  applyGraphTransform(name);
}}

document.querySelectorAll('[data-graph]').forEach((button) => {{
  button.addEventListener('click', () => {{
    renderGraph(button.dataset.graph);
  }});
}});
document.getElementById('graph-reset').addEventListener('click', () => resetGraphView(currentGraph));
document.getElementById('index-query').addEventListener('input', renderIndex);
document.getElementById('index-scope').addEventListener('change', renderIndex);
document.getElementById('index-sort').addEventListener('change', renderIndex);

renderSummary();
renderIndex();
renderReviewQueue();
renderRunFlow();
renderStances();
renderReports();
renderRuntimeHealth();
renderTruthPanel();
renderGraph(currentGraph);
renderSelection();
activateLinkedItems();
bindSectionToggles();
applySectionState();
</script>
"""
    return _html_shell("Confinia Control Plane", body)


def publish_control_plane(*, site_root: Path, payload: Dict[str, Any]) -> Dict[str, str]:
    control_root = ensure_dir(site_root / "control")
    runtime_graph_path = control_root / "runtime_graph.json"
    institution_graph_path = control_root / "institution_graph.json"
    manifest_path = control_root / "control_manifest.json"
    html_path = control_root / "index.html"
    write_json(runtime_graph_path, payload.get("graphs", {}).get("runtime") or {})
    write_json(institution_graph_path, payload.get("graphs", {}).get("institution") or {})
    write_json(manifest_path, payload)
    write_text(html_path, render_control_plane_html(payload))
    return {
        "control_index": html_path.relative_to(site_root).as_posix(),
        "control_manifest": manifest_path.relative_to(site_root).as_posix(),
        "runtime_graph": runtime_graph_path.relative_to(site_root).as_posix(),
        "institution_graph": institution_graph_path.relative_to(site_root).as_posix(),
    }


def open_control_plane(path: Path) -> None:
    webbrowser.open(path.resolve().as_uri())
