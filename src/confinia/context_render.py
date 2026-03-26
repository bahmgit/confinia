from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Sequence

from .context_families import derive_context_family_summaries, is_family_node, select_graph_nodes
from .util import excerpt


def _node_summary(node: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "node_key": node.get("node_key"),
        "kind": node.get("kind"),
        "title": node.get("title"),
        "abstract_markdown": node.get("abstract_markdown"),
        "scope_kind": node.get("scope_kind"),
        "scope_key": node.get("scope_key"),
        "status": node.get("status"),
        "importance": node.get("importance"),
        "hotness": node.get("hotness"),
        "updated_at_utc": node.get("updated_at_utc"),
    }


def build_context_views(
    nodes: Sequence[Dict[str, Any]],
    *,
    edges: Sequence[Dict[str, Any]] | None = None,
    limit_per_view: int = 3,
) -> Dict[str, Any]:
    regular_nodes = [node for node in nodes if not is_family_node(node)]
    ordered = sorted(
        list(regular_nodes),
        key=lambda item: (
            float(item.get("importance") or 0.0),
            float(item.get("hotness") or 0.0),
            str(item.get("updated_at_utc") or ""),
        ),
        reverse=True,
    )
    groups = {
        "patterns": {"pattern"},
        "failure_modes": {"failure_mode"},
        "source_notes": {"source_note"},
        "process_lessons": {"process_lesson"},
        "scenario_runs": {"scenario_run"},
        "scenario_triggers": {"scenario_trigger"},
        "analysis_reports": {"analysis_report"},
        "alpha_research": {"alpha_research_run", "alpha_lab_run"},
        "alpha_candidates": {"alpha_candidate"},
        "alpha_sleeves": {"alpha_sleeve"},
        "publications": {"frontier_publication", "process_publication"},
    }
    views: Dict[str, List[Dict[str, Any]]] = {}
    for label, kinds in groups.items():
        items = [_node_summary(node) for node in ordered if str(node.get("kind") or "") in kinds][: max(1, limit_per_view)]
        views[label] = items
    views["families"] = derive_context_family_summaries(nodes, max_families=max(1, limit_per_view))
    relation_counts: Dict[str, int] = defaultdict(int)
    for edge in edges or []:
        relation_counts[str(edge.get("relation_type") or "unknown")] += 1
    return {
        **views,
        "relation_counts": dict(sorted(relation_counts.items())),
    }


def build_context_summary_pack(
    nodes: Sequence[Dict[str, Any]],
    *,
    edges: Sequence[Dict[str, Any]] | None = None,
    limit_per_kind: int = 4,
) -> Dict[str, Any]:
    regular_nodes = [node for node in nodes if not is_family_node(node)]
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    ordered = sorted(
        list(regular_nodes),
        key=lambda item: (
            -float(item.get("importance") or 0.0),
            -float(item.get("hotness") or 0.0),
            str(item.get("updated_at_utc") or ""),
            str(item.get("node_key") or ""),
        ),
        reverse=False,
    )
    for node in ordered:
        kind = str(node.get("kind") or "unknown")
        if len(grouped[kind]) >= max(1, limit_per_kind):
            continue
        grouped[kind].append(_node_summary(node))
    featured = [_node_summary(node) for node in ordered[: max(6, limit_per_kind * 3)]]
    family_summaries = derive_context_family_summaries(nodes, max_families=max(2, limit_per_kind))
    return {
        "featured_nodes": featured,
        "by_kind": {kind: items for kind, items in sorted(grouped.items())},
        "family_summaries": family_summaries,
        "family_count": len(family_summaries),
        "edge_count": len(list(edges or [])),
        "node_count": len(list(regular_nodes)),
    }


def render_context_digest(
    *,
    nodes: Sequence[Dict[str, Any]],
    edges: Sequence[Dict[str, Any]] | None = None,
    title: str = "# Context Digest",
    limit_per_kind: int = 4,
) -> str:
    pack = build_context_summary_pack(nodes, edges=edges, limit_per_kind=limit_per_kind)
    lines = [title, ""]
    if not pack["featured_nodes"]:
        lines.append("- No context nodes yet.")
        return "\n".join(lines)
    lines.extend(
        [
            f"- Node count: {pack['node_count']}",
            f"- Edge count: {pack['edge_count']}",
            "",
            "## Families",
        ]
    )
    families = pack.get("family_summaries", []) or []
    if not families:
        lines.append("- No recurring context families yet.")
    for item in families[: max(4, limit_per_kind)]:
        lines.append(f"- [{item.get('family_kind')}] {item.get('title')}")
        lines.append(
            f"  Members: {item.get('member_count') or 0} | Representatives: "
            f"{', '.join(item.get('representative_titles', [])[:2]) or '-'}"
        )
    lines.extend(
        [
            "",
            "## Featured",
        ]
    )
    for item in pack["featured_nodes"][:8]:
        lines.append(f"- [{item.get('kind')}] {item.get('title')}")
        lines.append(f"  {excerpt(str(item.get('abstract_markdown') or ''), 220)}")
    for kind, items in pack["by_kind"].items():
        lines.extend(["", f"## {kind.replace('_', ' ').title()}"])
        for item in items:
            lines.append(f"- {item.get('title')} ({item.get('status') or 'n/a'})")
            lines.append(f"  {excerpt(str(item.get('abstract_markdown') or ''), 220)}")
    return "\n".join(lines)


def trim_context_graph(
    nodes: Sequence[Dict[str, Any]],
    edges: Sequence[Dict[str, Any]],
    *,
    node_limit: int = 24,
) -> Dict[str, Any]:
    ordered_nodes = select_graph_nodes(nodes, edges, node_limit=max(1, node_limit))
    keep = {str(node.get("node_key")) for node in ordered_nodes}
    ordered_edges = [
        edge
        for edge in edges
        if str(edge.get("src_node_key")) in keep and str(edge.get("dst_node_key")) in keep
    ]
    return {
        "nodes": ordered_nodes,
        "edges": ordered_edges,
        "summary": build_context_summary_pack(ordered_nodes, edges=ordered_edges),
        "views": build_context_views(ordered_nodes, edges=ordered_edges),
    }
