from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import re
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from .context_builders import context_edge_payload, context_node_key, context_node_payload
from .util import canonical_json, excerpt, sha256_text


FAMILY_NODE_KIND = "context_family"
FAMILY_MEMBER_EDGE = "member_of_family"
FAMILY_NEIGHBOR_EDGE = "neighbor_family"
FAMILY_SOURCE_KINDS = {
    "pattern",
    "failure_mode",
    "source_note",
    "process_lesson",
    "scenario_run",
    "scenario_trigger",
}
FAMILY_LABELS = {
    "pattern": "Pattern family",
    "failure_mode": "Failure-mode family",
    "source_note": "Source-note family",
    "process_lesson": "Process-lesson family",
    "scenario_run": "Scenario family",
    "scenario_trigger": "Trigger family",
}
_TOKEN_RE = re.compile(r"[a-z][a-z0-9_+-]{2,}")
_STOPWORDS = {
    "about",
    "above",
    "across",
    "after",
    "against",
    "all",
    "also",
    "and",
    "around",
    "before",
    "being",
    "between",
    "both",
    "could",
    "does",
    "dont",
    "during",
    "each",
    "from",
    "into",
    "itself",
    "just",
    "more",
    "most",
    "much",
    "need",
    "only",
    "other",
    "over",
    "same",
    "should",
    "still",
    "than",
    "that",
    "their",
    "them",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "under",
    "very",
    "what",
    "when",
    "where",
    "which",
    "while",
    "with",
}
_SIMILARITY_THRESHOLD = {
    "pattern": 0.18,
    "failure_mode": 0.16,
    "source_note": 0.14,
    "process_lesson": 0.14,
    "scenario_run": 0.14,
    "scenario_trigger": 0.14,
}
_MERGE_THRESHOLD = 0.3
_NEIGHBOR_THRESHOLD = 0.15


def is_family_node(node: Dict[str, Any]) -> bool:
    return str(node.get("kind") or "") == FAMILY_NODE_KIND


def family_kind_for_node(node: Dict[str, Any]) -> str | None:
    kind = str(node.get("kind") or "")
    if kind in FAMILY_SOURCE_KINDS:
        return kind
    if kind == FAMILY_NODE_KIND:
        return str((node.get("metadata") or {}).get("family_kind") or "").strip() or None
    return None


def is_family_member_edge(edge: Dict[str, Any]) -> bool:
    return str(edge.get("relation_type") or "") == FAMILY_MEMBER_EDGE


def is_family_neighbor_edge(edge: Dict[str, Any]) -> bool:
    return str(edge.get("relation_type") or "") == FAMILY_NEIGHBOR_EDGE


def _flatten_text(value: Any) -> str:
    pieces: List[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in {"sha256", "path", "member_node_keys", "representative_node_keys"}:
                continue
            pieces.append(str(key))
            nested = _flatten_text(item)
            if nested:
                pieces.append(nested)
    elif isinstance(value, (list, tuple)):
        for item in value:
            nested = _flatten_text(item)
            if nested:
                pieces.append(nested)
    elif value not in (None, ""):
        pieces.append(str(value))
    return " ".join(piece.strip() for piece in pieces if piece and str(piece).strip())


def _token_counter(text: str) -> Counter[str]:
    tokens = [
        token
        for token in _TOKEN_RE.findall(str(text or "").lower())
        if token not in _STOPWORDS and len(token) >= 3
    ]
    return Counter(tokens)


def _node_signature(node: Dict[str, Any]) -> Counter[str]:
    title = str(node.get("title") or "")
    abstract = str(node.get("abstract_markdown") or "")
    overview = _flatten_text(node.get("overview") or {})
    metadata = _flatten_text(node.get("metadata") or {})
    counter: Counter[str] = Counter()
    counter.update(_token_counter(f"{title} {title}"))
    counter.update(_token_counter(abstract))
    counter.update(_token_counter(overview))
    counter.update(_token_counter(metadata))
    return counter


def _weighted_jaccard(a: Counter[str], b: Counter[str]) -> float:
    keys = set(a) | set(b)
    if not keys:
        return 0.0
    inter = sum(min(a.get(key, 0), b.get(key, 0)) for key in keys)
    union = sum(max(a.get(key, 0), b.get(key, 0)) for key in keys)
    if union <= 0:
        return 0.0
    return float(inter) / float(union)


def _node_rank(node: Dict[str, Any]) -> Tuple[float, float, str, str]:
    importance = float(node.get("importance") or 0.0)
    hotness = float(node.get("hotness") or 0.0) + (float(node.get("touch_count") or 0) * 0.1)
    return (
        importance + hotness,
        importance,
        str(node.get("updated_at_utc") or ""),
        str(node.get("node_key") or ""),
    )


@dataclass
class _Family:
    family_kind: str
    members: List[Dict[str, Any]] = field(default_factory=list)
    signature: Counter[str] = field(default_factory=Counter)

    def add(self, node: Dict[str, Any], signature: Counter[str]) -> None:
        self.members.append(node)
        self.signature.update(signature)

    @property
    def member_count(self) -> int:
        return len(self.members)


def _family_terms(signature: Counter[str], *, limit: int = 4) -> List[str]:
    return [token for token, _ in signature.most_common(limit) if token and token not in _STOPWORDS][:limit]


def _build_families(nodes: Sequence[Dict[str, Any]]) -> List[_Family]:
    by_kind: Dict[str, List[Tuple[Dict[str, Any], Counter[str]]]] = defaultdict(list)
    for node in nodes:
        family_kind = family_kind_for_node(node)
        if family_kind not in FAMILY_SOURCE_KINDS:
            continue
        if is_family_node(node):
            continue
        signature = _node_signature(node)
        if not signature:
            continue
        by_kind[family_kind].append((node, signature))
    families: List[_Family] = []
    for family_kind, items in by_kind.items():
        threshold = _SIMILARITY_THRESHOLD.get(family_kind, 0.16)
        local: List[_Family] = []
        ordered = sorted(items, key=lambda item: _node_rank(item[0]), reverse=True)
        for node, signature in ordered:
            best_idx = -1
            best_score = 0.0
            for idx, family in enumerate(local):
                score = _weighted_jaccard(signature, family.signature)
                if score > best_score:
                    best_score = score
                    best_idx = idx
            if best_idx >= 0 and best_score >= threshold:
                local[best_idx].add(node, signature)
            else:
                family = _Family(family_kind=family_kind)
                family.add(node, signature)
                local.append(family)
        changed = True
        while changed:
            changed = False
            for idx, family in enumerate(list(local)):
                for jdx in range(idx + 1, len(local)):
                    other = local[jdx]
                    score = _weighted_jaccard(family.signature, other.signature)
                    if score < _MERGE_THRESHOLD:
                        continue
                    merged = _Family(family_kind=family_kind)
                    for member in [*family.members, *other.members]:
                        merged.add(member, _node_signature(member))
                    local[idx] = merged
                    del local[jdx]
                    changed = True
                    break
                if changed:
                    break
        families.extend(family for family in local if family.member_count >= 2)
    return families


def _family_summary_payload(node: Dict[str, Any]) -> Dict[str, Any]:
    metadata = node.get("metadata") or {}
    return {
        "node_key": node.get("node_key"),
        "title": node.get("title"),
        "abstract_markdown": node.get("abstract_markdown"),
        "family_kind": metadata.get("family_kind"),
        "member_count": metadata.get("member_count"),
        "top_terms": list(metadata.get("top_terms", []) or []),
        "representative_titles": list(metadata.get("representative_titles", []) or []),
        "importance": node.get("importance"),
        "hotness": node.get("hotness"),
        "updated_at_utc": node.get("updated_at_utc"),
    }


def derive_context_family_summaries(
    nodes: Sequence[Dict[str, Any]],
    *,
    max_families: int = 4,
) -> List[Dict[str, Any]]:
    family_nodes = [node for node in nodes if is_family_node(node)]
    if family_nodes:
        ordered = sorted(
            family_nodes,
            key=lambda node: (
                float(node.get("importance") or 0.0),
                float(node.get("hotness") or 0.0),
                str(node.get("updated_at_utc") or ""),
            ),
            reverse=True,
        )
        return [_family_summary_payload(node) for node in ordered[: max(1, max_families)]]
    families = _build_families(nodes)
    ordered = sorted(
        families,
        key=lambda family: (
            family.member_count,
            max((_node_rank(member)[0] for member in family.members), default=0.0),
            ",".join(_family_terms(family.signature, limit=3)),
        ),
        reverse=True,
    )
    summaries: List[Dict[str, Any]] = []
    for family in ordered[: max(1, max_families)]:
        reps = sorted(family.members, key=_node_rank, reverse=True)[:2]
        summaries.append(
            {
                "node_key": None,
                "title": f"{FAMILY_LABELS.get(family.family_kind, 'Context family')}: {', '.join(_family_terms(family.signature, limit=3)) or 'mixed signals'}",
                "abstract_markdown": f"{family.member_count} related {family.family_kind.replace('_', ' ')} nodes.",
                "family_kind": family.family_kind,
                "member_count": family.member_count,
                "top_terms": _family_terms(family.signature),
                "representative_titles": [str(item.get('title') or '') for item in reps if str(item.get('title') or '').strip()],
                "importance": max((_node_rank(member)[0] for member in family.members), default=0.0),
                "hotness": sum(float(member.get("hotness") or 0.0) for member in family.members) / max(1, family.member_count),
                "updated_at_utc": max((str(member.get("updated_at_utc") or "") for member in family.members), default=""),
            }
        )
    return summaries


def build_scope_context_families(
    *,
    scope_kind: str,
    scope_key: str | None,
    nodes: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    families = _build_families(nodes)
    parent_node_key = context_node_key(scope_kind, scope_key) if scope_kind in {"case", "hypothesis"} and scope_key else None
    family_nodes: List[Dict[str, Any]] = []
    family_edges: List[Dict[str, Any]] = []
    ranked_families: List[Tuple[_Family, Dict[str, Any], List[Dict[str, Any]], Counter[str]]] = []
    for family in families:
        member_keys = sorted(str(member.get("node_key") or "") for member in family.members if str(member.get("node_key") or "").strip())
        if len(member_keys) < 2:
            continue
        top_terms = _family_terms(family.signature)
        reps = sorted(
            family.members,
            key=lambda member: (_weighted_jaccard(_node_signature(member), family.signature), *_node_rank(member)),
            reverse=True,
        )[:2]
        representative_keys = [str(member.get("node_key") or "") for member in reps if str(member.get("node_key") or "").strip()]
        family_hash = sha256_text(
            canonical_json({"scope_kind": scope_kind, "scope_key": scope_key, "family_kind": family.family_kind, "members": member_keys})
        )[:12]
        title_terms = ", ".join(top_terms[:3]) or "mixed signals"
        title = f"{FAMILY_LABELS.get(family.family_kind, 'Context family')}: {title_terms}"
        abstract = (
            f"{len(member_keys)} related {family.family_kind.replace('_', ' ')} nodes. "
            f"Focus: {', '.join(top_terms[:4]) or 'mixed context'}."
        )
        if reps:
            abstract += f" Representatives: {'; '.join(str(member.get('title') or '') for member in reps if str(member.get('title') or '').strip())}."
        created_at = min((str(member.get("created_at_utc") or member.get("updated_at_utc") or "") for member in family.members), default="")
        updated_at = max((str(member.get("updated_at_utc") or "") for member in family.members), default="")
        importance = (
            sum(float(member.get("importance") or 0.0) for member in family.members) / len(family.members)
            + min(0.45, 0.08 * len(family.members))
        )
        hotness = (
            sum(float(member.get("hotness") or 0.0) for member in family.members) / len(family.members)
            + min(0.35, 0.05 * len(family.members))
        )
        node = context_node_payload(
            node_key=context_node_key(FAMILY_NODE_KIND, scope_kind, scope_key or "", family.family_kind, family_hash),
            kind=FAMILY_NODE_KIND,
            title=title,
            abstract_markdown=abstract.strip(),
            overview={
                "family_kind": family.family_kind,
                "member_count": len(member_keys),
                "top_terms": top_terms,
                "representative_titles": [str(member.get("title") or "") for member in reps if str(member.get("title") or "").strip()],
            },
            scope_kind=scope_kind,
            scope_key=scope_key,
            parent_node_key=parent_node_key,
            status="active",
            importance=importance,
            hotness=hotness,
            created_at_utc=created_at,
            updated_at_utc=updated_at,
            metadata={
                "family_kind": family.family_kind,
                "member_count": len(member_keys),
                "member_node_keys": member_keys,
                "representative_node_keys": representative_keys,
                "representative_titles": [str(member.get("title") or "") for member in reps if str(member.get("title") or "").strip()],
                "top_terms": top_terms,
            },
        )
        family_nodes.append(node)
        ranked_families.append((family, node, reps, family.signature))
        for member in family.members:
            family_edges.append(
                context_edge_payload(
                    src_node_key=str(member.get("node_key")),
                    dst_node_key=node["node_key"],
                    relation_type=FAMILY_MEMBER_EDGE,
                    weight=_weighted_jaccard(_node_signature(member), family.signature),
                    reason="shared lexical regime",
                    source_run_id=member.get("source_run_id"),
                    created_at_utc=updated_at,
                )
            )
    seen_pairs: set[Tuple[str, str]] = set()
    for idx, (_, node, _, signature) in enumerate(ranked_families):
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for jdx, (_, other_node, _, other_signature) in enumerate(ranked_families):
            if idx == jdx:
                continue
            score = _weighted_jaccard(signature, other_signature)
            if score < _NEIGHBOR_THRESHOLD:
                continue
            scored.append((score, other_node))
        for score, other in sorted(scored, key=lambda item: item[0], reverse=True)[:2]:
            pair = tuple(sorted((str(node["node_key"]), str(other["node_key"]))))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            shared_terms = sorted(
                set((node.get("metadata") or {}).get("top_terms", [])) & set((other.get("metadata") or {}).get("top_terms", []))
            )
            family_edges.append(
                context_edge_payload(
                    src_node_key=pair[0],
                    dst_node_key=pair[1],
                    relation_type=FAMILY_NEIGHBOR_EDGE,
                    weight=score,
                    reason=f"shared terms: {', '.join(shared_terms[:4])}" if shared_terms else "neighboring context families",
                    created_at_utc=max(str(node.get("updated_at_utc") or ""), str(other.get("updated_at_utc") or "")),
                )
            )
    return family_nodes, family_edges


def collapse_nodes_by_family(
    nodes: Sequence[Dict[str, Any]],
    edges: Sequence[Dict[str, Any]],
    *,
    per_family_limit: int = 2,
    limit: int | None = None,
) -> List[Dict[str, Any]]:
    member_to_family: Dict[str, str] = {}
    for edge in edges:
        if not is_family_member_edge(edge):
            continue
        member_to_family[str(edge.get("src_node_key") or "")] = str(edge.get("dst_node_key") or "")
    family_counts: Dict[str, int] = defaultdict(int)
    selected: List[Dict[str, Any]] = []
    for node in nodes:
        node_key = str(node.get("node_key") or "")
        family_key = member_to_family.get(node_key)
        if family_key:
            if family_counts[family_key] >= max(1, per_family_limit):
                continue
            family_counts[family_key] += 1
        selected.append(node)
        if limit is not None and len(selected) >= limit:
            break
    return selected


def select_graph_nodes(
    nodes: Sequence[Dict[str, Any]],
    edges: Sequence[Dict[str, Any]],
    *,
    node_limit: int,
) -> List[Dict[str, Any]]:
    node_limit = max(1, node_limit)
    family_nodes = [node for node in nodes if is_family_node(node)]
    regular_nodes = [node for node in nodes if not is_family_node(node)]
    if not family_nodes:
        return list(nodes)[:node_limit]
    node_by_key = {str(node.get("node_key") or ""): node for node in nodes}
    member_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        if not is_family_member_edge(edge):
            continue
        member_key = str(edge.get("src_node_key") or "")
        family_key = str(edge.get("dst_node_key") or "")
        member = node_by_key.get(member_key)
        if member is not None:
            member_map[family_key].append(member)
    selected: List[Dict[str, Any]] = []
    seen: set[str] = set()
    core_nodes = sorted(
        [node for node in regular_nodes if str(node.get("kind") or "") in {"case", "hypothesis"}],
        key=_node_rank,
        reverse=True,
    )
    for node in core_nodes:
        node_key = str(node.get("node_key") or "")
        if node_key and node_key not in seen and len(selected) < node_limit:
            seen.add(node_key)
            selected.append(node)
    ranked_families = sorted(
        family_nodes,
        key=lambda node: (
            float((node.get("metadata") or {}).get("member_count") or 0.0),
            float(node.get("importance") or 0.0),
            float(node.get("hotness") or 0.0),
            str(node.get("updated_at_utc") or ""),
        ),
        reverse=True,
    )
    family_slot_budget = min(len(ranked_families), max(2, node_limit // 4))
    selected_family_keys: List[str] = []
    for node in ranked_families:
        if len(selected) >= node_limit or len(selected_family_keys) >= family_slot_budget:
            break
        node_key = str(node.get("node_key") or "")
        if not node_key or node_key in seen:
            continue
        seen.add(node_key)
        selected.append(node)
        selected_family_keys.append(node_key)
    for family_key in selected_family_keys:
        reps = list((node_by_key.get(key) for key in (node_by_key.get(family_key, {}).get("metadata") or {}).get("representative_node_keys", [])))
        ranked_members = [node for node in reps if isinstance(node, dict)]
        if not ranked_members:
            ranked_members = sorted(member_map.get(family_key, []), key=_node_rank, reverse=True)
        for member in ranked_members[:2]:
            node_key = str(member.get("node_key") or "")
            if not node_key or node_key in seen or len(selected) >= node_limit:
                continue
            seen.add(node_key)
            selected.append(member)
    parent_candidates: List[Dict[str, Any]] = []
    parent_seen: set[str] = set()
    for node in list(selected):
        parent_key = str(node.get("parent_node_key") or "").strip()
        if not parent_key or parent_key in seen or parent_key in parent_seen:
            continue
        parent = node_by_key.get(parent_key)
        if parent is None or is_family_node(parent):
            continue
        parent_seen.add(parent_key)
        parent_candidates.append(parent)
    for parent in sorted(parent_candidates, key=_node_rank, reverse=True):
        parent_key = str(parent.get("node_key") or "")
        if not parent_key or parent_key in seen or len(selected) >= node_limit:
            continue
        seen.add(parent_key)
        selected.append(parent)
    overflow = collapse_nodes_by_family(
        sorted(regular_nodes, key=_node_rank, reverse=True),
        edges,
        per_family_limit=2,
    )
    for node in overflow:
        node_key = str(node.get("node_key") or "")
        if not node_key or node_key in seen or len(selected) >= node_limit:
            continue
        seen.add(node_key)
        selected.append(node)
    return selected[:node_limit]
