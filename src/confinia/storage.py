from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

from .context_builders import (
    alpha_candidate_node,
    alpha_lab_run_node,
    alpha_research_run_node,
    alpha_sleeve_node,
    analog_edge,
    analysis_report_node,
    case_node,
    case_report_node,
    context_edge_payload,
    context_node_key,
    docket_item_node,
    event_node,
    forecast_contract_node,
    frontier_report_node,
    hypothesis_node,
    indicator_request_node,
    memory_note_node,
    process_report_node,
    publication_candidate_node,
    proposal_node,
    proposal_outcome_node,
    research_job_node,
    scenario_run_node,
    scenario_step_node,
    scenario_trigger_node,
    structured_memory_node,
)
from .context_families import (
    FAMILY_MEMBER_EDGE,
    FAMILY_NEIGHBOR_EDGE,
    FAMILY_NODE_KIND,
    build_scope_context_families,
    collapse_nodes_by_family,
    is_family_node,
)
from .context_render import (
    build_context_summary_pack,
    build_context_views,
    render_context_digest as render_context_digest_markdown,
    trim_context_graph,
)
from .publication_lane import derive_frontier_publications, derive_process_publications
from .truth_anchors import (
    INVALIDATING_TRUTH_KEYS,
    compare_truth_anchors,
    truth_anchor_matches,
)
from .truth_contracts import normalize_forecast_contract
from .util import canonical_json, compact_head_tail, ensure_dir, excerpt, json_ready, sha256_text, stable_key, utc_timestamp


SCHEMA = """
create table if not exists runs (
    run_id text primary key,
    mandate_key text,
    run_dir text not null,
    started_at_utc text not null,
    completed_at_utc text,
    status text not null,
    packet_hash text,
    trigger_hash text,
    trigger_classification text,
    chief_decision text,
    recommended_sleep_seconds integer,
    truth_anchor_json text,
    summary text
);
create table if not exists mandates (
    mandate_key text primary key,
    program_path text not null,
    program_sha256 text not null,
    program_kind text not null,
    title text not null,
    objective text not null,
    status text not null,
    request_json text not null,
    summary text,
    source_case_keys_json text not null,
    source_hypothesis_keys_json text not null,
    requested_by text,
    created_at_utc text not null,
    updated_at_utc text not null,
    completed_at_utc text
);
create table if not exists mandate_runs (
    id integer primary key autoincrement,
    mandate_key text not null,
    run_id text not null,
    status text not null,
    decision text,
    summary text,
    created_at_utc text not null
);
create table if not exists packets (
    packet_hash text primary key,
    generated_at_utc text not null,
    packet_timestamp_ms integer not null,
    path text not null
);
create table if not exists cases (
    case_key text primary key,
    case_kind text not null,
    title text not null,
    scope_json text not null,
    status text not null,
    source_event_types_json text not null,
    summary text not null,
    case_thesis text,
    owner_role text,
    priority integer not null,
    confidence real,
    novelty real,
    urgency real,
    linked_hypotheses_json text not null,
    first_seen_run_id text not null,
    last_seen_run_id text not null,
    last_decision text,
    next_wake_at_utc text,
    truth_anchor_json text,
    opened_at_utc text not null,
    updated_at_utc text not null,
    closed_at_utc text
);
create table if not exists case_reports (
    id integer primary key autoincrement,
    mandate_key text,
    case_key text not null,
    run_id text not null,
    title text not null,
    case_kind text not null,
    status text not null,
    summary text not null,
    truth_anchor_json text,
    report_json_path text not null,
    report_md_path text not null,
    artifact_manifest_json text not null,
    created_at_utc text not null
);
create table if not exists hypotheses (
    hypothesis_key text primary key,
    title text not null,
    thesis text not null,
    venue_scope_json text not null,
    expression_preferences_json text not null,
    status text not null,
    first_seen_run_id text not null,
    last_seen_run_id text not null,
    support_votes integer not null default 0,
    oppose_votes integer not null default 0,
    watch_votes integer not null default 0,
    last_confidence real,
    last_novelty real,
    last_urgency real,
    last_summary text,
    supporting_evidence_json text not null,
    counter_evidence_json text not null,
    next_review_at_utc text,
    truth_anchor_json text,
    updated_at_utc text not null
);
create table if not exists forum_posts (
    id integer primary key autoincrement,
    run_id text not null,
    round_name text not null,
    role text not null,
    post_type text not null,
    hypothesis_key text,
    title text not null,
    body_markdown text not null,
    confidence real,
    novelty real,
    urgency real,
    cited_sources_json text not null,
    questions_json text not null,
    created_at_utc text not null
);
create table if not exists ballots (
    id integer primary key autoincrement,
    run_id text not null,
    round_name text not null,
    role text not null,
    hypothesis_key text not null,
    stance text not null,
    confidence real,
    rationale text not null,
    created_at_utc text not null
);
create table if not exists memory_notes (
    id integer primary key autoincrement,
    created_at_utc text not null,
    scope text not null,
    title text not null,
    body_markdown text not null,
    hypothesis_key text,
    source_run_id text not null,
    truth_anchor_json text,
    active integer not null default 1
);
create table if not exists alpha_lab_sync_log (
    sync_key text primary key,
    sync_kind text not null,
    reference_key text not null,
    created_at_utc text not null
);
create table if not exists docket_items (
    id integer primary key autoincrement,
    title text not null,
    body_markdown text not null,
    priority integer not null,
    status text not null,
    due_at_utc text,
    source_run_id text not null,
    hypothesis_key text,
    truth_anchor_json text,
    updated_at_utc text not null
);
create table if not exists artifacts (
    id integer primary key autoincrement,
    run_id text not null,
    artifact_type text not null,
    path text not null,
    sha256 text not null,
    hypothesis_key text,
    proposal_rank integer
);
create table if not exists event_log (
    id integer primary key autoincrement,
    run_id text,
    event_type text not null,
    severity text not null,
    title text not null,
    body_markdown text not null,
    payload_json text not null,
    created_at_utc text not null
);
create table if not exists indicator_requests (
    request_key text primary key,
    title text not null,
    objective text not null,
    requester_role text not null,
    source_run_id text not null,
    hypothesis_key text,
    owner_role text,
    ownership_mode text,
    label_namespace text not null,
    target_repo text not null,
    scope_markdown text not null,
    data_sources_json text not null,
    proposed_formula text,
    backfill_window text,
    validation_notes text,
    validation_contract_json text,
    request_contract_json text,
    priority integer not null,
    status text not null,
    operator_notes text,
    approval_scope_json text,
    approved_by text,
    approved_at_utc text,
    plan_run_id text,
    updated_at_utc text not null
);
create table if not exists publications (
    id integer primary key autoincrement,
    run_id text,
    publication_kind text not null,
    path text not null,
    sha256 text not null,
    created_at_utc text not null
);
create table if not exists adjudications (
    id integer primary key autoincrement,
    run_id text not null,
    hypothesis_key text,
    disposition text not null,
    provisional_truth text not null,
    strongest_dissent text not null,
    adjudication_confidence real not null,
    settlement_horizon text not null,
    settlement_deadline_utc text,
    settlement_criteria_json text not null,
    abstention_rationale text not null,
    support_summary_json text not null,
    dissent_summary_json text not null,
    created_at_utc text not null
);
create table if not exists forecast_contracts (
    contract_key text primary key,
    run_id text not null,
    hypothesis_key text,
    owner_role text not null,
    contract_kind text not null,
    question text not null,
    prediction text not null,
    settlement_basis text not null,
    settlement_deadline_utc text,
    confidence real not null,
    linked_criteria_json text not null,
    settlement_rules_json text not null,
    status text not null,
    settlement_outcome text,
    settlement_notes text,
    settlement_payload_json text,
    settled_at_utc text,
    truth_anchor_json text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists proposal_ledger (
    proposal_key text primary key,
    run_id text not null,
    case_key text,
    hypothesis_key text,
    rank integer not null,
    action text not null,
    venue text not null,
    expression text not null,
    thesis text not null,
    why_now text not null,
    trigger_text text not null,
    invalidation text not null,
    position_interaction text not null,
    max_loss_expression text not null,
    confidence real not null,
    novelty_score real not null,
    numeric_evidence_state text not null,
    numeric_evidence_summary text not null,
    missing_context_warnings_json text not null,
    evaluation_mode text not null,
    entry_price real,
    entry_timestamp_ms integer,
    entry_timestamp_utc text,
    source_provider text,
    source_market text,
    source_symbol text,
    artifact_manifest_json text not null,
    proposal_payload_json text not null,
    latest_outcome_status text,
    latest_signed_return_bps real,
    settlement_count integer not null default 0,
    truth_anchor_json text,
    summary text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists proposal_outcomes (
    id integer primary key autoincrement,
    proposal_key text not null,
    horizon_hours integer not null,
    status text not null,
    target_timestamp_ms integer not null,
    settled_timestamp_ms integer,
    realized_price real,
    realized_return_bps real,
    signed_return_bps real,
    max_favorable_bps real,
    max_adverse_bps real,
    hit integer,
    confidence_bucket text,
    outcome_label text,
    notes text,
    created_at_utc text not null,
    updated_at_utc text not null,
    unique(proposal_key, horizon_hours)
);
create table if not exists audit_packs (
    audit_key text primary key,
    run_id text not null,
    case_key text,
    proposal_key text,
    scope_kind text not null,
    title text not null,
    summary text not null,
    report_json_path text not null,
    report_md_path text not null,
    report_html_path text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists flaw_assessments (
    id integer primary key autoincrement,
    run_id text not null,
    hypothesis_key text,
    source_role text not null,
    flaw_class text not null,
    severity real not null,
    should_block integer not null,
    title text not null,
    body_markdown text not null,
    repair_tests_json text not null,
    settlement_relevance text not null,
    cited_sources_json text not null,
    created_at_utc text not null
);
create table if not exists role_assessments (
    id integer primary key autoincrement,
    run_id text not null,
    source_role text not null,
    subject_role text not null,
    contribution_class text not null,
    provisional_credit real not null,
    rationale text not null,
    created_at_utc text not null
);
create table if not exists process_reports (
    run_id text primary key,
    mandate_key text,
    summary text not null,
    publication_candidates integer not null,
    findings_json text not null,
    metrics_json text not null,
    truth_anchor_json text,
    report_json_path text not null,
    report_md_path text not null,
    created_at_utc text not null
);
create table if not exists study_events (
    event_key text primary key,
    event_kind text not null,
    source_run_id text,
    source_job_key text,
    scope_kind text,
    scope_key text,
    variant_key text,
    title text not null,
    metrics_json text not null,
    payload_json text not null,
    created_at_utc text not null
);
create table if not exists frontier_reports (
    id integer primary key autoincrement,
    mandate_key text,
    source_run_id text not null,
    frontier_run_id text not null unique,
    status text not null,
    trigger_classification text not null,
    summary text not null,
    body_markdown text not null,
    proposal_candidates_json text not null,
    candidate_hypotheses_json text not null,
    publication_candidates_json text not null,
    indicator_requests_json text not null,
    analysis_requests_json text not null,
    operator_pings_json text not null,
    open_questions_json text not null,
    report_json_path text not null,
    report_md_path text not null,
    created_at_utc text not null
);
create table if not exists analysis_reports (
    id integer primary key autoincrement,
    mandate_key text,
    run_id text not null,
    request_key text not null,
    request_title text not null,
    hypothesis_key text,
    status text not null,
    summary text not null,
    truth_anchor_json text,
    methodology_json text not null,
    key_findings_json text not null,
    follow_up_questions_json text not null,
    cited_sources_json text not null,
    created_artifacts_json text not null,
    report_json_path text not null,
    report_md_path text not null,
    workspace_dir text not null,
    created_at_utc text not null
);
create table if not exists research_jobs (
    job_key text primary key,
    mandate_key text,
    source_run_id text not null,
    source_case_key text,
    source_hypothesis_key text,
    job_kind text not null,
    role_name text not null,
    title text not null,
    objective text not null,
    priority integer not null,
    requested_by_roles_json text not null,
    request_json text not null,
    truth_anchor_json text,
    status text not null,
    owner_daemon text,
    job_dir text not null,
    summary text,
    result_payload_json text,
    cited_sources_json text not null,
    report_json_path text,
    report_md_path text,
    error_text text,
    started_at_utc text,
    heartbeat_at_utc text,
    completed_at_utc text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists context_nodes (
    node_key text primary key,
    kind text not null,
    scope_kind text not null,
    scope_key text,
    parent_node_key text,
    source_run_id text,
    source_case_key text,
    source_hypothesis_key text,
    title text not null,
    abstract_markdown text not null,
    overview_json text not null,
    detail_artifact_path text,
    detail_artifact_sha256 text,
    status text,
    importance real not null default 0,
    hotness real not null default 0,
    touch_count integer not null default 0,
    last_touched_at_utc text,
    created_at_utc text not null,
    updated_at_utc text not null,
    metadata_json text not null
);
create table if not exists context_edges (
    edge_key text primary key,
    src_node_key text not null,
    dst_node_key text not null,
    relation_type text not null,
    weight real,
    reason text,
    source_run_id text,
    created_at_utc text not null
);
create virtual table if not exists context_nodes_fts using fts5(
    node_key UNINDEXED,
    title,
    abstract_markdown,
    overview_text,
    metadata_text
);
create table if not exists context_spine_snapshots (
    snapshot_key text primary key,
    scope_kind text not null,
    scope_key text not null,
    source_run_id text,
    snapshot_json_path text not null,
    snapshot_sha256 text not null,
    summary_json text not null,
    created_at_utc text not null
);
create table if not exists role_executions (
    execution_key text primary key,
    run_id text not null,
    role_name text not null,
    artifact_stem text not null,
    runtime_backend text,
    runtime_profile text,
    runtime_provider_mode text,
    runtime_provider_id text,
    runtime_base_url text,
    runtime_oss_provider text,
    model text not null,
    reasoning_effort text not null,
    approval_policy text not null,
    sandbox_mode text not null,
    web_search_enabled integer not null,
    duration_sec real not null,
    prompt_chars integer not null,
    jsonl_chars integer not null,
    stderr_chars integer not null,
    trace_event_count integer not null,
    command_count integer not null,
    web_search_count integer not null,
    agent_message_count integer not null,
    thread_id text,
    trace_sha256 text not null,
    prompt_sha256 text not null,
    output_sha256 text not null,
    schema_path text not null,
    prompt_path text not null,
    output_path text not null,
    jsonl_path text not null,
    stderr_path text not null,
    trace_events_path text not null,
    prompt_artifact_sha256 text not null,
    output_artifact_sha256 text not null,
    jsonl_artifact_sha256 text not null,
    stderr_artifact_sha256 text not null,
    trace_events_artifact_sha256 text not null,
    workspace_dir text,
    workspace_manifest_path text,
    workspace_manifest_sha256 text,
    created_at_utc text not null
);
create table if not exists role_trace_events (
    id integer primary key autoincrement,
    execution_key text not null,
    run_id text not null,
    role_name text not null,
    artifact_stem text not null,
    event_index integer not null,
    event_type text,
    item_id text,
    item_type text,
    status text,
    command_text text,
    query_text text,
    message_excerpt text,
    exit_code integer,
    aggregated_output_excerpt text,
    raw_json text not null,
    created_at_utc text not null
);
create table if not exists memory_retrieval_events (
    retrieval_key text primary key,
    source_kind text not null,
    source_run_id text,
    source_case_key text,
    source_hypothesis_key text,
    mandate_key text,
    role_name text,
    job_key text,
    query_text text,
    scope_kind text,
    scope_key text,
    anchor_node_key text,
    relation_types_json text not null,
    kinds_json text not null,
    result_node_keys_json text not null,
    selected_node_keys_json text not null,
    limit_count integer not null,
    created_at_utc text not null
);
create table if not exists deployment_decisions (
    decision_key text primary key,
    run_id text,
    mandate_key text,
    decision_kind text not null,
    deployment_mode text not null,
    status text not null,
    source_case_key text,
    source_hypothesis_key text,
    approved_by text,
    approved_at_utc text,
    operator_notes text,
    active_sleeve_count integer not null,
    watchlist_count integer not null,
    gross_target real,
    net_target real,
    hedge_directive text,
    portfolio_program_json text not null,
    active_sleeves_json text not null,
    reasons_json text not null,
    truth_anchor_json text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists deployment_sleeves (
    sleeve_id text primary key,
    candidate_id text,
    status text not null,
    approval_class text not null,
    approved_by text,
    approved_at_utc text,
    owner_role text,
    operator_notes text,
    weight_envelope_json text not null,
    activation_policy_json text not null,
    truth_anchor_json text,
    source_run_id text,
    source_case_key text,
    source_hypothesis_key text,
    created_at_utc text not null,
    updated_at_utc text not null
);
create table if not exists scheduler_source_cursors (
    source_key text primary key,
    cursor_value text not null,
    state_hash text not null,
    payload_json text not null,
    updated_at_utc text not null
);
create table if not exists scheduler_journal_events (
    id integer primary key autoincrement,
    event_key text not null unique,
    source_key text not null,
    source_cursor text not null,
    event_type text not null,
    materiality text not null,
    title text not null,
    payload_json text not null,
    state_hash text not null,
    created_at_utc text not null,
    consumed_run_id text,
    consumed_at_utc text
);
create index if not exists adjudications_run_idx on adjudications(run_id, created_at_utc);
create index if not exists forecast_contracts_status_idx on forecast_contracts(status, updated_at_utc);
create index if not exists proposal_ledger_run_idx on proposal_ledger(run_id, created_at_utc desc);
create index if not exists proposal_ledger_case_idx on proposal_ledger(case_key, created_at_utc desc);
create index if not exists proposal_ledger_hypothesis_idx on proposal_ledger(hypothesis_key, created_at_utc desc);
create index if not exists proposal_outcomes_proposal_idx on proposal_outcomes(proposal_key, horizon_hours asc);
create index if not exists proposal_outcomes_status_idx on proposal_outcomes(status, updated_at_utc desc);
create index if not exists audit_packs_run_idx on audit_packs(run_id, created_at_utc desc);
create index if not exists flaw_assessments_run_idx on flaw_assessments(run_id, created_at_utc);
create index if not exists role_assessments_run_idx on role_assessments(run_id, created_at_utc);
create index if not exists process_reports_created_idx on process_reports(created_at_utc desc);
create index if not exists study_events_created_idx on study_events(created_at_utc desc);
create index if not exists frontier_reports_created_idx on frontier_reports(created_at_utc desc);
create index if not exists frontier_reports_source_run_idx on frontier_reports(source_run_id, created_at_utc desc);
create index if not exists analysis_reports_created_idx on analysis_reports(created_at_utc desc);
create index if not exists research_jobs_status_idx on research_jobs(status, priority desc, created_at_utc asc);
create index if not exists research_jobs_case_idx on research_jobs(source_case_key, updated_at_utc desc);
create index if not exists research_jobs_run_idx on research_jobs(source_run_id, updated_at_utc desc);
create index if not exists cases_status_idx on cases(status, updated_at_utc desc);
create index if not exists cases_priority_idx on cases(priority desc, urgency desc, updated_at_utc desc);
create index if not exists case_reports_case_idx on case_reports(case_key, created_at_utc desc);
create index if not exists role_executions_run_idx on role_executions(run_id, created_at_utc desc);
create index if not exists role_executions_role_idx on role_executions(role_name, created_at_utc desc);
create index if not exists role_trace_events_execution_idx on role_trace_events(execution_key, event_index);
create index if not exists memory_retrieval_events_created_idx on memory_retrieval_events(created_at_utc desc);
create index if not exists memory_retrieval_events_run_idx on memory_retrieval_events(source_run_id, created_at_utc desc);
create index if not exists deployment_decisions_created_idx on deployment_decisions(created_at_utc desc);
create index if not exists deployment_decisions_run_idx on deployment_decisions(run_id, created_at_utc desc);
create index if not exists deployment_sleeves_status_idx on deployment_sleeves(status, updated_at_utc desc);
create index if not exists scheduler_journal_pending_idx on scheduler_journal_events(consumed_run_id, created_at_utc asc);
create index if not exists context_nodes_kind_idx on context_nodes(kind, updated_at_utc desc);
create index if not exists context_nodes_scope_idx on context_nodes(scope_kind, scope_key, updated_at_utc desc);
create index if not exists context_nodes_case_idx on context_nodes(source_case_key, updated_at_utc desc);
create index if not exists context_nodes_hypothesis_idx on context_nodes(source_hypothesis_key, updated_at_utc desc);
create index if not exists context_edges_src_idx on context_edges(src_node_key, relation_type);
create index if not exists context_edges_dst_idx on context_edges(dst_node_key, relation_type);
create index if not exists context_snapshots_scope_idx on context_spine_snapshots(scope_kind, scope_key, created_at_utc desc);
"""

_FTS_QUERY_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")


@dataclass(frozen=True)
class MemorySnapshot:
    active_cases: List[Dict[str, Any]]
    active_hypotheses: List[Dict[str, Any]]
    recent_posts: List[Dict[str, Any]]
    memory_notes: List[Dict[str, Any]]
    docket_items: List[Dict[str, Any]]
    recent_events: List[Dict[str, Any]]
    indicator_requests: List[Dict[str, Any]]
    recent_process_reports: List[Dict[str, Any]]
    recent_process_publications: List[Dict[str, Any]]
    recent_frontier_reports: List[Dict[str, Any]]
    recent_frontier_publications: List[Dict[str, Any]]
    open_forecast_contracts: List[Dict[str, Any]]
    recent_proposals: List[Dict[str, Any]]
    proposal_scorecard: Dict[str, Any]
    truth_scorecard: Dict[str, Any]
    recent_audit_packs: List[Dict[str, Any]]
    recent_analysis_reports: List[Dict[str, Any]]
    recent_case_reports: List[Dict[str, Any]]
    deployment_sleeves: List[Dict[str, Any]]
    recent_deployment_decisions: List[Dict[str, Any]]
    context_summary_pack: Dict[str, Any]
    recent_packets: List[Dict[str, Any]]


def _loads_json(value: str | None, default: Any) -> Any:
    if value in (None, ""):
        return default
    return json.loads(value)


class Storage:
    def __init__(self, path: Path):
        self.path = path
        ensure_dir(path.parent)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._ensure_column('runs', 'mandate_key', 'text')
        self._ensure_column('forum_posts', 'case_key', 'text')
        self._ensure_column('ballots', 'case_key', 'text')
        self._ensure_column('artifacts', 'case_key', 'text')
        self._ensure_column('event_log', 'case_key', 'text')
        self._ensure_column('analysis_reports', 'case_key', 'text')
        self._ensure_column('analysis_reports', 'mandate_key', 'text')
        self._ensure_column('role_executions', 'case_key', 'text')
        self._ensure_column('adjudications', 'case_key', 'text')
        self._ensure_column('forecast_contracts', 'case_key', 'text')
        self._ensure_column('forecast_contracts', 'settlement_rules_json', "text default '[]'")
        self._ensure_column('forecast_contracts', 'settlement_payload_json', 'text')
        self._ensure_column('forecast_contracts', 'settled_at_utc', 'text')
        self._ensure_column('flaw_assessments', 'case_key', 'text')
        self._ensure_column('role_assessments', 'case_key', 'text')
        self._ensure_column('case_reports', 'mandate_key', 'text')
        self._ensure_column('indicator_requests', 'owner_role', 'text')
        self._ensure_column('indicator_requests', 'ownership_mode', 'text')
        self._ensure_column('indicator_requests', 'validation_contract_json', 'text')
        self._ensure_column('indicator_requests', 'request_contract_json', 'text')
        self._ensure_column('analysis_reports', 'request_kind', "text default 'analysis'")
        self._ensure_column('analysis_reports', 'context_key', 'text')
        self._ensure_column('analysis_reports', 'scenario_world_json', 'text')
        self._ensure_column('analysis_reports', 'scenario_path_tree_json', 'text')
        self._ensure_column('analysis_reports', 'scenario_triggers_json', 'text')
        self._ensure_column('analysis_reports', 'scenario_missing_observables_json', 'text')
        self._ensure_column('research_jobs', 'mandate_key', 'text')
        self._ensure_column('process_reports', 'mandate_key', 'text')
        self._ensure_column('frontier_reports', 'mandate_key', 'text')
        self._ensure_column('runs', 'truth_anchor_json', 'text')
        self._ensure_column('cases', 'truth_anchor_json', 'text')
        self._ensure_column('case_reports', 'truth_anchor_json', 'text')
        self._ensure_column('hypotheses', 'truth_anchor_json', 'text')
        self._ensure_column('memory_notes', 'truth_anchor_json', 'text')
        self._ensure_column('docket_items', 'truth_anchor_json', 'text')
        self._ensure_column('forecast_contracts', 'truth_anchor_json', 'text')
        self._ensure_column('proposal_ledger', 'truth_anchor_json', 'text')
        self._ensure_column('process_reports', 'truth_anchor_json', 'text')
        self._ensure_column('analysis_reports', 'truth_anchor_json', 'text')
        self._ensure_column('research_jobs', 'truth_anchor_json', 'text')
        self._ensure_column('role_executions', 'runtime_backend', 'text')
        self._ensure_column('role_executions', 'runtime_profile', 'text')
        self._ensure_column('role_executions', 'runtime_provider_mode', 'text')
        self._ensure_column('role_executions', 'runtime_provider_id', 'text')
        self._ensure_column('role_executions', 'runtime_base_url', 'text')
        self._ensure_column('role_executions', 'runtime_oss_provider', 'text')
        self.conn.commit()
        self._maybe_backfill_context_spine()

    def close(self) -> None:
        self.conn.close()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        rows = self._execute(f'pragma table_info({table})').fetchall()
        if any(row['name'] == column for row in rows):
            return
        try:
            self._execute(f'alter table {table} add column {column} {definition}')
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise

    def _execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        cur = self.conn.cursor()
        cur.execute(sql, tuple(params))
        return cur

    def _truth_anchor_json(self, truth_anchor: Dict[str, Any] | None) -> str | None:
        if not truth_anchor:
            return None
        return canonical_json(truth_anchor)

    def _row_truth_anchor(self, row: sqlite3.Row | Dict[str, Any] | None) -> Dict[str, Any]:
        if row is None:
            return {}
        raw = row["truth_anchor_json"] if isinstance(row, sqlite3.Row) else row.get("truth_anchor_json")
        return _loads_json(raw, {})

    def _truth_anchor_conflicts(
        self,
        row: sqlite3.Row | Dict[str, Any] | None,
        truth_anchor: Dict[str, Any] | None,
        *,
        keys: Sequence[str] | None = None,
    ) -> List[str]:
        return compare_truth_anchors(self._row_truth_anchor(row), truth_anchor, keys=keys)

    def _row_truth_anchor_matches(
        self,
        row: sqlite3.Row | Dict[str, Any] | None,
        truth_anchor: Dict[str, Any] | None,
        *,
        keys: Sequence[str] | None = None,
    ) -> bool:
        return truth_anchor_matches(self._row_truth_anchor(row), truth_anchor, keys=keys)

    def invalidate_incompatible_truth(
        self,
        *,
        current_truth_anchor: Dict[str, Any] | None,
        run_id: str | None = None,
    ) -> Dict[str, Any]:
        anchor = dict(current_truth_anchor or {})
        if not anchor:
            return {"invalidated_hypotheses": 0, "invalidated_contracts": 0, "conflict_examples": []}
        now = utc_timestamp()
        invalid_hypothesis_keys: List[str] = []
        invalid_contract_keys: List[str] = []
        conflict_examples: List[str] = []
        for row in self._execute(
            "select hypothesis_key, truth_anchor_json from hypotheses where status in ('open','watch','proposal')"
        ).fetchall():
            conflicts = self._truth_anchor_conflicts(row, anchor, keys=INVALIDATING_TRUTH_KEYS)
            if not conflicts:
                continue
            invalid_hypothesis_keys.append(str(row["hypothesis_key"]))
            if len(conflict_examples) < 8:
                conflict_examples.append(f"hypothesis:{row['hypothesis_key']}:{','.join(conflicts)}")
        for row in self._execute(
            "select contract_key, truth_anchor_json from forecast_contracts where status = 'open'"
        ).fetchall():
            conflicts = self._truth_anchor_conflicts(row, anchor, keys=INVALIDATING_TRUTH_KEYS)
            if not conflicts:
                continue
            invalid_contract_keys.append(str(row["contract_key"]))
            if len(conflict_examples) < 8:
                conflict_examples.append(f"forecast_contract:{row['contract_key']}:{','.join(conflicts)}")
        if invalid_hypothesis_keys:
            placeholders = ",".join("?" for _ in invalid_hypothesis_keys)
            self._execute(
                f"""
                update hypotheses
                set status = 'stale',
                    truth_anchor_json = ?,
                    updated_at_utc = ?
                where hypothesis_key in ({placeholders})
                """,
                [self._truth_anchor_json(anchor), now, *invalid_hypothesis_keys],
            )
        if invalid_contract_keys:
            placeholders = ",".join("?" for _ in invalid_contract_keys)
            self._execute(
                f"""
                update forecast_contracts
                set status = 'invalidated',
                    settlement_outcome = coalesce(settlement_outcome, 'invalidated_by_truth_anchor'),
                    settlement_notes = coalesce(settlement_notes, 'Invalidated because material truth anchors changed.'),
                    truth_anchor_json = ?,
                    updated_at_utc = ?
                where contract_key in ({placeholders})
                """,
                [self._truth_anchor_json(anchor), now, *invalid_contract_keys],
            )
        self.conn.commit()
        for hypothesis_key in invalid_hypothesis_keys:
            row = self._execute("select * from hypotheses where hypothesis_key = ?", (hypothesis_key,)).fetchone()
            if row is not None:
                self._sync_hypothesis_node(dict(row))
        for contract_key in invalid_contract_keys:
            row = self._execute("select * from forecast_contracts where contract_key = ?", (contract_key,)).fetchone()
            if row is not None:
                payload = self._forecast_contract_row(row)
                if payload is not None:
                    self._upsert_forecast_contract_context(payload)
        if invalid_hypothesis_keys or invalid_contract_keys:
            self.record_event(
                run_id=run_id,
                event_type="truth_anchor_invalidation",
                severity="warning",
                title="Retired stale reasoning after material state change",
                body_markdown=(
                    f"Hypotheses invalidated: {len(invalid_hypothesis_keys)}\n\n"
                    f"Forecast contracts invalidated: {len(invalid_contract_keys)}"
                ),
                payload={
                    "current_truth_anchor": anchor,
                    "invalidating_keys": list(INVALIDATING_TRUTH_KEYS),
                    "invalidated_hypotheses": invalid_hypothesis_keys,
                    "invalidated_contracts": invalid_contract_keys,
                    "conflict_examples": conflict_examples,
                },
            )
        return {
            "invalidated_hypotheses": len(invalid_hypothesis_keys),
            "invalidated_contracts": len(invalid_contract_keys),
            "conflict_examples": conflict_examples,
        }

    def _maybe_backfill_context_spine(self) -> None:
        row = self._execute("select 1 from context_nodes limit 1").fetchone()
        if row is not None:
            return
        self.backfill_context_spine()

    def _context_node_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        payload = dict(row)
        payload["overview"] = _loads_json(row["overview_json"], {})
        payload["metadata"] = _loads_json(row["metadata_json"], {})
        return payload

    def _context_edge_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        return dict(row) if row is not None else None

    def _sanitize_fts_query(self, query_text: str) -> str:
        terms = []
        seen: set[str] = set()
        for token in _FTS_QUERY_TOKEN_RE.findall(str(query_text or "")):
            normalized = token.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            terms.append(normalized)
        if not terms:
            return ""
        if len(terms) == 1:
            return f'"{terms[0]}"'
        return " OR ".join(f'"{term}"' for term in terms[:12])

    def _upsert_context_fts(self, node: Dict[str, Any]) -> None:
        self._execute("delete from context_nodes_fts where node_key = ?", (node["node_key"],))
        self._execute(
            """
            insert into context_nodes_fts(node_key, title, abstract_markdown, overview_text, metadata_text)
            values (?, ?, ?, ?, ?)
            """,
            (
                node["node_key"],
                node["title"],
                node["abstract_markdown"],
                node["overview_text"],
                node["metadata_text"],
            ),
        )

    def upsert_context_node(self, node: Dict[str, Any]) -> Dict[str, Any]:
        self._execute(
            """
            insert into context_nodes(
                node_key, kind, scope_kind, scope_key, parent_node_key, source_run_id,
                source_case_key, source_hypothesis_key, title, abstract_markdown, overview_json,
                detail_artifact_path, detail_artifact_sha256, status, importance, hotness,
                touch_count, last_touched_at_utc, created_at_utc, updated_at_utc, metadata_json
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(node_key) do update set
                kind = excluded.kind,
                scope_kind = excluded.scope_kind,
                scope_key = excluded.scope_key,
                parent_node_key = excluded.parent_node_key,
                source_run_id = excluded.source_run_id,
                source_case_key = excluded.source_case_key,
                source_hypothesis_key = excluded.source_hypothesis_key,
                title = excluded.title,
                abstract_markdown = excluded.abstract_markdown,
                overview_json = excluded.overview_json,
                detail_artifact_path = excluded.detail_artifact_path,
                detail_artifact_sha256 = excluded.detail_artifact_sha256,
                status = excluded.status,
                importance = excluded.importance,
                hotness = excluded.hotness,
                touch_count = excluded.touch_count,
                last_touched_at_utc = excluded.last_touched_at_utc,
                created_at_utc = coalesce(context_nodes.created_at_utc, excluded.created_at_utc),
                updated_at_utc = excluded.updated_at_utc,
                metadata_json = excluded.metadata_json
            """,
            (
                node["node_key"],
                node["kind"],
                node["scope_kind"],
                node.get("scope_key"),
                node.get("parent_node_key"),
                node.get("source_run_id"),
                node.get("source_case_key"),
                node.get("source_hypothesis_key"),
                node["title"],
                node["abstract_markdown"],
                json.dumps(node.get("overview", {}), sort_keys=True),
                node.get("detail_artifact_path"),
                node.get("detail_artifact_sha256"),
                node.get("status"),
                float(node.get("importance") or 0.0),
                float(node.get("hotness") or 0.0),
                int(node.get("touch_count") or 0),
                node.get("last_touched_at_utc"),
                node["created_at_utc"],
                node["updated_at_utc"],
                json.dumps(node.get("metadata", {}), sort_keys=True),
            ),
        )
        self._upsert_context_fts(node)
        self.conn.commit()
        return self.load_context_node(node["node_key"]) or node

    def upsert_context_edge(self, edge: Dict[str, Any]) -> Dict[str, Any]:
        self._execute(
            """
            insert into context_edges(
                edge_key, src_node_key, dst_node_key, relation_type, weight, reason, source_run_id, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(edge_key) do update set
                weight = excluded.weight,
                reason = excluded.reason,
                source_run_id = excluded.source_run_id,
                created_at_utc = excluded.created_at_utc
            """,
            (
                edge["edge_key"],
                edge["src_node_key"],
                edge["dst_node_key"],
                edge["relation_type"],
                edge.get("weight"),
                edge.get("reason"),
                edge.get("source_run_id"),
                edge["created_at_utc"],
            ),
        )
        self.conn.commit()
        return edge

    def touch_context_nodes(self, node_keys: Sequence[str], now_utc: str | None = None) -> None:
        keys = [str(item).strip() for item in node_keys if str(item).strip()]
        if not keys:
            return
        now = now_utc or utc_timestamp()
        placeholders = ",".join("?" for _ in keys)
        self._execute(
            f"""
            update context_nodes
            set touch_count = touch_count + 1,
                hotness = hotness + 0.5,
                last_touched_at_utc = ?,
                updated_at_utc = ?
            where node_key in ({placeholders})
            """,
            [now, now, *keys],
        )
        self.conn.commit()

    def sync_alpha_lab_context(self, alpha_lab_pack: Dict[str, Any]) -> None:
        if not isinstance(alpha_lab_pack, dict) or not alpha_lab_pack.get("enabled", True):
            return
        lab_run_key = str(alpha_lab_pack.get("lab_run_key") or "").strip()
        if not lab_run_key:
            return
        run_node = alpha_lab_run_node(alpha_lab_pack)
        self.upsert_context_node(run_node)
        sleeve_book = self.load_deployment_sleeves_by_ids(
            [str(row.get("sleeve_id") or "").strip() for row in list(alpha_lab_pack.get("sleeves") or [])]
        )
        latest_research = alpha_lab_pack.get("latest_research")
        if isinstance(latest_research, dict) and latest_research.get("research_key"):
            research_node = alpha_research_run_node(latest_research, parent_node_key=run_node["node_key"])
            self.upsert_context_node(research_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=run_node["node_key"],
                    dst_node_key=research_node["node_key"],
                    relation_type="updates",
                    source_run_id=lab_run_key,
                    reason="alpha_lab_latest_research",
                )
            )
        candidate_lookup: Dict[str, Dict[str, Any]] = {}
        for candidate_row in list(alpha_lab_pack.get("candidates") or []):
            candidate_id = str(candidate_row.get("candidate_id") or candidate_row.get("candidate_key") or "").strip()
            if not candidate_id:
                continue
            candidate_payload = {**dict(candidate_row), "source_run_id": lab_run_key}
            candidate_node = alpha_candidate_node(candidate_payload, parent_node_key=run_node["node_key"])
            self.upsert_context_node(candidate_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=run_node["node_key"],
                    dst_node_key=candidate_node["node_key"],
                    relation_type="tests",
                    source_run_id=lab_run_key,
                    reason="alpha_lab_candidate",
                )
            )
            candidate_lookup[candidate_id] = candidate_node
        for sleeve_row in list(alpha_lab_pack.get("sleeves") or []):
            sleeve_id = str(sleeve_row.get("sleeve_id") or "").strip()
            candidate_id = str(sleeve_row.get("candidate_id") or "").strip()
            if not sleeve_id:
                continue
            sleeve_payload = {**dict(sleeve_row), "source_run_id": lab_run_key}
            sleeve_node = alpha_sleeve_node(
                sleeve_payload,
                parent_node_key=run_node["node_key"],
                deployment_book=sleeve_book.get(sleeve_id),
            )
            self.upsert_context_node(sleeve_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=run_node["node_key"],
                    dst_node_key=sleeve_node["node_key"],
                    relation_type="updates",
                    source_run_id=lab_run_key,
                    reason="alpha_lab_sleeve",
                )
            )
            candidate_node = candidate_lookup.get(candidate_id)
            if candidate_node is not None:
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=sleeve_node["node_key"],
                        dst_node_key=candidate_node["node_key"],
                        relation_type="derived_from",
                        source_run_id=lab_run_key,
                        reason="sleeve_candidate_link",
                    )
                )

    def _alpha_lab_sync_exists(self, sync_key: str) -> bool:
        row = self._execute(
            "select 1 from alpha_lab_sync_log where sync_key = ? limit 1",
            (sync_key,),
        ).fetchone()
        return row is not None

    def _record_alpha_lab_sync(self, *, sync_key: str, sync_kind: str, reference_key: str) -> None:
        self._execute(
            """
            insert or replace into alpha_lab_sync_log(sync_key, sync_kind, reference_key, created_at_utc)
            values (?, ?, ?, ?)
            """,
            (sync_key, sync_kind, reference_key, utc_timestamp()),
        )
        self.conn.commit()

    def _alpha_lab_candidate_title(self, row: Dict[str, Any]) -> str:
        candidate_id = str(row.get("candidate_id") or row.get("candidate_key") or "").strip()
        indicator_type = str(row.get("indicator_type") or "unknown")
        timeframe = str(row.get("timeframe") or "")
        approach_side = str(row.get("approach_side") or "")
        if candidate_id:
            return f"Alpha Sleeve Thesis | {candidate_id}"
        return f"Alpha Sleeve Thesis | {indicator_type} {timeframe} {approach_side}".strip()

    def _alpha_lab_candidate_thesis(self, row: Dict[str, Any]) -> str:
        indicator_type = str(row.get("indicator_type") or "unknown")
        timeframe = str(row.get("timeframe") or "")
        approach_side = str(row.get("approach_side") or "")
        predicate_summary = str(row.get("predicate_summary") or "unconditional")
        return (
            f"{indicator_type} {timeframe} {approach_side} event-conditioned strategy conditioned on "
            f"{predicate_summary} remains a viable sleeve only while deterministic replay continues to validate it."
        ).strip()

    def _alpha_lab_summary_sync_key(self, *, alpha_lab_pack: Dict[str, Any], latest_research: Dict[str, Any]) -> str:
        request = dict(latest_research.get("request") or {})
        promotions = sorted(
            str(row.get("candidate_key") or row.get("candidate_id") or "").strip()
            for row in list(latest_research.get("promotions") or [])
            if str(row.get("candidate_key") or row.get("candidate_id") or "").strip()
        )
        retirement_rows = [
            {
                "candidate_key": str(row.get("candidate_key") or row.get("candidate_id") or "").strip(),
                "reason": str(row.get("reason") or "").strip(),
            }
            for row in list(latest_research.get("retirement_updates") or [])
            if str(row.get("candidate_key") or row.get("candidate_id") or "").strip()
        ]
        retirements = sorted(retirement_rows, key=canonical_json)
        rejected_rows = [
            {
                "indicator_type": str(row.get("indicator_type") or "").strip(),
                "timeframe": str(row.get("timeframe") or "").strip(),
                "approach_side": str(row.get("approach_side") or "").strip(),
                "predicate_summary": str(row.get("predicate_summary") or "").strip(),
                "reason": str(row.get("reason") or "").strip(),
            }
            for row in list(latest_research.get("rejected_candidates") or [])
            if any(
                str(row.get(field) or "").strip()
                for field in ("indicator_type", "timeframe", "approach_side", "predicate_summary", "reason")
            )
        ]
        rejected = sorted(rejected_rows, key=canonical_json)
        ablations = sorted(
            str(row.get("summary") or "").strip()
            for row in list(latest_research.get("ablations") or [])
            if str(row.get("summary") or "").strip()
        )
        signature = sha256_text(
            canonical_json(
                {
                    "request_title": str(request.get("title") or "Alpha Lab Research"),
                    "validation_state": str(alpha_lab_pack.get("validation_state") or ""),
                    "actionability": str(alpha_lab_pack.get("actionability") or ""),
                    "promotions": promotions,
                    "retirements": retirements,
                    "rejected": rejected,
                    "ablations": ablations,
                }
            )
        )
        return stable_key("alpha_lab_research_summary", signature)

    def _alpha_lab_candidate_sync_key(self, *, candidate_id: str, status: str) -> str:
        return stable_key("alpha_lab_promotion_post", candidate_id, status)

    def _alpha_lab_note_sync_key(self, *, prefix: str, rows: List[Dict[str, Any]], fields: tuple[str, ...]) -> str:
        signature = sha256_text(
            canonical_json(
                sorted(
                    [
                        {
                            field: str(row.get(field) or "").strip()
                            for field in fields
                        }
                        for row in rows
                    ],
                    key=canonical_json,
                )
            )
        )
        return stable_key(prefix, signature)

    def sync_alpha_lab_promotion_review_event(
        self,
        *,
        run_id: str | None,
        alpha_lab_pack: Dict[str, Any],
    ) -> None:
        if not isinstance(alpha_lab_pack, dict) or not alpha_lab_pack.get("enabled", True):
            return
        latest_research = dict(alpha_lab_pack.get("latest_research") or {})
        research_key = str(latest_research.get("research_key") or "").strip()
        if not research_key:
            return
        promotion_rows = list(latest_research.get("promotions") or [])
        if not promotion_rows:
            return
        request = dict(latest_research.get("request") or {})
        request_title = str(request.get("title") or "Alpha Lab Research")
        candidate_lookup = {
            str(row.get("candidate_id") or row.get("candidate_key") or "").strip(): dict(row)
            for row in list(alpha_lab_pack.get("candidates") or [])
            if str(row.get("candidate_id") or row.get("candidate_key") or "").strip()
        }
        sleeve_lookup = {
            str(row.get("candidate_id") or "").strip(): dict(row)
            for row in list(alpha_lab_pack.get("sleeves") or [])
            if str(row.get("candidate_id") or "").strip()
        }
        promotion_event_sync_key = self._alpha_lab_note_sync_key(
            prefix="alpha_lab_promotion_review_event",
            rows=promotion_rows,
            fields=("candidate_key", "indicator_type", "timeframe", "approach_side", "predicate_summary"),
        )
        if self._alpha_lab_sync_exists(promotion_event_sync_key):
            return
        promotion_lines = []
        for row in promotion_rows[:6]:
            candidate_id = str(row.get("candidate_key") or "").strip()
            candidate_row = dict(candidate_lookup.get(candidate_id) or row)
            sleeve_row = dict(sleeve_lookup.get(candidate_id) or {})
            promotion_lines.append(
                (
                    f"- {candidate_row.get('indicator_type')} {candidate_row.get('timeframe')} "
                    f"{candidate_row.get('approach_side')} | {candidate_row.get('predicate_summary') or 'unconditional'} "
                    f"| state {sleeve_row.get('promotion_state') or 'candidate_ready'}"
                )
            )
        self.record_operator_review_required(
            run_id=run_id,
            title=f"Alpha Lab Promotions Need Review | {request_title}",
            review_kind="alpha_lab_promotion_review",
            body_markdown="\n".join(
                [
                    str(latest_research.get("summary") or "").strip(),
                    "",
                    f"Research key: {research_key}",
                    f"Promotion count: {len(promotion_rows)}",
                    "",
                    "Top promotions:",
                    *promotion_lines,
                ]
            ).strip(),
            payload={
                "research_key": research_key,
                "request_title": request_title,
                "promotion_count": len(promotion_rows),
                "candidate_ids": [
                    str(row.get("candidate_key") or "").strip()
                    for row in promotion_rows
                    if str(row.get("candidate_key") or "").strip()
                ],
                "lab_run_key": alpha_lab_pack.get("lab_run_key"),
                "validation_state": alpha_lab_pack.get("validation_state"),
            },
        )
        self._record_alpha_lab_sync(
            sync_key=promotion_event_sync_key,
            sync_kind="promotion_review_event",
            reference_key=research_key,
        )

    def _alpha_lab_upsert_hypothesis(
        self,
        *,
        run_id: str,
        row: Dict[str, Any],
        status: str,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> str:
        support = [
            f"expectancy {float(row.get('expectancy_bps') or 0.0):.1f} bps",
            f"recent expectancy {float(row.get('recent_expectancy_bps') or 0.0):.1f} bps",
            f"event count {int(row.get('event_count') or 0)}",
            f"predicate {str(row.get('predicate_summary') or 'unconditional')}",
            f"judge prior {float(row.get('judge_prior_score') or 0.0):.3f}",
            f"historical reward mean {float(row.get('historical_reward_mean') or 0.0):.3f}",
        ]
        counter = [
            f"drift {str(row.get('drift_status') or 'unknown')}",
            f"tail_10 {float(row.get('tail_10_bps') or 0.0):.1f} bps",
        ]
        instrument_expression = dict(row.get("instrument_expression") or {})
        primary_instrument = str(instrument_expression.get("primary_instrument") or "primary_perp").strip() or "primary_perp"
        optional_instruments = [
            str(item).strip()
            for item in list(instrument_expression.get("optional_instruments") or [])
            if str(item).strip()
        ]
        expression_preferences = [
            str(row.get("predicate_summary") or "unconditional"),
            f"{str(row.get('approach_side') or 'from_above')} conditional expression",
            primary_instrument,
        ]
        venue_scope = list(dict.fromkeys([primary_instrument, *optional_instruments]))
        return self.upsert_hypothesis(
            run_id=run_id,
            title=self._alpha_lab_candidate_title(row),
            thesis=self._alpha_lab_candidate_thesis(row),
            venue_scope=venue_scope or [primary_instrument],
            expression_preferences=expression_preferences,
            confidence=max(0.0, min(1.0, float(row.get("significance_score") or 0.0))),
            novelty=max(0.0, min(1.0, abs(float(row.get("edge_lift_bps") or 0.0)) / 25.0)),
            urgency=max(0.0, min(1.0, float(row.get("support_ratio") or 0.0))),
            support=support,
            counter=counter,
            next_review_at_utc=None,
            status=status,
            truth_anchor=truth_anchor,
        )

    def _link_alpha_hypothesis(
        self,
        *,
        hypothesis_key: str,
        research_key: str | None,
        candidate_id: str | None,
        sleeve_id: str | None,
        source_run_id: str,
    ) -> None:
        hypothesis_node_key = context_node_key("hypothesis", hypothesis_key)
        if research_key:
            research_node_key = context_node_key("alpha_research_run", research_key)
            if self.load_context_node(research_node_key) is not None:
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=research_node_key,
                        dst_node_key=hypothesis_node_key,
                        relation_type="updates",
                        source_run_id=source_run_id,
                        reason="alpha_lab_hypothesis",
                    )
                )
        if candidate_id:
            candidate_node_key = context_node_key("alpha_candidate", candidate_id)
            if self.load_context_node(candidate_node_key) is not None:
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=candidate_node_key,
                        dst_node_key=hypothesis_node_key,
                        relation_type="supports",
                        source_run_id=source_run_id,
                        reason="alpha_candidate_hypothesis",
                    )
                )
        if sleeve_id:
            sleeve_node_key = context_node_key("alpha_sleeve", sleeve_id)
            if self.load_context_node(sleeve_node_key) is not None:
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=sleeve_node_key,
                        dst_node_key=hypothesis_node_key,
                        relation_type="expresses",
                        source_run_id=source_run_id,
                        reason="alpha_sleeve_hypothesis",
                    )
                )

    def sync_alpha_lab_research_memory(
        self,
        *,
        run_id: str,
        alpha_lab_pack: Dict[str, Any],
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(alpha_lab_pack, dict) or not alpha_lab_pack.get("enabled", True):
            return
        latest_research = dict(alpha_lab_pack.get("latest_research") or {})
        research_key = str(latest_research.get("research_key") or "").strip()
        if not research_key:
            return
        request = dict(latest_research.get("request") or {})
        request_title = str(request.get("title") or "Alpha Lab Research")
        candidate_lookup = {
            str(row.get("candidate_id") or row.get("candidate_key") or "").strip(): dict(row)
            for row in list(alpha_lab_pack.get("candidates") or [])
            if str(row.get("candidate_id") or row.get("candidate_key") or "").strip()
        }
        sleeve_lookup = {
            str(row.get("candidate_id") or "").strip(): dict(row)
            for row in list(alpha_lab_pack.get("sleeves") or [])
            if str(row.get("candidate_id") or "").strip()
        }

        summary_sync_key = self._alpha_lab_summary_sync_key(alpha_lab_pack=alpha_lab_pack, latest_research=latest_research)
        if not self._alpha_lab_sync_exists(summary_sync_key):
            loop_discipline = dict(latest_research.get("loop_discipline") or {})
            research_charter = dict(latest_research.get("research_charter") or {})
            promotion_lines = [
                f"- promote {row.get('indicator_type')} {row.get('timeframe')} {row.get('approach_side')} | {row.get('predicate_summary')}"
                for row in list(latest_research.get("promotions") or [])[:4]
            ]
            retirement_lines = [
                f"- retire {row.get('indicator_type')} {row.get('timeframe')} {row.get('approach_side')} | {row.get('predicate_summary')}"
                for row in list(latest_research.get("retirement_updates") or [])[:3]
            ]
            rejected_lines = [
                f"- reject {row.get('indicator_type')} {row.get('timeframe')} {row.get('approach_side')} | {row.get('predicate_summary')} | {row.get('reason')}"
                for row in list(latest_research.get("rejected_candidates") or [])[:3]
            ]
            sections = [
                str(latest_research.get("summary") or ""),
                "",
                f"Charter: {str(research_charter.get('objective') or '').strip()}",
                (
                    f"Loop discipline: kept {int(loop_discipline.get('keep_candidate_count') or 0)}, "
                    f"discarded {int(loop_discipline.get('discard_candidate_count') or 0)}, "
                    f"retired {int(loop_discipline.get('retirement_count') or 0)}."
                ),
                "",
                "Promotions:" if promotion_lines else "",
                "\n".join(promotion_lines),
                "",
                "Retirements:" if retirement_lines else "",
                "\n".join(retirement_lines),
                "",
                "Rejected Branches:" if rejected_lines else "",
                "\n".join(rejected_lines),
            ]
            self.add_forum_post(
                run_id=run_id,
                round_name="alpha_lab_research",
                role="alpha_lab",
                post_type="research_summary",
                hypothesis_key=None,
                title=f"Alpha Lab Research | {request_title}",
                body_markdown="\n".join(line for line in sections if line != ""),
                confidence=None,
                novelty=None,
                urgency=None,
                cited_sources=[],
                questions=[],
            )
            self._record_alpha_lab_sync(
                sync_key=summary_sync_key,
                sync_kind="research_summary",
                reference_key=research_key,
            )
        self.record_study_event(
            event_key=stable_key("alpha_lab_research_study", research_key),
            event_kind="alpha_lab_research_summary",
            source_run_id=run_id,
            scope_kind="alpha_lab_research",
            scope_key=research_key,
            variant_key=str(((latest_research.get("program_boundary") or {}).get("planner")) or ""),
            title=f"Alpha Lab Research | {request_title}",
            metrics={
                "promotion_count": len(list(latest_research.get("promotions") or [])),
                "retirement_count": len(list(latest_research.get("retirement_updates") or [])),
                "rejected_candidate_count": len(list(latest_research.get("rejected_candidates") or [])),
                "ablation_count": len(list(latest_research.get("ablations") or [])),
                "keep_candidate_count": int(((latest_research.get("loop_discipline") or {}).get("keep_candidate_count") or 0)),
                "discard_candidate_count": int(((latest_research.get("loop_discipline") or {}).get("discard_candidate_count") or 0)),
            },
            payload={
                "summary": latest_research.get("summary"),
                "request": dict(request),
                "research_charter": dict(latest_research.get("research_charter") or {}),
                "program_boundary": dict(latest_research.get("program_boundary") or {}),
                "loop_discipline": dict(latest_research.get("loop_discipline") or {}),
                "promotions": list(latest_research.get("promotions") or []),
                "retirement_updates": list(latest_research.get("retirement_updates") or []),
                "rejected_candidates": list(latest_research.get("rejected_candidates") or []),
                "ablations": list(latest_research.get("ablations") or []),
                "truth_anchor": dict(truth_anchor or {}),
            },
        )

        promotion_rows = list(latest_research.get("promotions") or [])
        self.sync_alpha_lab_promotion_review_event(run_id=run_id, alpha_lab_pack=alpha_lab_pack)

        for promotion_row in promotion_rows:
            candidate_id = str(promotion_row.get("candidate_key") or "").strip()
            if not candidate_id:
                continue
            candidate_row = dict(candidate_lookup.get(candidate_id) or promotion_row)
            sleeve_row = dict(sleeve_lookup.get(candidate_id) or {})
            status = "open" if str(sleeve_row.get("promotion_state") or "") == "promoted" else "watch"
            hypothesis_key = self._alpha_lab_upsert_hypothesis(
                run_id=run_id,
                row={**candidate_row, **promotion_row},
                status=status,
                truth_anchor=truth_anchor,
            )
            self._link_alpha_hypothesis(
                hypothesis_key=hypothesis_key,
                research_key=research_key,
                candidate_id=candidate_id,
                sleeve_id=str(sleeve_row.get("sleeve_id") or "").strip() or None,
                source_run_id=run_id,
            )
            sync_key = self._alpha_lab_candidate_sync_key(candidate_id=candidate_id, status=status)
            if self._alpha_lab_sync_exists(sync_key):
                continue
            self.add_forum_post(
                run_id=run_id,
                round_name="alpha_lab_research",
                role="alpha_lab",
                post_type="candidate_thesis",
                hypothesis_key=hypothesis_key,
                title=f"Deployable Alpha Sleeve | {candidate_id}",
                body_markdown=(
                    f"{self._alpha_lab_candidate_thesis({**candidate_row, **promotion_row})}\n\n"
                    f"Promotion state: {str(sleeve_row.get('promotion_state') or 'challenger')}.\n"
                    f"Expectancy: {float(candidate_row.get('expectancy_bps') or 0.0):.1f} bps.\n"
                    f"Recent expectancy: {float(candidate_row.get('recent_expectancy_bps') or 0.0):.1f} bps.\n"
                    f"Predicate: {str(candidate_row.get('predicate_summary') or 'unconditional')}.\n"
                    f"Judge prior: {float(candidate_row.get('judge_prior_score') or 0.0):.3f}.\n"
                    f"Historical reward mean: {float(candidate_row.get('historical_reward_mean') or 0.0):.3f}."
                ),
                confidence=float(candidate_row.get("significance_score") or 0.0),
                novelty=max(0.0, min(1.0, abs(float(candidate_row.get("edge_lift_bps") or 0.0)) / 25.0)),
                urgency=max(0.0, min(1.0, float(candidate_row.get("support_ratio") or 0.0))),
                cited_sources=[],
                questions=[],
            )
            self._record_alpha_lab_sync(
                sync_key=sync_key,
                sync_kind="candidate_thesis",
                reference_key=candidate_id,
            )

        for retirement_row in list(latest_research.get("retirement_updates") or []):
            candidate_id = str(retirement_row.get("candidate_key") or "").strip()
            if not candidate_id:
                continue
            candidate_row = dict(candidate_lookup.get(candidate_id) or retirement_row)
            hypothesis_key = self._alpha_lab_upsert_hypothesis(
                run_id=run_id,
                row={**candidate_row, **retirement_row},
                status="closed",
                truth_anchor=truth_anchor,
            )
            self._link_alpha_hypothesis(
                hypothesis_key=hypothesis_key,
                research_key=research_key,
                candidate_id=candidate_id,
                sleeve_id=None,
                source_run_id=run_id,
            )

        memory_notes: List[Dict[str, Any]] = []
        retirement_rows = list(latest_research.get("retirement_updates") or [])
        if retirement_rows:
            sync_key = self._alpha_lab_note_sync_key(
                prefix="alpha_lab_retirement_note",
                rows=retirement_rows,
                fields=("candidate_key", "candidate_id", "indicator_type", "timeframe", "approach_side", "predicate_summary", "reason"),
            )
            if not self._alpha_lab_sync_exists(sync_key):
                memory_notes.append(
                    {
                        "scope": "alpha_lab",
                        "title": f"Alpha Lab Retirements | {request_title}",
                        "body_markdown": "\n".join(
                            [
                                "Retired candidates:",
                                *[
                                    (
                                        f"- {row.get('indicator_type')} {row.get('timeframe')} {row.get('approach_side')} | "
                                        f"{row.get('predicate_summary')} | reason {row.get('reason')}"
                                    )
                                    for row in retirement_rows[:6]
                                ],
                            ]
                        ),
                        "hypothesis_key": None,
                    }
                )
                self._record_alpha_lab_sync(
                    sync_key=sync_key,
                    sync_kind="retirement_note",
                    reference_key=research_key,
                )
        ablation_rows = list(latest_research.get("ablations") or [])
        if ablation_rows:
            sync_key = self._alpha_lab_note_sync_key(
                prefix="alpha_lab_ablation_note",
                rows=ablation_rows,
                fields=("summary", "indicator_type", "timeframe", "approach_side", "predicate_summary"),
            )
            if not self._alpha_lab_sync_exists(sync_key):
                memory_notes.append(
                    {
                        "scope": "alpha_lab",
                        "title": f"Alpha Lab Ablations | {request_title}",
                        "body_markdown": "\n".join(
                            [
                                "Most informative current ablations:",
                                *[
                                    f"- {row.get('summary')}"
                                    for row in ablation_rows[:6]
                                    if str(row.get("summary") or "").strip()
                                ],
                            ]
                        ),
                        "hypothesis_key": None,
                    }
                )
                self._record_alpha_lab_sync(
                    sync_key=sync_key,
                    sync_kind="ablation_note",
                    reference_key=research_key,
                )
        rejected_rows = list(latest_research.get("rejected_candidates") or [])
        if rejected_rows:
            sync_key = self._alpha_lab_note_sync_key(
                prefix="alpha_lab_rejection_note",
                rows=rejected_rows,
                fields=("indicator_type", "timeframe", "approach_side", "predicate_summary", "reason"),
            )
            if not self._alpha_lab_sync_exists(sync_key):
                diagnostics = dict((latest_research.get("scoreboard") or {}).get("search_diagnostics") or {})
                controller_summary = dict(diagnostics.get("search_controller") or {})
                diagnostic_line = (
                    f"Search evaluated {int(diagnostics.get('evaluated_predicate_count') or 0)} predicates, "
                    f"accepted {int(diagnostics.get('accepted_predicate_count') or 0)}."
                )
                if controller_summary:
                    diagnostic_line += (
                        f" Judge prior samples {int(controller_summary.get('sample_count') or 0)}, "
                        f"search nodes {int(controller_summary.get('node_count') or 0)}."
                    )
                memory_notes.append(
                    {
                        "scope": "alpha_lab",
                        "title": f"Alpha Lab Rejected Search Branches | {request_title}",
                        "body_markdown": "\n".join(
                            [
                                diagnostic_line,
                                "",
                                *[
                                    (
                                        f"- {row.get('indicator_type')} {row.get('timeframe')} {row.get('approach_side')} | "
                                        f"{row.get('predicate_summary')} | {row.get('reason')}"
                                    )
                                    for row in rejected_rows[:8]
                                ],
                            ]
                        ).strip(),
                        "hypothesis_key": None,
                    }
                )
                self._record_alpha_lab_sync(
                    sync_key=sync_key,
                    sync_kind="rejection_note",
                    reference_key=research_key,
                )
        if memory_notes:
            self.apply_memory_actions(
                run_id=run_id,
                memory_actions={"memory_notes": memory_notes},
                truth_anchor=truth_anchor,
            )

    def _link_case_alpha_lab_context(self, case_row: Dict[str, Any]) -> None:
        case_key = str(case_row.get("case_key") or "").strip()
        if not case_key:
            return
        scope = dict(case_row.get("scope") or {})
        event_focus = dict(scope.get("event_focus") or {})
        node_keys: List[str] = []
        candidate_id = str(event_focus.get("candidate_id") or scope.get("candidate_id") or "").strip()
        sleeve_id = str(event_focus.get("sleeve_id") or scope.get("sleeve_id") or "").strip()
        if candidate_id:
            node_keys.append(context_node_key("alpha_candidate", candidate_id))
        if sleeve_id:
            node_keys.append(context_node_key("alpha_sleeve", sleeve_id))
        for node_key in node_keys:
            if self.load_context_node(node_key) is None:
                continue
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", case_key),
                    dst_node_key=node_key,
                    relation_type="derived_from",
                    source_run_id=case_row.get("last_seen_run_id"),
                    reason="case_alpha_lab_scope",
                )
            )

    def load_context_node(self, node_key: str) -> Dict[str, Any] | None:
        row = self._execute("select * from context_nodes where node_key = ? limit 1", (node_key,)).fetchone()
        return self._context_node_row(row)

    def load_related_context(
        self,
        node_key: str,
        *,
        relation_types: Sequence[str] | None = None,
        limit: int = 24,
    ) -> List[Dict[str, Any]]:
        relation_sql = ""
        if relation_types:
            placeholders = ",".join("?" for _ in relation_types)
            relation_sql = f" and e.relation_type in ({placeholders})"
        rows = self._execute(
            f"""
            select distinct n.*
            from context_edges e
            join context_nodes n
              on n.node_key = case
                  when e.src_node_key = ? then e.dst_node_key
                  else e.src_node_key
              end
            where (e.src_node_key = ? or e.dst_node_key = ?)
            {relation_sql}
            order by n.updated_at_utc desc
            limit ?
            """,
            [node_key, node_key, node_key, *([] if not relation_types else relation_types), limit],
        ).fetchall()
        return [
            self._context_node_row(row)
            for row in rows
            if self._context_node_row(row) is not None and not is_family_node(self._context_node_row(row) or {})
        ]

    def _purge_scope_context_families(self, scope_kind: str, scope_key: str) -> None:
        family_rows = self._execute(
            "select node_key from context_nodes where kind = ? and scope_kind = ? and scope_key = ?",
            (FAMILY_NODE_KIND, scope_kind, scope_key),
        ).fetchall()
        family_keys = [str(row["node_key"]) for row in family_rows]
        if not family_keys:
            return
        placeholders = ",".join("?" for _ in family_keys)
        self._execute(
            f"delete from context_edges where src_node_key in ({placeholders}) or dst_node_key in ({placeholders})",
            [*family_keys, *family_keys],
        )
        self._execute(
            f"delete from context_nodes_fts where node_key in ({placeholders})",
            family_keys,
        )
        self._execute(
            f"delete from context_nodes where node_key in ({placeholders})",
            family_keys,
        )
        self.conn.commit()

    def _refresh_scope_context_families(
        self,
        *,
        scope_kind: str,
        scope_key: str,
        nodes: Sequence[Dict[str, Any]],
    ) -> None:
        base_nodes = [node for node in nodes if not is_family_node(node)]
        self._purge_scope_context_families(scope_kind, scope_key)
        family_nodes, family_edges = build_scope_context_families(
            scope_kind=scope_kind,
            scope_key=scope_key,
            nodes=base_nodes,
        )
        for node in family_nodes:
            self.upsert_context_node(node)
        for edge in family_edges:
            self.upsert_context_edge(edge)

    def _load_scope_context_family_graph(self, scope_kind: str, scope_key: str) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        rows = self._execute(
            "select * from context_nodes where kind = ? and scope_kind = ? and scope_key = ? order by importance desc, hotness desc, updated_at_utc desc",
            (FAMILY_NODE_KIND, scope_kind, scope_key),
        ).fetchall()
        family_nodes = [self._context_node_row(row) for row in rows if self._context_node_row(row) is not None]
        family_keys = [str(node["node_key"]) for node in family_nodes if str(node.get("node_key") or "").strip()]
        if not family_keys:
            return [], []
        placeholders = ",".join("?" for _ in family_keys)
        edge_rows = self._execute(
            f"""
            select *
            from context_edges
            where relation_type in (?, ?)
              and (src_node_key in ({placeholders}) or dst_node_key in ({placeholders}))
            order by created_at_utc desc
            """,
            [FAMILY_MEMBER_EDGE, FAMILY_NEIGHBOR_EDGE, *family_keys, *family_keys],
        ).fetchall()
        edges = [self._context_edge_row(row) for row in edge_rows if self._context_edge_row(row) is not None]
        return family_nodes, edges

    def _load_scope_context_source_nodes(self, scope_kind: str, scope_key: str, *, limit: int = 64) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select *
            from context_nodes
            where kind != ?
              and scope_kind = ?
              and (scope_key = ? or source_case_key = ? or source_hypothesis_key = ?)
            order by updated_at_utc desc
            limit ?
            """,
            (FAMILY_NODE_KIND, scope_kind, scope_key, scope_key, scope_key, limit),
        ).fetchall()
        return [self._context_node_row(row) for row in rows if self._context_node_row(row) is not None]

    def _collapse_scope_family_duplicates(
        self,
        *,
        scope_kind: str,
        scope_key: str,
        nodes: Sequence[Dict[str, Any]],
        limit: int,
    ) -> List[Dict[str, Any]]:
        family_nodes, family_edges = self._load_scope_context_family_graph(scope_kind, scope_key)
        if not family_nodes or not family_edges:
            return list(nodes)[:limit]
        return collapse_nodes_by_family(nodes, family_edges, per_family_limit=2, limit=limit)

    def query_context(
        self,
        *,
        query_text: str | None = None,
        scope_kind: str | None = None,
        scope_key: str | None = None,
        kinds: Sequence[str] | None = None,
        anchor_node_key: str | None = None,
        relation_types: Sequence[str] | None = None,
        limit: int = 12,
        include_families: bool = False,
        collapse_family_duplicates: bool = True,
        retrieval_attribution: Dict[str, Any] | None = None,
    ) -> List[Dict[str, Any]]:
        params: List[Any] = []
        where: List[str] = []
        if scope_kind:
            where.append("scope_kind = ?")
            params.append(scope_kind)
        if scope_key:
            where.append("(scope_key = ? or source_case_key = ? or source_hypothesis_key = ?)")
            params.extend([scope_key, scope_key, scope_key])
        if not include_families and (not kinds or FAMILY_NODE_KIND not in kinds):
            where.append("kind != ?")
            params.append(FAMILY_NODE_KIND)
        if kinds:
            where.append("kind in (" + ",".join("?" for _ in kinds) + ")")
            params.extend(list(kinds))
        sql = "select * from context_nodes"
        if where:
            sql += " where " + " and ".join(where)
        sql += " order by updated_at_utc desc limit ?"
        params.append(max(limit * 6, 64))
        rows = self._execute(sql, params).fetchall()
        nodes = [self._context_node_row(row) for row in rows if self._context_node_row(row) is not None]
        related_keys: set[str] = set()
        if anchor_node_key:
            edge_rows = self._execute(
                "select * from context_edges where src_node_key = ? or dst_node_key = ?",
                (anchor_node_key, anchor_node_key),
            ).fetchall()
            for row in edge_rows:
                edge = self._context_edge_row(row) or {}
                if relation_types and edge.get("relation_type") not in relation_types:
                    continue
                related_keys.add(str(edge.get("src_node_key")))
                related_keys.add(str(edge.get("dst_node_key")))
        fts_scores: Dict[str, float] = {}
        query_value = str(query_text or "").strip()
        if query_value:
            fts_query = self._sanitize_fts_query(query_value)
            if fts_query:
                try:
                    fts_rows = self._execute(
                        "select node_key, bm25(context_nodes_fts) as score from context_nodes_fts where context_nodes_fts match ? limit ?",
                        (fts_query, max(limit * 8, 64)),
                    ).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []
                for row in fts_rows:
                    fts_scores[str(row["node_key"])] = float(-(row["score"] or 0.0))
        def score(node: Dict[str, Any]) -> tuple[float, float, str]:
            node_key = str(node.get("node_key") or "")
            fts_bonus = fts_scores.get(node_key, 0.0)
            related_bonus = 4.0 if node_key in related_keys else 0.0
            importance = float(node.get("importance") or 0.0)
            hotness = float(node.get("hotness") or 0.0) + (float(node.get("touch_count") or 0) * 0.15)
            return (
                fts_bonus + related_bonus + importance + hotness,
                float(node.get("hotness") or 0.0),
                str(node.get("updated_at_utc") or ""),
            )
        nodes = sorted(nodes, key=score, reverse=True)
        if query_value:
            nodes = [node for node in nodes if str(node.get("node_key") or "") in fts_scores or str(node.get("node_key") or "") in related_keys][:limit]
        elif anchor_node_key:
            nodes = [node for node in nodes if str(node.get("node_key") or "") == anchor_node_key or str(node.get("node_key") or "") in related_keys][:limit]
        else:
            nodes = nodes[:limit]
        if collapse_family_duplicates and scope_kind in {"case", "hypothesis"} and scope_key and not include_families:
            if scope_kind == "case":
                self._sync_case_context(scope_key)
            else:
                self._sync_hypothesis_context(scope_key)
            family_source_nodes = self._load_scope_context_source_nodes(scope_kind, scope_key, limit=max(limit * 8, 48))
            self._refresh_scope_context_families(scope_kind=scope_kind, scope_key=scope_key, nodes=family_source_nodes)
            nodes = self._collapse_scope_family_duplicates(
                scope_kind=scope_kind,
                scope_key=scope_key,
                nodes=nodes,
                limit=limit,
            )
        selected_node_keys = [str(node.get("node_key") or "") for node in nodes if str(node.get("node_key") or "").strip()]
        if retrieval_attribution is not None:
            self.record_memory_retrieval_event(
                source_kind=str(retrieval_attribution.get("source_kind") or "context_query"),
                query_text=query_value or None,
                scope_kind=scope_kind,
                scope_key=scope_key,
                anchor_node_key=anchor_node_key,
                relation_types=relation_types,
                kinds=kinds,
                result_node_keys=selected_node_keys,
                selected_node_keys=selected_node_keys,
                limit_count=limit,
                source_run_id=retrieval_attribution.get("source_run_id"),
                source_case_key=retrieval_attribution.get("source_case_key"),
                source_hypothesis_key=retrieval_attribution.get("source_hypothesis_key"),
                mandate_key=retrieval_attribution.get("mandate_key"),
                role_name=retrieval_attribution.get("role_name"),
                job_key=retrieval_attribution.get("job_key"),
            )
        if nodes:
            self.touch_context_nodes([str(node["node_key"]) for node in nodes], now_utc=utc_timestamp())
        return nodes

    def search_context_surface(
        self,
        *,
        query_text: str,
        scope_kind: str | None = None,
        scope_key: str | None = None,
        kinds: Sequence[str] | None = None,
        anchor_node_key: str | None = None,
        relation_types: Sequence[str] | None = None,
        limit: int = 12,
        include_families: bool = False,
    ) -> List[Dict[str, Any]]:
        rows = self.query_context(
            query_text=query_text,
            scope_kind=scope_kind,
            scope_key=scope_key,
            kinds=kinds,
            anchor_node_key=anchor_node_key,
            relation_types=relation_types,
            limit=limit,
            include_families=include_families,
            retrieval_attribution={"source_kind": "operator_search"},
        )
        results: List[Dict[str, Any]] = []
        for row in rows:
            abstract = str(row.get("abstract_markdown") or "").strip()
            results.append(
                {
                    "node_key": row.get("node_key"),
                    "kind": row.get("kind"),
                    "title": row.get("title"),
                    "scope_kind": row.get("scope_kind"),
                    "scope_key": row.get("scope_key"),
                    "status": row.get("status"),
                    "importance": row.get("importance"),
                    "hotness": row.get("hotness"),
                    "updated_at_utc": row.get("updated_at_utc"),
                    "detail_artifact_path": row.get("detail_artifact_path"),
                    "summary": excerpt(abstract, 240),
                    "metadata": dict(row.get("metadata") or {}),
                    "overview": dict(row.get("overview") or {}),
                }
            )
        return results

    def record_memory_retrieval_event(
        self,
        *,
        source_kind: str,
        query_text: str | None,
        scope_kind: str | None,
        scope_key: str | None,
        anchor_node_key: str | None,
        relation_types: Sequence[str] | None,
        kinds: Sequence[str] | None,
        result_node_keys: Sequence[str],
        selected_node_keys: Sequence[str],
        limit_count: int,
        source_run_id: str | None = None,
        source_case_key: str | None = None,
        source_hypothesis_key: str | None = None,
        mandate_key: str | None = None,
        role_name: str | None = None,
        job_key: str | None = None,
    ) -> str:
        created_at = utc_timestamp()
        result_keys = [str(item).strip() for item in result_node_keys if str(item).strip()]
        selected_keys = [str(item).strip() for item in selected_node_keys if str(item).strip()]
        retrieval_key = stable_key(
            source_kind,
            source_run_id or "",
            source_case_key or "",
            source_hypothesis_key or "",
            mandate_key or "",
            role_name or "",
            job_key or "",
            query_text or "",
            scope_kind or "",
            scope_key or "",
            anchor_node_key or "",
            canonical_json(result_keys),
            canonical_json(selected_keys),
            created_at,
            str(time.time_ns()),
        )
        self._execute(
            """
            insert into memory_retrieval_events(
                retrieval_key, source_kind, source_run_id, source_case_key, source_hypothesis_key,
                mandate_key, role_name, job_key, query_text, scope_kind, scope_key, anchor_node_key,
                relation_types_json, kinds_json, result_node_keys_json, selected_node_keys_json,
                limit_count, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                retrieval_key,
                source_kind,
                source_run_id,
                source_case_key,
                source_hypothesis_key,
                mandate_key,
                role_name,
                job_key,
                query_text,
                scope_kind,
                scope_key,
                anchor_node_key,
                canonical_json(list(relation_types or [])),
                canonical_json(list(kinds or [])),
                canonical_json(result_keys),
                canonical_json(selected_keys),
                max(1, int(limit_count)),
                created_at,
            ),
        )
        self.conn.commit()
        return retrieval_key

    def load_memory_retrieval_events(
        self,
        *,
        limit: int = 64,
        source_kind: str | None = None,
    ) -> List[Dict[str, Any]]:
        sql = "select * from memory_retrieval_events"
        params: List[Any] = []
        if source_kind:
            sql += " where source_kind = ?"
            params.append(source_kind)
        sql += " order by created_at_utc desc limit ?"
        params.append(max(1, int(limit)))
        rows = self._execute(sql, params).fetchall()
        return [
            {
                **dict(row),
                "relation_types": _loads_json(row["relation_types_json"], []),
                "kinds": _loads_json(row["kinds_json"], []),
                "result_node_keys": _loads_json(row["result_node_keys_json"], []),
                "selected_node_keys": _loads_json(row["selected_node_keys_json"], []),
            }
            for row in rows
        ]

    def load_case_context_graph(self, case_key: str, *, limit: int = 24) -> Dict[str, Any]:
        self._sync_case_context(case_key)
        anchor_key = context_node_key("case", case_key)
        direct_nodes = self.query_context(
            scope_kind="case",
            scope_key=case_key,
            limit=max(limit * 3, 32),
            collapse_family_duplicates=False,
            retrieval_attribution={"source_kind": "case_context_graph", "source_case_key": case_key},
        )
        related_nodes = self.load_related_context(anchor_key, limit=max(limit * 2, 16))
        seen: set[str] = set()
        nodes: List[Dict[str, Any]] = []
        for node in [self.load_context_node(anchor_key), *direct_nodes, *related_nodes]:
            if node is None:
                continue
            node_key = str(node.get("node_key") or "")
            if not node_key or node_key in seen:
                continue
            seen.add(node_key)
            nodes.append(node)
        self._refresh_scope_context_families(scope_kind="case", scope_key=case_key, nodes=nodes)
        family_nodes, family_edges = self._load_scope_context_family_graph("case", case_key)
        if not nodes:
            return {"scope_kind": "case", "scope_key": case_key, "nodes": [], "edges": [], "summary": build_context_summary_pack(family_nodes, edges=family_edges), "views": build_context_views(family_nodes, edges=family_edges)}
        all_nodes = [*nodes, *family_nodes]
        node_keys = [str(node["node_key"]) for node in all_nodes]
        placeholders = ",".join("?" for _ in node_keys)
        edge_rows = self._execute(
            f"""
            select *
            from context_edges
            where src_node_key in ({placeholders}) or dst_node_key in ({placeholders})
            order by created_at_utc desc
            """,
            [*node_keys, *node_keys],
        ).fetchall()
        edges = [self._context_edge_row(row) for row in edge_rows if self._context_edge_row(row) is not None]
        edge_keys = {str(edge.get("edge_key") or "") for edge in edges}
        merged_edges = edges + [edge for edge in family_edges if str(edge.get("edge_key") or "") not in edge_keys]
        graph = trim_context_graph(all_nodes, merged_edges, node_limit=limit)
        graph.update({"scope_kind": "case", "scope_key": case_key})
        return graph

    def load_hypothesis_context_graph(self, hypothesis_key: str, *, limit: int = 24) -> Dict[str, Any]:
        self._sync_hypothesis_context(hypothesis_key)
        anchor_key = context_node_key("hypothesis", hypothesis_key)
        direct_nodes = self.query_context(
            scope_kind="hypothesis",
            scope_key=hypothesis_key,
            limit=max(limit * 3, 24),
            collapse_family_duplicates=False,
            retrieval_attribution={"source_kind": "hypothesis_context_graph", "source_hypothesis_key": hypothesis_key},
        )
        related_nodes = self.load_related_context(anchor_key, limit=max(limit * 2, 16))
        seen: set[str] = set()
        nodes: List[Dict[str, Any]] = []
        for node in [self.load_context_node(anchor_key), *direct_nodes, *related_nodes]:
            if node is None:
                continue
            node_key = str(node.get("node_key") or "")
            if not node_key or node_key in seen:
                continue
            seen.add(node_key)
            nodes.append(node)
        self._refresh_scope_context_families(scope_kind="hypothesis", scope_key=hypothesis_key, nodes=nodes)
        family_nodes, family_edges = self._load_scope_context_family_graph("hypothesis", hypothesis_key)
        if not nodes:
            return {"scope_kind": "hypothesis", "scope_key": hypothesis_key, "nodes": [], "edges": [], "summary": build_context_summary_pack(family_nodes, edges=family_edges), "views": build_context_views(family_nodes, edges=family_edges)}
        all_nodes = [*nodes, *family_nodes]
        node_keys = [str(node["node_key"]) for node in all_nodes]
        placeholders = ",".join("?" for _ in node_keys)
        edge_rows = self._execute(
            f"select * from context_edges where src_node_key in ({placeholders}) or dst_node_key in ({placeholders}) order by created_at_utc desc",
            [*node_keys, *node_keys],
        ).fetchall()
        edges = [self._context_edge_row(row) for row in edge_rows if self._context_edge_row(row) is not None]
        edge_keys = {str(edge.get("edge_key") or "") for edge in edges}
        merged_edges = edges + [edge for edge in family_edges if str(edge.get("edge_key") or "") not in edge_keys]
        graph = trim_context_graph(all_nodes, merged_edges, node_limit=limit)
        graph.update({"scope_kind": "hypothesis", "scope_key": hypothesis_key})
        return graph

    def record_context_snapshot(
        self,
        *,
        scope_kind: str,
        scope_key: str,
        source_run_id: str | None,
        snapshot_json_path: Path,
        snapshot_sha256: str,
        summary: Dict[str, Any],
    ) -> None:
        snapshot_key = stable_key("context_snapshot", scope_kind, scope_key, snapshot_sha256[:16], max_slug_len=56)
        self._execute(
            """
            insert or replace into context_spine_snapshots(
                snapshot_key, scope_kind, scope_key, source_run_id, snapshot_json_path,
                snapshot_sha256, summary_json, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_key,
                scope_kind,
                scope_key,
                source_run_id,
                str(snapshot_json_path),
                snapshot_sha256,
                json.dumps(summary, sort_keys=True),
                utc_timestamp(),
            ),
        )
        self.conn.commit()

    def backfill_context_spine(self) -> None:
        for row in self.load_active_cases(limit=64, statuses=["open", "watch", "sleeping", "escalated"]):
            self._sync_case_node(row)
        for row in self._execute(
            "select * from hypotheses where status in ('open','watch','proposal') order by updated_at_utc desc limit 128"
        ).fetchall():
            self._sync_hypothesis_node(dict(row))
        for row in self.load_recent_case_reports(limit=64):
            self._upsert_case_report_context(row)
        for row in self.load_recent_analysis_reports(limit=128):
            self._upsert_analysis_report_context(row)
        for row in self.load_recent_process_reports(limit=64):
            self._upsert_process_report_context(row)
        for row in self.load_recent_frontier_reports(limit=64):
            self._upsert_frontier_report_context(row)
        for row in self.load_recent_proposals(limit=128):
            self._upsert_proposal_context(row)
        for row in self.load_open_forecast_contracts(limit=128):
            self._upsert_forecast_contract_context(row)
        for row in self.list_indicator_requests(statuses=["proposed", "approved", "planned"], limit=128):
            self._upsert_indicator_request_context(row)
        for row in self._execute(
            "select * from event_log order by created_at_utc desc limit 128"
        ).fetchall():
            self._upsert_event_context({**dict(row), "payload": _loads_json(row["payload_json"], {})})
        for row in self._execute(
            "select * from memory_notes where active = 1 order by created_at_utc desc limit 128"
        ).fetchall():
            self._upsert_memory_note_context(dict(row))
        for row in self._execute(
            "select * from docket_items order by updated_at_utc desc limit 128"
        ).fetchall():
            self._upsert_docket_item_context(dict(row))

    def _sync_case_node(self, case_row: Dict[str, Any]) -> None:
        node = case_node(case_row)
        self.upsert_context_node(node)
        case_key = str(case_row["case_key"])
        for hypothesis_key in case_row.get("linked_hypotheses", []) or []:
            if not self.hypothesis_exists(str(hypothesis_key)):
                continue
            hypothesis = self._execute(
                "select * from hypotheses where hypothesis_key = ?",
                (str(hypothesis_key),),
            ).fetchone()
            if hypothesis is None:
                continue
            self._sync_hypothesis_node(dict(hypothesis))
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", str(hypothesis_key)),
                    relation_type="contains",
                    source_run_id=case_row.get("last_seen_run_id"),
                    reason="linked_hypothesis",
                )
            )
        self.touch_context_nodes([node["node_key"]], now_utc=case_row.get("updated_at_utc") or utc_timestamp())

    def _sync_hypothesis_node(self, hypothesis_row: Dict[str, Any]) -> None:
        node = hypothesis_node(hypothesis_row)
        self.upsert_context_node(node)

    def _sync_case_context(self, case_key: str) -> None:
        case_row = self.load_case(case_key)
        if case_row is None:
            return
        self._sync_case_node(case_row)
        self._link_case_alpha_lab_context(case_row)
        for row in self.load_case_hypotheses(case_key, limit=24):
            self._sync_hypothesis_node(row)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", case_key),
                    dst_node_key=context_node_key("hypothesis", row["hypothesis_key"]),
                    relation_type="contains",
                    source_run_id=row.get("last_seen_run_id"),
                    reason="case_hypothesis",
                )
            )
        for row in self.load_case_events(case_key, limit=32):
            self._upsert_event_context({**row, "payload": _loads_json(row["payload_json"], {})})
        for row in self.load_case_research_jobs(case_key, limit=32):
            self._upsert_research_job_context(row)
        for row in self.load_recent_case_reports(limit=64):
            if str(row.get("case_key") or "") == case_key:
                self._upsert_case_report_context(row)
        for row in self.load_recent_analysis_reports(limit=64):
            if str(row.get("case_key") or "") == case_key:
                self._upsert_analysis_report_context(row)

    def _sync_hypothesis_context(self, hypothesis_key: str) -> None:
        row = self._execute(
            "select * from hypotheses where hypothesis_key = ?",
            (hypothesis_key,),
        ).fetchone()
        if row is None:
            return
        self._sync_hypothesis_node(dict(row))
        analysis_rows = self._execute(
            "select * from analysis_reports where hypothesis_key = ? order by created_at_utc desc limit 32",
            (hypothesis_key,),
        ).fetchall()
        for analysis_row in analysis_rows:
            self._upsert_analysis_report_context(self._analysis_report_payload(analysis_row))
        contract_rows = self._execute(
            "select * from forecast_contracts where hypothesis_key = ? order by updated_at_utc desc limit 32",
            (hypothesis_key,),
        ).fetchall()
        for contract_row in contract_rows:
            payload = self._forecast_contract_row(contract_row)
            if payload is not None:
                self._upsert_forecast_contract_context(payload)

    def _upsert_case_report_context(self, report_row: Dict[str, Any]) -> None:
        node = case_report_node(report_row)
        self.upsert_context_node(node)
        self.upsert_context_edge(
            context_edge_payload(
                src_node_key=context_node_key("case", report_row["case_key"]),
                dst_node_key=node["node_key"],
                relation_type="updates",
                source_run_id=report_row.get("run_id"),
                reason="case_report",
            )
        )

    def _analysis_report_payload(self, row: sqlite3.Row | Dict[str, Any]) -> Dict[str, Any]:
        raw = dict(row)
        raw["methodology"] = _loads_json(raw.get("methodology_json"), [])
        raw["key_findings"] = _loads_json(raw.get("key_findings_json"), [])
        raw["follow_up_questions"] = _loads_json(raw.get("follow_up_questions_json"), [])
        raw["cited_sources"] = _loads_json(raw.get("cited_sources_json"), [])
        raw["created_artifacts"] = _loads_json(raw.get("created_artifacts_json"), [])
        raw["scenario_world"] = _loads_json(raw.get("scenario_world_json"), {})
        raw["scenario_path_tree"] = _loads_json(raw.get("scenario_path_tree_json"), [])
        raw["scenario_triggers"] = _loads_json(raw.get("scenario_triggers_json"), [])
        raw["scenario_missing_observables"] = _loads_json(raw.get("scenario_missing_observables_json"), [])
        raw["truth_anchor"] = _loads_json(raw.get("truth_anchor_json"), {})
        return raw

    def _upsert_analysis_report_context(self, report_row: Dict[str, Any]) -> None:
        node = analysis_report_node(report_row)
        self.upsert_context_node(node)
        if report_row.get("case_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", report_row["case_key"]),
                    dst_node_key=node["node_key"],
                    relation_type="updates",
                    source_run_id=report_row.get("run_id"),
                    reason="analysis_report",
                )
            )
        if report_row.get("hypothesis_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", report_row["hypothesis_key"]),
                    relation_type="tests",
                    source_run_id=report_row.get("run_id"),
                    reason="analysis_report_hypothesis",
                )
            )
        if str(report_row.get("request_kind") or "") == "scenario_lab":
            scenario_node = scenario_run_node(report_row)
            self.upsert_context_node(scenario_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=scenario_node["node_key"],
                    relation_type="contains",
                    source_run_id=report_row.get("run_id"),
                    reason="scenario_run",
                )
            )
            if report_row.get("case_key"):
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=context_node_key("case", report_row["case_key"]),
                        dst_node_key=scenario_node["node_key"],
                        relation_type="updates",
                        source_run_id=report_row.get("run_id"),
                        reason="scenario_case",
                    )
                )
            if report_row.get("hypothesis_key"):
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=scenario_node["node_key"],
                        dst_node_key=context_node_key("hypothesis", report_row["hypothesis_key"]),
                        relation_type="tests",
                        source_run_id=report_row.get("run_id"),
                        reason="scenario_hypothesis",
                    )
                )
            for idx, step in enumerate(report_row.get("scenario_path_tree", []) or [], start=1):
                step_node = scenario_step_node(report_row, step, idx)
                self.upsert_context_node(step_node)
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=scenario_node["node_key"],
                        dst_node_key=step_node["node_key"],
                        relation_type="contains",
                        source_run_id=report_row.get("run_id"),
                        reason="scenario_step",
                    )
                )
            for idx, trigger in enumerate(report_row.get("scenario_triggers", []) or [], start=1):
                trigger_node = scenario_trigger_node(report_row, trigger, idx)
                self.upsert_context_node(trigger_node)
                self.upsert_context_edge(
                    context_edge_payload(
                        src_node_key=scenario_node["node_key"],
                        dst_node_key=trigger_node["node_key"],
                        relation_type="monitors",
                        source_run_id=report_row.get("run_id"),
                        reason="scenario_trigger",
                    )
                )

    def _upsert_research_job_context(self, job_row: Dict[str, Any]) -> None:
        node = research_job_node(job_row)
        self.upsert_context_node(node)
        if job_row.get("source_case_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", job_row["source_case_key"]),
                    dst_node_key=node["node_key"],
                    relation_type="spawned_by",
                    source_run_id=job_row.get("source_run_id"),
                    reason="research_job",
                )
            )
        if job_row.get("source_hypothesis_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", job_row["source_hypothesis_key"]),
                    relation_type="tests",
                    source_run_id=job_row.get("source_run_id"),
                    reason="research_job_hypothesis",
                )
            )

    def _upsert_frontier_report_context(self, report_row: Dict[str, Any]) -> None:
        node = frontier_report_node(report_row)
        self.upsert_context_node(node)
        for item in report_row.get("candidate_hypotheses", []) or []:
            hypothesis_key = stable_key(item.get("title") or "", item.get("thesis") or "")
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", hypothesis_key),
                    relation_type="supports",
                    source_run_id=report_row.get("source_run_id"),
                    reason="frontier_candidate_hypothesis",
                )
            )
        for publication in derive_frontier_publications(report_row, limit=12):
            publication_node = publication_candidate_node(
                publication,
                kind="frontier_publication",
                parent_node_key=node["node_key"],
            )
            self.upsert_context_node(publication_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=publication_node["node_key"],
                    relation_type="contains",
                    source_run_id=report_row.get("source_run_id"),
                    reason="frontier_publication",
                )
            )

    def _upsert_process_report_context(self, report_row: Dict[str, Any]) -> None:
        node = process_report_node(report_row)
        self.upsert_context_node(node)
        for publication in derive_process_publications(report_row, limit=12):
            publication_node = publication_candidate_node(
                publication,
                kind="process_publication",
                parent_node_key=node["node_key"],
            )
            self.upsert_context_node(publication_node)
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=publication_node["node_key"],
                    relation_type="contains",
                    source_run_id=report_row.get("run_id"),
                    reason="process_publication",
                )
            )

    def _upsert_proposal_context(self, proposal_row: Dict[str, Any]) -> None:
        node = proposal_node(proposal_row)
        self.upsert_context_node(node)
        if proposal_row.get("case_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", proposal_row["case_key"]),
                    dst_node_key=node["node_key"],
                    relation_type="contains",
                    source_run_id=proposal_row.get("run_id"),
                    reason="proposal_case",
                )
            )
        if proposal_row.get("hypothesis_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", proposal_row["hypothesis_key"]),
                    relation_type="derived_from",
                    source_run_id=proposal_row.get("run_id"),
                    reason="proposal_hypothesis",
                )
            )

    def _upsert_proposal_outcome_context(self, outcome_row: Dict[str, Any], proposal_row: Dict[str, Any] | None = None) -> None:
        node = proposal_outcome_node(outcome_row, proposal_row)
        self.upsert_context_node(node)
        self.upsert_context_edge(
            context_edge_payload(
                src_node_key=context_node_key("proposal", outcome_row["proposal_key"]),
                dst_node_key=node["node_key"],
                relation_type="settles",
                source_run_id=(proposal_row or {}).get("run_id"),
                reason="proposal_outcome",
            )
        )

    def _upsert_forecast_contract_context(self, contract_row: Dict[str, Any]) -> None:
        node = forecast_contract_node(contract_row)
        self.upsert_context_node(node)
        if contract_row.get("hypothesis_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", contract_row["hypothesis_key"]),
                    relation_type="tests",
                    source_run_id=contract_row.get("run_id"),
                    reason="forecast_contract",
                )
            )

    def _upsert_indicator_request_context(self, request_row: Dict[str, Any]) -> None:
        node = indicator_request_node(request_row)
        self.upsert_context_node(node)
        if request_row.get("hypothesis_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=node["node_key"],
                    dst_node_key=context_node_key("hypothesis", request_row["hypothesis_key"]),
                    relation_type="needs_indicator",
                    source_run_id=request_row.get("source_run_id"),
                    reason="indicator_request",
                )
            )

    def _upsert_event_context(self, event_row: Dict[str, Any]) -> None:
        node = event_node(event_row)
        self.upsert_context_node(node)
        if event_row.get("case_key"):
            self.upsert_context_edge(
                context_edge_payload(
                    src_node_key=context_node_key("case", event_row["case_key"]),
                    dst_node_key=node["node_key"],
                    relation_type="observes",
                    source_run_id=event_row.get("run_id"),
                    reason="event_log",
                )
            )

    def _upsert_memory_note_context(self, note_row: Dict[str, Any]) -> None:
        self.upsert_context_node(memory_note_node(note_row))

    def _upsert_docket_item_context(self, item_row: Dict[str, Any]) -> None:
        self.upsert_context_node(docket_item_node(item_row))

    def create_mandate(
        self,
        *,
        mandate_key: str,
        program_path: Path,
        program_sha256: str,
        program_kind: str,
        title: str,
        objective: str,
        request_payload: Dict[str, Any],
        source_case_keys: Sequence[str] | None = None,
        source_hypothesis_keys: Sequence[str] | None = None,
        requested_by: str | None = None,
        status: str = "queued",
    ) -> Dict[str, Any]:
        now_utc = utc_timestamp()
        self._execute(
            """
            insert into mandates(
                mandate_key, program_path, program_sha256, program_kind, title, objective, status,
                request_json, summary, source_case_keys_json, source_hypothesis_keys_json,
                requested_by, created_at_utc, updated_at_utc, completed_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, null)
            on conflict(mandate_key) do update set
                program_path = excluded.program_path,
                program_sha256 = excluded.program_sha256,
                program_kind = excluded.program_kind,
                title = excluded.title,
                objective = excluded.objective,
                status = excluded.status,
                request_json = excluded.request_json,
                source_case_keys_json = excluded.source_case_keys_json,
                source_hypothesis_keys_json = excluded.source_hypothesis_keys_json,
                requested_by = excluded.requested_by,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                mandate_key,
                str(program_path),
                program_sha256,
                program_kind,
                title,
                objective,
                status,
                canonical_json(request_payload),
                objective,
                canonical_json(list(source_case_keys or [])),
                canonical_json(list(source_hypothesis_keys or [])),
                requested_by,
                now_utc,
                now_utc,
            ),
        )
        self.conn.commit()
        row = self._execute("select * from mandates where mandate_key = ?", (mandate_key,)).fetchone()
        return dict(row) if row is not None else {}

    def load_mandate(self, mandate_key: str) -> Dict[str, Any] | None:
        row = self._execute("select * from mandates where mandate_key = ?", (mandate_key,)).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["request"] = _loads_json(payload.get("request_json"), {})
        payload["source_case_keys"] = _loads_json(payload.get("source_case_keys_json"), [])
        payload["source_hypothesis_keys"] = _loads_json(payload.get("source_hypothesis_keys_json"), [])
        return payload

    def list_mandates(self, *, statuses: Sequence[str] | None = None, limit: int = 32) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if statuses:
            clauses.append("status in (%s)" % ",".join("?" for _ in statuses))
            params.extend(list(statuses))
        sql = "select * from mandates"
        if clauses:
            sql += " where " + " and ".join(clauses)
        sql += " order by updated_at_utc desc limit ?"
        params.append(max(1, int(limit)))
        rows = self._execute(sql, params).fetchall()
        return [self.load_mandate(str(row["mandate_key"])) or dict(row) for row in rows]

    def load_active_mandates(self, *, limit: int = 32) -> List[Dict[str, Any]]:
        return self.list_mandates(
            statuses=["queued", "running", "waiting_research", "waiting_operator"],
            limit=limit,
        )

    def update_mandate_status(
        self,
        mandate_key: str,
        *,
        status: str,
        summary: str | None = None,
        completed: bool = False,
    ) -> None:
        completed_at = utc_timestamp() if completed else None
        self._execute(
            """
            update mandates
            set status = ?, summary = coalesce(?, summary), updated_at_utc = ?, completed_at_utc = coalesce(?, completed_at_utc)
            where mandate_key = ?
            """,
            (status, summary, utc_timestamp(), completed_at, mandate_key),
        )
        self.conn.commit()

    def record_mandate_run(
        self,
        *,
        mandate_key: str,
        run_id: str,
        status: str,
        decision: str | None,
        summary: str | None,
    ) -> None:
        self._execute(
            """
            insert into mandate_runs(mandate_key, run_id, status, decision, summary, created_at_utc)
            values (?, ?, ?, ?, ?, ?)
            """,
            (mandate_key, run_id, status, decision, summary, utc_timestamp()),
        )
        self.conn.commit()

    def load_latest_mandate_run(self, mandate_key: str) -> Dict[str, Any] | None:
        row = self._execute(
            """
            select mr.*, r.run_dir, r.started_at_utc, r.completed_at_utc, r.trigger_classification,
                   r.chief_decision, r.recommended_sleep_seconds, r.mandate_key as run_mandate_key
            from mandate_runs mr
            join runs r on r.run_id = mr.run_id
            where mr.mandate_key = ?
            order by mr.created_at_utc desc, mr.id desc
            limit 1
            """,
            (mandate_key,),
        ).fetchone()
        return dict(row) if row is not None else None

    def record_run_bootstrap(self, run_id: str, run_dir: Path, *, mandate_key: str | None = None) -> None:
        self._execute(
            """
            insert or replace into runs(run_id, mandate_key, run_dir, started_at_utc, status)
            values(?, ?, ?, ?, 'starting')
            """,
            (run_id, mandate_key, str(run_dir), utc_timestamp()),
        )
        self.conn.commit()

    def record_run_start(
        self,
        run_id: str,
        run_dir: Path,
        packet_hash: str,
        trigger_report: Dict[str, Any],
        *,
        mandate_key: str | None = None,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        existing = self._execute("select 1 from runs where run_id = ? limit 1", (run_id,)).fetchone()
        if existing:
            self._execute(
                """
                update runs
                set mandate_key = coalesce(?, mandate_key),
                    run_dir = ?,
                    status = 'running',
                    completed_at_utc = null,
                    chief_decision = null,
                    recommended_sleep_seconds = 0,
                    packet_hash = ?,
                    trigger_hash = ?,
                    trigger_classification = ?,
                    truth_anchor_json = ?,
                    summary = ?
                where run_id = ?
                """,
                (
                    mandate_key,
                    str(run_dir),
                    packet_hash,
                    sha256_text(canonical_json(trigger_report)),
                    trigger_report.get("classification"),
                    self._truth_anchor_json(truth_anchor),
                    json.dumps(trigger_report, sort_keys=True),
                    run_id,
                ),
            )
        else:
            self._execute(
                """
                insert into runs(run_id, mandate_key, run_dir, started_at_utc, status, packet_hash, trigger_hash, trigger_classification, truth_anchor_json, summary)
                values(?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    mandate_key,
                    str(run_dir),
                    utc_timestamp(),
                    packet_hash,
                    sha256_text(canonical_json(trigger_report)),
                    trigger_report.get("classification"),
                    self._truth_anchor_json(truth_anchor),
                    json.dumps(trigger_report, sort_keys=True),
                ),
            )
        self.conn.commit()

    def record_run_complete(
        self,
        run_id: str,
        status: str,
        chief_decision: str,
        recommended_sleep_seconds: int,
        summary: str,
        *,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        self._execute(
            """
            update runs
            set completed_at_utc = ?, status = ?, chief_decision = ?, recommended_sleep_seconds = ?, truth_anchor_json = coalesce(?, truth_anchor_json), summary = ?
            where run_id = ?
            """,
            (utc_timestamp(), status, chief_decision, recommended_sleep_seconds, self._truth_anchor_json(truth_anchor), summary, run_id),
        )
        self.conn.commit()

    def record_run_failure(self, run_id: str, summary: str) -> None:
        self._execute(
            """
            update runs
            set completed_at_utc = ?, status = 'failed', chief_decision = 'error', recommended_sleep_seconds = 0, summary = ?
            where run_id = ?
            """,
            (utc_timestamp(), summary, run_id),
        )
        self.conn.commit()

    def mark_incomplete_runs_failed(self, summary: str, *, exclude_run_id: str | None = None) -> int:
        sql = """
            update runs
            set completed_at_utc = ?, status = 'failed', chief_decision = 'error', recommended_sleep_seconds = 0, summary = ?
            where status in ('starting', 'running') and completed_at_utc is null
        """
        params: list[Any] = [utc_timestamp(), summary]
        if exclude_run_id is not None:
            sql += " and run_id <> ?"
            params.append(exclude_run_id)
        cursor = self._execute(sql, params)
        self.conn.commit()
        return int(cursor.rowcount or 0)

    def record_packet(self, packet_hash: str, generated_at_utc: str, packet_timestamp_ms: int, path: Path) -> None:
        self._execute(
            "insert or replace into packets(packet_hash, generated_at_utc, packet_timestamp_ms, path) values(?, ?, ?, ?)",
            (packet_hash, generated_at_utc, packet_timestamp_ms, str(path)),
        )
        self.conn.commit()

    def record_artifact(self, *, run_id: str, artifact_type: str, path: Path, sha256: str, hypothesis_key: str | None = None, proposal_rank: int | None = None, case_key: str | None = None) -> None:
        self._execute(
            "insert into artifacts(run_id, artifact_type, path, sha256, hypothesis_key, proposal_rank, case_key) values (?, ?, ?, ?, ?, ?, ?)",
            (run_id, artifact_type, str(path), sha256, hypothesis_key, proposal_rank, case_key),
        )
        self.conn.commit()

    def record_publication(self, *, run_id: str | None, publication_kind: str, path: Path, sha256: str) -> None:
        self._execute(
            "insert into publications(run_id, publication_kind, path, sha256, created_at_utc) values (?, ?, ?, ?, ?)",
            (run_id, publication_kind, str(path), sha256, utc_timestamp()),
        )
        self.conn.commit()

    def load_scheduler_source_cursor(self, source_key: str) -> Dict[str, Any] | None:
        row = self._execute(
            "select * from scheduler_source_cursors where source_key = ?",
            (source_key,),
        ).fetchone()
        return dict(row) if row else None

    def upsert_scheduler_source_cursor(
        self,
        *,
        source_key: str,
        cursor_value: str,
        state_hash: str,
        payload: Dict[str, Any],
    ) -> None:
        self._execute(
            """
            insert into scheduler_source_cursors(source_key, cursor_value, state_hash, payload_json, updated_at_utc)
            values (?, ?, ?, ?, ?)
            on conflict(source_key) do update set
                cursor_value = excluded.cursor_value,
                state_hash = excluded.state_hash,
                payload_json = excluded.payload_json,
                updated_at_utc = excluded.updated_at_utc
            """,
            (source_key, cursor_value, state_hash, json.dumps(payload, sort_keys=True), utc_timestamp()),
        )
        self.conn.commit()

    def append_scheduler_journal_event(
        self,
        *,
        event_key: str,
        source_key: str,
        source_cursor: str,
        event_type: str,
        materiality: str,
        title: str,
        payload: Dict[str, Any],
        state_hash: str,
    ) -> bool:
        cursor = self._execute(
            """
            insert or ignore into scheduler_journal_events(
                event_key, source_key, source_cursor, event_type, materiality, title,
                payload_json, state_hash, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_key,
                source_key,
                source_cursor,
                event_type,
                materiality,
                title,
                json.dumps(payload, sort_keys=True),
                state_hash,
                utc_timestamp(),
            ),
        )
        self.conn.commit()
        return bool(cursor.rowcount)

    def load_pending_scheduler_journal_events(self, limit: int = 64) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select * from scheduler_journal_events
            where consumed_run_id is null
            order by created_at_utc asc, id asc
            limit ?
            """,
            (limit,),
        ).fetchall()
        return [
            {
                **dict(row),
                "payload": _loads_json(row["payload_json"], {}),
            }
            for row in rows
        ]

    def mark_scheduler_journal_events_consumed(self, event_keys: Sequence[str], run_id: str) -> None:
        keys = [str(item) for item in event_keys if str(item).strip()]
        if not keys:
            return
        placeholders = ",".join("?" for _ in keys)
        self._execute(
            f"""
            update scheduler_journal_events
            set consumed_run_id = ?, consumed_at_utc = ?
            where event_key in ({placeholders}) and consumed_run_id is null
            """,
            [run_id, utc_timestamp(), *keys],
        )
        self.conn.commit()

    def record_role_execution(
        self,
        *,
        run_id: str,
        role_name: str,
        metadata: Dict[str, Any],
        workspace_dir: Path | None = None,
        workspace_manifest_path: Path | None = None,
        workspace_manifest_sha256: str | None = None,
        case_key: str | None = None,
    ) -> str:
        execution_key = stable_key(run_id, role_name, metadata["artifact_stem"], metadata["trace_sha256"], max_slug_len=48)
        artifacts = metadata.get("artifacts", {})
        created_at = utc_timestamp()
        self._execute(
            "delete from role_trace_events where execution_key = ?",
            (execution_key,),
        )
        self._execute(
            """
            insert or replace into role_executions(
                execution_key, run_id, role_name, artifact_stem, runtime_backend, runtime_profile,
                runtime_provider_mode, runtime_provider_id, runtime_base_url, runtime_oss_provider,
                model, reasoning_effort,
                approval_policy, sandbox_mode, web_search_enabled, duration_sec,
                prompt_chars, jsonl_chars, stderr_chars, trace_event_count, command_count,
                web_search_count, agent_message_count, thread_id, trace_sha256,
                prompt_sha256, output_sha256, schema_path, prompt_path, output_path,
                jsonl_path, stderr_path, trace_events_path, prompt_artifact_sha256,
                output_artifact_sha256, jsonl_artifact_sha256, stderr_artifact_sha256,
                trace_events_artifact_sha256, workspace_dir, workspace_manifest_path,
                workspace_manifest_sha256, created_at_utc, case_key
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_key,
                run_id,
                role_name,
                metadata["artifact_stem"],
                metadata.get("runtime_backend"),
                metadata.get("runtime_profile"),
                metadata.get("runtime_provider_mode"),
                metadata.get("runtime_provider_id"),
                metadata.get("runtime_base_url"),
                metadata.get("runtime_oss_provider"),
                metadata["model"],
                metadata["reasoning_effort"],
                metadata["approval_policy"],
                metadata["sandbox_mode"],
                1 if metadata.get("web_search_enabled") else 0,
                float(metadata.get("duration_sec", 0.0)),
                int(metadata.get("prompt_chars", 0)),
                int(metadata.get("jsonl_chars", 0)),
                int(metadata.get("stderr_chars", 0)),
                int(metadata.get("trace_event_count", 0)),
                int(metadata.get("command_count", 0)),
                int(metadata.get("web_search_count", 0)),
                int(metadata.get("agent_message_count", 0)),
                metadata.get("thread_id"),
                metadata["trace_sha256"],
                metadata["prompt_sha256"],
                metadata["output_sha256"],
                metadata["schema_path"],
                artifacts.get("prompt_path"),
                artifacts.get("output_path"),
                artifacts.get("jsonl_path"),
                artifacts.get("stderr_path"),
                artifacts.get("trace_events_path"),
                artifacts.get("prompt_sha256"),
                artifacts.get("output_sha256"),
                artifacts.get("jsonl_sha256"),
                artifacts.get("stderr_sha256"),
                artifacts.get("trace_events_sha256"),
                str(workspace_dir) if workspace_dir is not None else None,
                str(workspace_manifest_path) if workspace_manifest_path is not None else None,
                workspace_manifest_sha256,
                created_at,
                case_key,
            ),
        )
        for item in metadata.get("trace_events", []):
            self._execute(
                """
                insert into role_trace_events(
                    execution_key, run_id, role_name, artifact_stem, event_index,
                    event_type, item_id, item_type, status, command_text, query_text,
                    message_excerpt, exit_code, aggregated_output_excerpt, raw_json, created_at_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_key,
                    run_id,
                    role_name,
                    metadata["artifact_stem"],
                    int(item.get("event_index", 0)),
                    item.get("event_type"),
                    item.get("item_id"),
                    item.get("item_type"),
                    item.get("status"),
                    item.get("command_text"),
                    item.get("query_text"),
                    item.get("message_excerpt"),
                    item.get("exit_code"),
                    item.get("aggregated_output_excerpt"),
                    json.dumps(item.get("raw_event", {}), sort_keys=True),
                    created_at,
                ),
            )
        self.conn.commit()
        return execution_key

    def record_event(
        self,
        *,
        run_id: str | None,
        event_type: str,
        severity: str,
        title: str,
        body_markdown: str,
        payload: Dict[str, Any] | None = None,
        case_key: str | None = None,
    ) -> None:
        self._execute(
            "insert into event_log(run_id, event_type, severity, title, body_markdown, payload_json, created_at_utc, case_key) values (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, event_type, severity, title, body_markdown, json.dumps(payload or {}, sort_keys=True), utc_timestamp(), case_key),
        )
        self.conn.commit()
        row = self._execute("select * from event_log where id = last_insert_rowid()").fetchone()
        if row is not None:
            self._upsert_event_context({**dict(row), "payload": _loads_json(row["payload_json"], {})})

    def has_recent_event_dedupe_key(
        self,
        *,
        event_type: str,
        dedupe_key: str,
        case_key: str | None = None,
        lookback_seconds: int = 21_600,
        limit: int = 64,
    ) -> bool:
        normalized_key = str(dedupe_key or "").strip()
        if not normalized_key:
            return False
        clauses = ["event_type = ?"]
        params: List[Any] = [str(event_type or "").strip()]
        if case_key:
            clauses.append("case_key = ?")
            params.append(str(case_key))
        lookback_seconds = max(0, int(lookback_seconds))
        if lookback_seconds > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(seconds=lookback_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
            clauses.append("created_at_utc >= ?")
            params.append(cutoff)
        params.append(max(1, int(limit)))
        rows = self._execute(
            f"select payload_json from event_log where {' and '.join(clauses)} order by id desc limit ?",
            params,
        ).fetchall()
        for row in rows:
            payload = _loads_json(row["payload_json"], {})
            if str(payload.get("dedupe_key") or "").strip() == normalized_key:
                return True
        return False

    def record_operator_review_required(
        self,
        *,
        run_id: str | None,
        title: str,
        body_markdown: str,
        review_kind: str,
        payload: Dict[str, Any] | None = None,
        case_key: str | None = None,
        severity: str = "elevated",
    ) -> None:
        review_payload = {
            "operator_attention_required": True,
            "operator_review_kind": str(review_kind or "").strip(),
        }
        if payload:
            review_payload.update(payload)
        self.record_event(
            run_id=run_id,
            event_type="operator_review_required",
            severity=severity,
            title=title,
            body_markdown=body_markdown,
            payload=review_payload,
            case_key=case_key,
        )

    def record_adjudications(self, *, run_id: str, adjudications: Sequence[Dict[str, Any]], case_key: str | None = None) -> None:
        created_at = utc_timestamp()
        for item in adjudications:
            self._execute(
                """
                insert into adjudications(
                    run_id, hypothesis_key, disposition, provisional_truth, strongest_dissent,
                    adjudication_confidence, settlement_horizon, settlement_deadline_utc,
                    settlement_criteria_json, abstention_rationale, support_summary_json,
                    dissent_summary_json, created_at_utc, case_key
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    item.get("hypothesis_key"),
                    item["disposition"],
                    item["provisional_truth"],
                    item["strongest_dissent"],
                    float(item.get("adjudication_confidence", 0.0)),
                    item["settlement_horizon"],
                    item.get("settlement_deadline_utc"),
                    json.dumps(item.get("settlement_criteria", []), sort_keys=True),
                    item["abstention_rationale"],
                    json.dumps(item.get("support_summary", []), sort_keys=True),
                    json.dumps(item.get("dissent_summary", []), sort_keys=True),
                    created_at,
                    case_key,
                ),
            )
        self.conn.commit()

    def record_forecast_contracts(
        self,
        *,
        run_id: str,
        contracts: Sequence[Dict[str, Any]],
        case_key: str | None = None,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> List[str]:
        created_at = utc_timestamp()
        keys: List[str] = []
        for raw in contracts:
            item = normalize_forecast_contract(raw)
            contract_key = stable_key(
                run_id,
                item.get("hypothesis_key") or "global",
                item["owner_role"],
                item["question"],
                item["prediction"],
            )
            keys.append(contract_key)
            self._execute(
                """
                insert or replace into forecast_contracts(
                    contract_key, run_id, hypothesis_key, owner_role, contract_kind, question,
                    prediction, settlement_basis, settlement_deadline_utc, confidence,
                    linked_criteria_json, settlement_rules_json, status, settlement_outcome, settlement_notes,
                    settlement_payload_json, settled_at_utc, truth_anchor_json, created_at_utc, updated_at_utc, case_key
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', null, null, null, null, ?, ?, ?, ?)
                """,
                (
                    contract_key,
                    run_id,
                    item.get("hypothesis_key"),
                    item["owner_role"],
                    item["contract_kind"],
                    item["question"],
                    item["prediction"],
                    item["settlement_basis"],
                    item.get("settlement_deadline_utc"),
                    float(item.get("confidence", 0.0)),
                    json.dumps(item.get("linked_criteria", []), sort_keys=True),
                    json.dumps(item.get("settlement_rules", []), sort_keys=True),
                    self._truth_anchor_json(item.get("truth_anchor") or truth_anchor),
                    created_at,
                    created_at,
                    case_key,
                ),
            )
        self.conn.commit()
        for key in keys:
            row = self._execute(
                "select * from forecast_contracts where contract_key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                self._upsert_forecast_contract_context(self._forecast_contract_row(row))
        return keys

    def _forecast_contract_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        return {
            **dict(row),
            "linked_criteria": _loads_json(row["linked_criteria_json"], []),
            "settlement_rules": _loads_json(row["settlement_rules_json"], []),
            "settlement_payload": _loads_json(row["settlement_payload_json"], {}),
            "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
        }

    def load_forecast_contract(self, contract_key: str) -> Dict[str, Any] | None:
        return self._forecast_contract_row(
            self._execute("select * from forecast_contracts where contract_key = ? limit 1", (contract_key,)).fetchone()
        )

    def apply_forecast_contract_settlement(
        self,
        *,
        contract_key: str,
        status: str,
        settlement_outcome: str,
        settlement_notes: str,
        settlement_payload: Dict[str, Any],
        settled_at_utc: str | None = None,
    ) -> None:
        settled_time = settled_at_utc or utc_timestamp()
        self._execute(
            """
            update forecast_contracts
            set status = ?, settlement_outcome = ?, settlement_notes = ?, settlement_payload_json = ?,
                settled_at_utc = ?, updated_at_utc = ?
            where contract_key = ?
            """,
            (
                status,
                settlement_outcome,
                settlement_notes,
                json.dumps(settlement_payload, sort_keys=True),
                settled_time,
                settled_time,
                contract_key,
            ),
        )
        self.conn.commit()
        row = self.load_forecast_contract(contract_key)
        if row is not None:
            self._upsert_forecast_contract_context(row)

    def load_recent_settled_forecast_contracts(self, limit: int = 12) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select * from forecast_contracts
            where status in ('settled', 'expired', 'invalidated')
            order by coalesce(settled_at_utc, updated_at_utc) desc
            limit ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [row for item in rows if (row := self._forecast_contract_row(item)) is not None]

    def upsert_proposal_ledger_entry(
        self,
        *,
        proposal_key: str,
        run_id: str,
        case_key: str | None,
        hypothesis_key: str | None,
        rank: int,
        action: str,
        venue: str,
        expression: str,
        thesis: str,
        why_now: str,
        trigger_text: str,
        invalidation: str,
        position_interaction: str,
        max_loss_expression: str,
        confidence: float,
        novelty_score: float,
        numeric_evidence_state: str,
        numeric_evidence_summary: str,
        missing_context_warnings: Sequence[str],
        evaluation_mode: str,
        entry_price: float | None,
        entry_timestamp_ms: int | None,
        entry_timestamp_utc: str | None,
        source_provider: str | None,
        source_market: str | None,
        source_symbol: str | None,
        artifact_manifest: Dict[str, Any],
        proposal_payload: Dict[str, Any],
        summary: str,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        now = utc_timestamp()
        self._execute(
            """
            insert or replace into proposal_ledger(
                proposal_key, run_id, case_key, hypothesis_key, rank, action, venue, expression,
                thesis, why_now, trigger_text, invalidation, position_interaction, max_loss_expression,
                confidence, novelty_score, numeric_evidence_state, numeric_evidence_summary,
                missing_context_warnings_json, evaluation_mode, entry_price, entry_timestamp_ms,
                entry_timestamp_utc, source_provider, source_market, source_symbol,
                artifact_manifest_json, proposal_payload_json, latest_outcome_status, latest_signed_return_bps,
                settlement_count, truth_anchor_json, summary, created_at_utc, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, coalesce((select latest_outcome_status from proposal_ledger where proposal_key = ?), null), coalesce((select latest_signed_return_bps from proposal_ledger where proposal_key = ?), null), coalesce((select settlement_count from proposal_ledger where proposal_key = ?), 0), ?, ?, coalesce((select created_at_utc from proposal_ledger where proposal_key = ?), ?), ?)
            """,
            (
                proposal_key,
                run_id,
                case_key,
                hypothesis_key,
                int(rank),
                action,
                venue,
                expression,
                thesis,
                why_now,
                trigger_text,
                invalidation,
                position_interaction,
                max_loss_expression,
                float(confidence),
                float(novelty_score),
                numeric_evidence_state,
                numeric_evidence_summary,
                json.dumps(list(missing_context_warnings), sort_keys=True),
                evaluation_mode,
                entry_price,
                entry_timestamp_ms,
                entry_timestamp_utc,
                source_provider,
                source_market,
                source_symbol,
                json.dumps(json_ready(artifact_manifest), sort_keys=True),
                json.dumps(json_ready(proposal_payload), sort_keys=True),
                proposal_key,
                proposal_key,
                proposal_key,
                self._truth_anchor_json(truth_anchor),
                summary,
                proposal_key,
                now,
                now,
            ),
        )
        self.conn.commit()
        row = self.load_proposal(proposal_key)
        if row is not None:
            self._upsert_proposal_context(row)

    def upsert_proposal_outcome(
        self,
        *,
        proposal_key: str,
        horizon_hours: int,
        status: str,
        target_timestamp_ms: int,
        settled_timestamp_ms: int | None,
        realized_price: float | None,
        realized_return_bps: float | None,
        signed_return_bps: float | None,
        max_favorable_bps: float | None,
        max_adverse_bps: float | None,
        hit: bool | None,
        confidence_bucket: str,
        outcome_label: str | None,
        notes: str | None,
    ) -> None:
        now = utc_timestamp()
        self._execute(
            """
            insert into proposal_outcomes(
                proposal_key, horizon_hours, status, target_timestamp_ms, settled_timestamp_ms,
                realized_price, realized_return_bps, signed_return_bps, max_favorable_bps, max_adverse_bps,
                hit, confidence_bucket, outcome_label, notes, created_at_utc, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(proposal_key, horizon_hours) do update set
                status = excluded.status,
                target_timestamp_ms = excluded.target_timestamp_ms,
                settled_timestamp_ms = excluded.settled_timestamp_ms,
                realized_price = excluded.realized_price,
                realized_return_bps = excluded.realized_return_bps,
                signed_return_bps = excluded.signed_return_bps,
                max_favorable_bps = excluded.max_favorable_bps,
                max_adverse_bps = excluded.max_adverse_bps,
                hit = excluded.hit,
                confidence_bucket = excluded.confidence_bucket,
                outcome_label = excluded.outcome_label,
                notes = excluded.notes,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                proposal_key,
                int(horizon_hours),
                status,
                int(target_timestamp_ms),
                settled_timestamp_ms,
                realized_price,
                realized_return_bps,
                signed_return_bps,
                max_favorable_bps,
                max_adverse_bps,
                None if hit is None else (1 if hit else 0),
                confidence_bucket,
                outcome_label,
                notes,
                now,
                now,
            ),
        )
        row = self._execute(
            """
            select
                count(*) filter (where status = 'settled') as settled_count,
                (
                    select status
                    from proposal_outcomes
                    where proposal_key = ?
                    order by updated_at_utc desc, horizon_hours desc
                    limit 1
                ) as latest_status,
                (
                    select signed_return_bps
                    from proposal_outcomes
                    where proposal_key = ? and signed_return_bps is not null
                    order by updated_at_utc desc, horizon_hours desc
                    limit 1
                ) as latest_signed_return_bps
            from proposal_outcomes
            where proposal_key = ?
            """,
            (proposal_key, proposal_key, proposal_key),
        ).fetchone()
        self._execute(
            """
            update proposal_ledger
            set latest_outcome_status = ?,
                latest_signed_return_bps = ?,
                settlement_count = ?,
                updated_at_utc = ?
            where proposal_key = ?
            """,
            (
                row["latest_status"] if row else None,
                row["latest_signed_return_bps"] if row else None,
                int(row["settled_count"] or 0) if row else 0,
                now,
                proposal_key,
            ),
        )
        self.conn.commit()
        proposal = self.load_proposal(proposal_key)
        if proposal is not None:
            outcome = self._proposal_outcome_row(
                self._execute(
                    "select * from proposal_outcomes where proposal_key = ? and horizon_hours = ?",
                    (proposal_key, int(horizon_hours)),
                ).fetchone()
            )
            if outcome is not None:
                self._upsert_proposal_outcome_context(outcome, proposal)

    def record_audit_pack(
        self,
        *,
        audit_key: str,
        run_id: str,
        case_key: str | None,
        proposal_key: str | None,
        scope_kind: str,
        title: str,
        summary: str,
        report_json_path: Path,
        report_md_path: Path,
        report_html_path: Path | None,
    ) -> None:
        now = utc_timestamp()
        self._execute(
            """
            insert or replace into audit_packs(
                audit_key, run_id, case_key, proposal_key, scope_kind, title, summary,
                report_json_path, report_md_path, report_html_path, created_at_utc, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, coalesce((select created_at_utc from audit_packs where audit_key = ?), ?), ?)
            """,
            (
                audit_key,
                run_id,
                case_key,
                proposal_key,
                scope_kind,
                title,
                summary,
                str(report_json_path),
                str(report_md_path),
                str(report_html_path) if report_html_path is not None else None,
                audit_key,
                now,
                now,
            ),
        )
        self.conn.commit()

    def record_flaw_assessments(self, *, run_id: str, source_role: str, assessments: Sequence[Dict[str, Any]], case_key: str | None = None) -> None:
        created_at = utc_timestamp()
        for item in assessments:
            self._execute(
                """
                insert into flaw_assessments(
                    run_id, hypothesis_key, source_role, flaw_class, severity, should_block,
                    title, body_markdown, repair_tests_json, settlement_relevance,
                    cited_sources_json, created_at_utc, case_key
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    item.get("hypothesis_key"),
                    source_role,
                    item["flaw_class"],
                    float(item.get("severity", 0.0)),
                    1 if item.get("should_block") else 0,
                    item["title"],
                    item["body_markdown"],
                    json.dumps(item.get("repair_tests", []), sort_keys=True),
                    item["settlement_relevance"],
                    json.dumps(item.get("cited_sources", []), sort_keys=True),
                    created_at,
                    case_key,
                ),
            )
        self.conn.commit()

    def record_role_assessments(self, *, run_id: str, source_role: str, assessments: Sequence[Dict[str, Any]], case_key: str | None = None) -> None:
        created_at = utc_timestamp()
        for item in assessments:
            self._execute(
                """
                insert into role_assessments(
                    run_id, source_role, subject_role, contribution_class,
                    provisional_credit, rationale, created_at_utc, case_key
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    source_role,
                    item["subject_role"],
                    item["contribution_class"],
                    float(item.get("provisional_credit", 0.0)),
                    item["rationale"],
                    created_at,
                    case_key,
                ),
            )
        self.conn.commit()

    def record_process_report(
        self,
        *,
        run_id: str,
        mandate_key: str | None = None,
        summary: str,
        findings: Sequence[Dict[str, Any]],
        metrics: Dict[str, Any],
        report_json_path: Path,
        report_md_path: Path,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        publication_candidates = sum(1 for item in findings if item.get("publication_candidate"))
        self._execute(
            """
            insert or replace into process_reports(
                run_id, mandate_key, summary, publication_candidates, findings_json, metrics_json,
                truth_anchor_json, report_json_path, report_md_path, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                mandate_key,
                summary,
                publication_candidates,
                json.dumps(list(findings), sort_keys=True),
                json.dumps(metrics, sort_keys=True),
                self._truth_anchor_json(truth_anchor),
                str(report_json_path),
                str(report_md_path),
                utc_timestamp(),
            ),
        )
        self.conn.commit()
        self._upsert_process_report_context(
            {
                "run_id": run_id,
                "summary": summary,
                "publication_candidates": publication_candidates,
                "findings": list(findings),
                "metrics": dict(metrics),
                "truth_anchor": dict(truth_anchor or {}),
                "report_json_path": str(report_json_path),
                "report_md_path": str(report_md_path),
                "created_at_utc": utc_timestamp(),
            }
        )
        self.record_study_event(
            event_key=stable_key("process_report", run_id),
            event_kind="desk_process_report",
            source_run_id=run_id,
            scope_kind="run",
            scope_key=run_id,
            title=f"Desk Process Report | {run_id}",
            metrics=metrics,
            payload={
                "summary": summary,
                "truth_anchor": dict(truth_anchor or {}),
                "findings": list(findings),
                "report_json_path": str(report_json_path),
                "report_md_path": str(report_md_path),
            },
        )

    def record_study_event(
        self,
        *,
        event_key: str,
        event_kind: str,
        title: str,
        metrics: Dict[str, Any],
        payload: Dict[str, Any],
        source_run_id: str | None = None,
        source_job_key: str | None = None,
        scope_kind: str | None = None,
        scope_key: str | None = None,
        variant_key: str | None = None,
    ) -> None:
        self._execute(
            """
            insert or replace into study_events(
                event_key, event_kind, source_run_id, source_job_key, scope_kind, scope_key,
                variant_key, title, metrics_json, payload_json, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_key,
                event_kind,
                source_run_id,
                source_job_key,
                scope_kind,
                scope_key,
                variant_key,
                title,
                canonical_json(metrics),
                canonical_json(payload),
                utc_timestamp(),
            ),
        )
        self.conn.commit()

    def load_study_events(
        self,
        *,
        limit: int = 64,
        event_kind: str | None = None,
    ) -> List[Dict[str, Any]]:
        sql = "select * from study_events"
        params: List[Any] = []
        if event_kind:
            sql += " where event_kind = ?"
            params.append(event_kind)
        sql += " order by created_at_utc desc limit ?"
        params.append(max(1, int(limit)))
        rows = self._execute(sql, params).fetchall()
        return [
            {
                **dict(row),
                "metrics": _loads_json(row["metrics_json"], {}),
                "payload": _loads_json(row["payload_json"], {}),
            }
            for row in rows
        ]

    def _deployment_sleeve_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        return {
            **dict(row),
            "weight_envelope": _loads_json(row["weight_envelope_json"], {}),
            "activation_policy": _loads_json(row["activation_policy_json"], {}),
            "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
        }

    def upsert_deployment_sleeve(
        self,
        *,
        sleeve_id: str,
        candidate_id: str | None,
        status: str,
        approval_class: str,
        approved_by: str,
        operator_notes: str | None = None,
        owner_role: str | None = None,
        weight_envelope: Dict[str, Any] | None = None,
        activation_policy: Dict[str, Any] | None = None,
        truth_anchor: Dict[str, Any] | None = None,
        source_run_id: str | None = None,
        source_case_key: str | None = None,
        source_hypothesis_key: str | None = None,
    ) -> Dict[str, Any]:
        sleeve_key = str(sleeve_id or "").strip()
        if not sleeve_key:
            raise RuntimeError("deployment sleeve requires sleeve_id")
        existing = self.load_deployment_sleeve(sleeve_key)
        now = utc_timestamp()
        entry = {
            "sleeve_id": sleeve_key,
            "candidate_id": str(candidate_id or (existing or {}).get("candidate_id") or "").strip() or None,
            "status": str(status or "").strip(),
            "approval_class": str(approval_class or "").strip(),
            "approved_by": str(approved_by or "").strip(),
            "approved_at_utc": now,
            "owner_role": str(owner_role or (existing or {}).get("owner_role") or "").strip() or None,
            "operator_notes": operator_notes,
            "weight_envelope": dict(weight_envelope or (existing or {}).get("weight_envelope") or {}),
            "activation_policy": dict(activation_policy or (existing or {}).get("activation_policy") or {}),
            "truth_anchor": dict(truth_anchor or (existing or {}).get("truth_anchor") or {}),
            "source_run_id": source_run_id or (existing or {}).get("source_run_id"),
            "source_case_key": source_case_key or (existing or {}).get("source_case_key"),
            "source_hypothesis_key": source_hypothesis_key or (existing or {}).get("source_hypothesis_key"),
            "created_at_utc": (existing or {}).get("created_at_utc") or now,
            "updated_at_utc": now,
        }
        self._execute(
            """
            insert or replace into deployment_sleeves(
                sleeve_id, candidate_id, status, approval_class, approved_by, approved_at_utc,
                owner_role, operator_notes, weight_envelope_json, activation_policy_json,
                truth_anchor_json, source_run_id, source_case_key, source_hypothesis_key,
                created_at_utc, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry["sleeve_id"],
                entry["candidate_id"],
                entry["status"],
                entry["approval_class"],
                entry["approved_by"],
                entry["approved_at_utc"],
                entry["owner_role"],
                entry["operator_notes"],
                canonical_json(entry["weight_envelope"]),
                canonical_json(entry["activation_policy"]),
                self._truth_anchor_json(entry["truth_anchor"]),
                entry["source_run_id"],
                entry["source_case_key"],
                entry["source_hypothesis_key"],
                entry["created_at_utc"],
                entry["updated_at_utc"],
            ),
        )
        self.conn.commit()
        self.record_study_event(
            event_key=stable_key("deployment_sleeve_transition", sleeve_key, entry["status"], entry["updated_at_utc"]),
            event_kind="deployment_sleeve_transition",
            source_run_id=entry["source_run_id"],
            scope_kind="alpha_sleeve",
            scope_key=sleeve_key,
            variant_key=entry["status"],
            title=f"Deployment Sleeve | {entry['status']}",
            metrics={
                "max_weight": entry["weight_envelope"].get("max_weight"),
                "min_weight": entry["weight_envelope"].get("min_weight"),
                "hedge_required": entry["activation_policy"].get("require_hedge"),
            },
            payload={
                "sleeve_id": sleeve_key,
                "candidate_id": entry["candidate_id"],
                "status": entry["status"],
                "approval_class": entry["approval_class"],
                "approved_by": entry["approved_by"],
                "operator_notes": entry["operator_notes"],
                "weight_envelope": entry["weight_envelope"],
                "activation_policy": entry["activation_policy"],
                "truth_anchor": entry["truth_anchor"],
                "source_case_key": entry["source_case_key"],
                "source_hypothesis_key": entry["source_hypothesis_key"],
            },
        )
        return entry

    def load_deployment_sleeve(self, sleeve_id: str) -> Dict[str, Any] | None:
        row = self._execute(
            "select * from deployment_sleeves where sleeve_id = ?",
            (str(sleeve_id or "").strip(),),
        ).fetchone()
        return self._deployment_sleeve_row(row)

    def list_deployment_sleeves(
        self,
        *,
        statuses: Sequence[str] | None = None,
        limit: int = 32,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> List[Dict[str, Any]]:
        sql = "select * from deployment_sleeves"
        params: List[Any] = []
        if statuses:
            filtered = [str(item).strip() for item in statuses if str(item).strip()]
            if filtered:
                placeholders = ",".join("?" for _ in filtered)
                sql += f" where status in ({placeholders})"
                params.extend(filtered)
        sql += " order by updated_at_utc desc limit ?"
        params.append(max(1, int(limit * 4 if truth_anchor else limit)))
        rows = self._execute(sql, params).fetchall()
        payloads: List[Dict[str, Any]] = []
        for row in rows:
            parsed = self._deployment_sleeve_row(row)
            if parsed is None:
                continue
            if truth_anchor and not truth_anchor_matches(parsed.get("truth_anchor") or {}, truth_anchor):
                continue
            payloads.append(parsed)
            if len(payloads) >= max(1, int(limit)):
                break
        return payloads

    def load_deployment_sleeves_by_ids(self, sleeve_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        keys = [str(item).strip() for item in sleeve_ids if str(item).strip()]
        if not keys:
            return {}
        placeholders = ",".join("?" for _ in keys)
        rows = self._execute(
            f"select * from deployment_sleeves where sleeve_id in ({placeholders})",
            keys,
        ).fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            parsed = self._deployment_sleeve_row(row)
            if parsed is not None:
                out[str(parsed["sleeve_id"])] = parsed
        return out

    def load_deployment_sleeves_by_candidate_ids(self, candidate_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        keys = [str(item).strip() for item in candidate_ids if str(item).strip()]
        if not keys:
            return {}
        placeholders = ",".join("?" for _ in keys)
        rows = self._execute(
            f"select * from deployment_sleeves where candidate_id in ({placeholders})",
            keys,
        ).fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            parsed = self._deployment_sleeve_row(row)
            if parsed is not None:
                candidate_id = str(parsed.get("candidate_id") or "").strip()
                if candidate_id:
                    out[candidate_id] = parsed
        return out

    def record_deployment_decision(
        self,
        *,
        run_id: str | None,
        mandate_key: str | None,
        decision_kind: str,
        deployment_preview: Dict[str, Any],
        truth_anchor: Dict[str, Any] | None = None,
        source_case_key: str | None = None,
        source_hypothesis_key: str | None = None,
        status: str = "proposed",
        approved_by: str | None = None,
        approved_at_utc: str | None = None,
        operator_notes: str | None = None,
    ) -> str:
        active_sleeves = list(deployment_preview.get("active_sleeves") or [])
        watchlist = list(deployment_preview.get("monitoring_watchlist") or [])
        portfolio_program = dict(deployment_preview.get("portfolio_program") or {})
        blueprint = dict(deployment_preview.get("portfolio_blueprint") or {})
        review_triggers = dict(deployment_preview.get("review_triggers") or {})
        deployment_ladder = dict(deployment_preview.get("deployment_ladder") or {})
        decision_key = stable_key(
            "deployment_decision",
            run_id or "",
            mandate_key or "",
            decision_kind,
            str(deployment_preview.get("deployment_mode") or ""),
            str(deployment_preview.get("lab_run_key") or ""),
            canonical_json(active_sleeves[:8]),
        )
        created_at = utc_timestamp()
        self._execute(
            """
            insert or replace into deployment_decisions(
                decision_key, run_id, mandate_key, decision_kind, deployment_mode, status,
                source_case_key, source_hypothesis_key, approved_by, approved_at_utc, operator_notes,
                active_sleeve_count, watchlist_count, gross_target, net_target, hedge_directive,
                portfolio_program_json, active_sleeves_json, reasons_json, truth_anchor_json,
                created_at_utc, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision_key,
                run_id,
                mandate_key,
                decision_kind,
                str(deployment_preview.get("deployment_mode") or "unknown"),
                status,
                source_case_key,
                source_hypothesis_key,
                approved_by,
                approved_at_utc,
                operator_notes,
                len(active_sleeves),
                len(watchlist),
                blueprint.get("gross_target"),
                blueprint.get("net_target"),
                blueprint.get("hedge_directive"),
                canonical_json(portfolio_program),
                canonical_json(active_sleeves),
                canonical_json(
                    {
                        "blocking_reasons": list(review_triggers.get("blocking_reasons") or []),
                        "context_flags": list(review_triggers.get("context_flags") or []),
                        "top_attention_keys": list(review_triggers.get("top_attention_keys") or []),
                    }
                ),
                self._truth_anchor_json(truth_anchor),
                created_at,
                created_at,
            ),
        )
        self.conn.commit()
        self.record_study_event(
            event_key=stable_key("deployment_study_event", decision_key),
            event_kind="deployment_decision",
            source_run_id=run_id,
            scope_kind="run" if run_id else None,
            scope_key=run_id,
            variant_key=str(deployment_preview.get("deployment_mode") or "unknown"),
            title=f"Deployment Decision | {decision_kind}",
            metrics={
                "active_sleeve_count": len(active_sleeves),
                "watchlist_count": len(watchlist),
                "gross_target": blueprint.get("gross_target"),
                "net_target": blueprint.get("net_target"),
                "book_entry_count": deployment_ladder.get("book_entry_count"),
                "book_active_count": deployment_ladder.get("book_active_count"),
            },
            payload={
                "decision_key": decision_key,
                "status": status,
                "deployment_mode": deployment_preview.get("deployment_mode"),
                "portfolio_program": portfolio_program,
                "active_sleeves": active_sleeves,
                "deployment_ladder": deployment_ladder,
                "review_triggers": review_triggers,
                "truth_anchor": dict(truth_anchor or {}),
            },
        )
        return decision_key

    def load_recent_deployment_decisions(
        self,
        *,
        limit: int = 32,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from deployment_decisions order by created_at_utc desc limit ?",
            (max(1, int(limit * 4 if truth_anchor else limit)),),
        ).fetchall()
        payloads: List[Dict[str, Any]] = []
        for row in rows:
            payload = {
                **dict(row),
                "portfolio_program": _loads_json(row["portfolio_program_json"], {}),
                "active_sleeves": _loads_json(row["active_sleeves_json"], []),
                "reasons": _loads_json(row["reasons_json"], {}),
                "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
            }
            if truth_anchor and not truth_anchor_matches(payload.get("truth_anchor") or {}, truth_anchor):
                continue
            payloads.append(payload)
            if len(payloads) >= max(1, int(limit)):
                break
        return payloads

    def record_frontier_report(
        self,
        *,
        mandate_key: str | None = None,
        source_run_id: str,
        frontier_run_id: str,
        status: str,
        trigger_classification: str,
        summary: str,
        body_markdown: str,
        proposal_candidates: Sequence[Dict[str, Any]],
        candidate_hypotheses: Sequence[Dict[str, Any]],
        publication_candidates: Sequence[Dict[str, Any]],
        indicator_requests: Sequence[Dict[str, Any]],
        analysis_requests: Sequence[Dict[str, Any]],
        operator_pings: Sequence[Dict[str, Any]],
        open_questions: Sequence[str],
        report_json_path: Path,
        report_md_path: Path,
    ) -> None:
        self._execute(
            """
            insert into frontier_reports(
                mandate_key, source_run_id, frontier_run_id, status, trigger_classification, summary,
                body_markdown, proposal_candidates_json, candidate_hypotheses_json,
                publication_candidates_json, indicator_requests_json, analysis_requests_json,
                operator_pings_json, open_questions_json, report_json_path, report_md_path,
                created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mandate_key,
                source_run_id,
                frontier_run_id,
                status,
                trigger_classification,
                summary,
                body_markdown,
                json.dumps(list(proposal_candidates), sort_keys=True),
                json.dumps(list(candidate_hypotheses), sort_keys=True),
                json.dumps(list(publication_candidates), sort_keys=True),
                json.dumps(list(indicator_requests), sort_keys=True),
                json.dumps(list(analysis_requests), sort_keys=True),
                json.dumps(list(operator_pings), sort_keys=True),
                json.dumps(list(open_questions), sort_keys=True),
                str(report_json_path),
                str(report_md_path),
                utc_timestamp(),
            ),
        )
        self.conn.commit()
        self._upsert_frontier_report_context(
            {
                "source_run_id": source_run_id,
                "frontier_run_id": frontier_run_id,
                "status": status,
                "trigger_classification": trigger_classification,
                "summary": summary,
                "body_markdown": body_markdown,
                "proposal_candidates": list(proposal_candidates),
                "candidate_hypotheses": list(candidate_hypotheses),
                "publication_candidates": list(publication_candidates),
                "indicator_requests": list(indicator_requests),
                "analysis_requests": list(analysis_requests),
                "operator_pings": list(operator_pings),
                "open_questions": list(open_questions),
                "report_json_path": str(report_json_path),
                "report_md_path": str(report_md_path),
                "created_at_utc": utc_timestamp(),
            }
        )

    def record_analysis_report(
        self,
        *,
        run_id: str,
        mandate_key: str | None = None,
        request_key: str,
        request_title: str,
        hypothesis_key: str | None,
        request_kind: str = "analysis",
        context_key: str | None = None,
        status: str,
        summary: str,
        methodology: Sequence[str],
        key_findings: Sequence[str],
        follow_up_questions: Sequence[str],
        cited_sources: Sequence[Dict[str, Any]],
        created_artifacts: Sequence[Dict[str, Any]],
        scenario_world: Dict[str, Any] | None = None,
        scenario_path_tree: Sequence[Dict[str, Any]] | None = None,
        scenario_triggers: Sequence[Dict[str, Any]] | None = None,
        scenario_missing_observables: Sequence[str] | None = None,
        report_json_path: Path,
        report_md_path: Path,
        workspace_dir: Path,
        case_key: str | None = None,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        self._execute(
            """
            insert into analysis_reports(
                run_id, mandate_key, request_key, request_title, hypothesis_key, status, summary,
                truth_anchor_json, methodology_json, key_findings_json, follow_up_questions_json,
                cited_sources_json, created_artifacts_json, report_json_path,
                report_md_path, workspace_dir, created_at_utc, case_key,
                request_kind, context_key, scenario_world_json, scenario_path_tree_json,
                scenario_triggers_json, scenario_missing_observables_json
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                mandate_key,
                request_key,
                request_title,
                hypothesis_key,
                status,
                summary,
                self._truth_anchor_json(truth_anchor),
                json.dumps(list(methodology), sort_keys=True),
                json.dumps(list(key_findings), sort_keys=True),
                json.dumps(list(follow_up_questions), sort_keys=True),
                json.dumps(list(cited_sources), sort_keys=True),
                json.dumps(list(created_artifacts), sort_keys=True),
                str(report_json_path),
                str(report_md_path),
                str(workspace_dir),
                utc_timestamp(),
                case_key,
                request_kind,
                context_key,
                json.dumps(json_ready(scenario_world or {}), sort_keys=True),
                json.dumps(list(scenario_path_tree or []), sort_keys=True),
                json.dumps(list(scenario_triggers or []), sort_keys=True),
                json.dumps(list(scenario_missing_observables or []), sort_keys=True),
            ),
        )
        self.conn.commit()
        self._upsert_analysis_report_context(
            {
                "run_id": run_id,
                "request_key": request_key,
                "request_title": request_title,
                "hypothesis_key": hypothesis_key,
                "request_kind": request_kind,
                "context_key": context_key,
                "status": status,
                "summary": summary,
                "truth_anchor": dict(truth_anchor or {}),
                "methodology": list(methodology),
                "key_findings": list(key_findings),
                "follow_up_questions": list(follow_up_questions),
                "cited_sources": list(cited_sources),
                "created_artifacts": list(created_artifacts),
                "scenario_world": scenario_world or {},
                "scenario_path_tree": list(scenario_path_tree or []),
                "scenario_triggers": list(scenario_triggers or []),
                "scenario_missing_observables": list(scenario_missing_observables or []),
                "report_json_path": str(report_json_path),
                "report_md_path": str(report_md_path),
                "workspace_dir": str(workspace_dir),
                "created_at_utc": utc_timestamp(),
                "case_key": case_key,
            }
        )

    def ensure_research_job(
        self,
        *,
        job_key: str,
        mandate_key: str | None = None,
        source_run_id: str,
        source_case_key: str | None,
        source_hypothesis_key: str | None,
        job_kind: str,
        role_name: str,
        title: str,
        objective: str,
        priority: int,
        requested_by_roles: Sequence[str],
        request_payload: Dict[str, Any],
        job_dir: Path,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        now = utc_timestamp()
        existing = self.load_research_job(job_key)
        requested_by_json = json.dumps(list(requested_by_roles), sort_keys=True)
        request_json = json.dumps(request_payload, sort_keys=True)
        if existing and existing.get("status") in {"queued", "running", "completed"}:
            merged_roles = sorted({*existing.get("requested_by_roles", []), *requested_by_roles})
            self._execute(
                """
                update research_jobs
                set mandate_key = coalesce(?, mandate_key),
                    priority = ?,
                    requested_by_roles_json = ?,
                    request_json = ?,
                    truth_anchor_json = coalesce(?, truth_anchor_json),
                    updated_at_utc = ?
                where job_key = ?
                """,
                (
                    mandate_key,
                    max(int(existing.get("priority", 1)), int(priority)),
                    json.dumps(merged_roles, sort_keys=True),
                    request_json,
                    self._truth_anchor_json(truth_anchor),
                    now,
                    job_key,
                ),
            )
            self.conn.commit()
            return self.load_research_job(job_key) or existing
        if existing:
            self._execute(
                """
                update research_jobs
                set mandate_key = coalesce(?, mandate_key),
                    source_run_id = ?,
                    source_case_key = ?,
                    source_hypothesis_key = ?,
                    job_kind = ?,
                    role_name = ?,
                    title = ?,
                    objective = ?,
                    priority = ?,
                    requested_by_roles_json = ?,
                    request_json = ?,
                    truth_anchor_json = ?,
                    status = 'queued',
                    owner_daemon = null,
                    job_dir = ?,
                    summary = null,
                    result_payload_json = null,
                    cited_sources_json = '[]',
                    report_json_path = null,
                    report_md_path = null,
                    error_text = null,
                    started_at_utc = null,
                    heartbeat_at_utc = null,
                    completed_at_utc = null,
                    updated_at_utc = ?
                where job_key = ?
                """,
                (
                    mandate_key,
                    source_run_id,
                    source_case_key,
                    source_hypothesis_key,
                    job_kind,
                    role_name,
                    title,
                    objective,
                    int(priority),
                    requested_by_json,
                    request_json,
                    self._truth_anchor_json(truth_anchor),
                    str(job_dir),
                    now,
                    job_key,
                ),
            )
        else:
            self._execute(
                """
                insert into research_jobs(
                    job_key, mandate_key, source_run_id, source_case_key, source_hypothesis_key,
                    job_kind, role_name, title, objective, priority, requested_by_roles_json,
                    request_json, truth_anchor_json, status, owner_daemon, job_dir,
                    summary, result_payload_json, cited_sources_json, report_json_path,
                    report_md_path, error_text, started_at_utc, heartbeat_at_utc,
                    completed_at_utc, created_at_utc, updated_at_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', null, ?, null, null, '[]', null, null, null, null, null, null, ?, ?)
                """,
                (
                    job_key,
                    mandate_key,
                    source_run_id,
                    source_case_key,
                    source_hypothesis_key,
                    job_kind,
                    role_name,
                    title,
                    objective,
                    int(priority),
                    requested_by_json,
                    request_json,
                    self._truth_anchor_json(truth_anchor),
                    str(job_dir),
                    now,
                    now,
                ),
            )
        self.conn.commit()
        row = self.load_research_job(job_key) or {}
        if row:
            self._upsert_research_job_context(row)
        return row

    def load_research_job(self, job_key: str) -> Dict[str, Any] | None:
        row = self._execute("select * from research_jobs where job_key = ? limit 1", (job_key,)).fetchone()
        return self._research_job_row(row)

    def claim_next_research_job(
        self,
        *,
        worker_id: str,
        job_kinds: Sequence[str] | None = None,
    ) -> Dict[str, Any] | None:
        params: List[Any] = []
        where = ["status = 'queued'"]
        if job_kinds:
            where.append("job_kind in (" + ",".join("?" for _ in job_kinds) + ")")
            params.extend(job_kinds)
        row = self._execute(
            f"""
            select job_key
            from research_jobs
            where {' and '.join(where)}
            order by priority desc, created_at_utc asc
            limit 1
            """,
            params,
        ).fetchone()
        if row is None:
            return None
        now = utc_timestamp()
        updated = self._execute(
            """
            update research_jobs
            set status = 'running',
                owner_daemon = ?,
                started_at_utc = coalesce(started_at_utc, ?),
                heartbeat_at_utc = ?,
                updated_at_utc = ?,
                error_text = null
            where job_key = ?
              and status = 'queued'
            """,
            (worker_id, now, now, now, row["job_key"]),
        )
        self.conn.commit()
        if updated.rowcount <= 0:
            return None
        payload = self.load_research_job(str(row["job_key"]))
        if payload is not None:
            self._upsert_research_job_context(payload)
        return payload

    def heartbeat_research_job(self, job_key: str, *, summary: str | None = None) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update research_jobs
            set heartbeat_at_utc = ?, updated_at_utc = ?, summary = coalesce(?, summary)
            where job_key = ?
            """,
            (now, now, summary, job_key),
        )
        self.conn.commit()
        row = self.load_research_job(job_key)
        if row is not None:
            self._upsert_research_job_context(row)

    def complete_research_job(
        self,
        *,
        job_key: str,
        summary: str,
        result_payload: Dict[str, Any],
        cited_sources: Sequence[Dict[str, Any]],
        report_json_path: Path | None,
        report_md_path: Path | None,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update research_jobs
            set status = 'completed',
                summary = ?,
                result_payload_json = ?,
                cited_sources_json = ?,
                report_json_path = ?,
                report_md_path = ?,
                truth_anchor_json = coalesce(?, truth_anchor_json),
                error_text = null,
                heartbeat_at_utc = ?,
                completed_at_utc = ?,
                updated_at_utc = ?
            where job_key = ?
            """,
            (
                summary,
                json.dumps(result_payload, sort_keys=True),
                json.dumps(list(cited_sources), sort_keys=True),
                str(report_json_path) if report_json_path is not None else None,
                str(report_md_path) if report_md_path is not None else None,
                self._truth_anchor_json(truth_anchor),
                now,
                now,
                now,
                job_key,
            ),
        )
        self.conn.commit()
        row = self.load_research_job(job_key)
        if row is not None:
            self._upsert_research_job_context(row)

    def fail_research_job(self, job_key: str, error_text: str, *, truth_anchor: Dict[str, Any] | None = None) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update research_jobs
            set status = 'failed',
                error_text = ?,
                truth_anchor_json = coalesce(?, truth_anchor_json),
                heartbeat_at_utc = ?,
                completed_at_utc = ?,
                updated_at_utc = ?
            where job_key = ?
            """,
            (error_text, self._truth_anchor_json(truth_anchor), now, now, now, job_key),
        )
        self.conn.commit()
        row = self.load_research_job(job_key)
        if row is not None:
            self._upsert_research_job_context(row)

    def cancel_research_job(self, job_key: str, summary: str) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update research_jobs
            set status = 'cancelled',
                summary = ?,
                heartbeat_at_utc = ?,
                completed_at_utc = ?,
                updated_at_utc = ?
            where job_key = ?
              and status in ('queued', 'running')
            """,
            (summary, now, now, now, job_key),
        )
        self.conn.commit()
        row = self.load_research_job(job_key)
        if row is not None:
            self._upsert_research_job_context(row)

    def cancel_run_research_jobs(self, run_id: str, summary: str) -> List[str]:
        rows = self._execute(
            """
            select job_key
            from research_jobs
            where source_run_id = ?
              and status in ('queued', 'running')
            order by created_at_utc asc
            """,
            (run_id,),
        ).fetchall()
        job_keys = [str(row["job_key"]) for row in rows if str(row["job_key"]).strip()]
        for job_key in job_keys:
            self.cancel_research_job(job_key, summary)
        return job_keys

    def reset_running_research_jobs(self, summary: str) -> int:
        now = utc_timestamp()
        cur = self._execute(
            """
            update research_jobs
            set status = 'queued',
                owner_daemon = null,
                summary = coalesce(summary, ?),
                heartbeat_at_utc = null,
                updated_at_utc = ?
            where status = 'running'
            """,
            (summary, now),
        )
        self.conn.commit()
        for row in self.load_recent_research_jobs(limit=max(32, int(cur.rowcount or 0))):
            self._upsert_research_job_context(row)
        return int(cur.rowcount or 0)

    def _research_job_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        payload = dict(row)
        payload["requested_by_roles"] = _loads_json(row["requested_by_roles_json"], [])
        payload["request"] = _loads_json(row["request_json"], {})
        payload["result_payload"] = _loads_json(row["result_payload_json"], {})
        payload["cited_sources"] = _loads_json(row["cited_sources_json"], [])
        payload["truth_anchor"] = _loads_json(row["truth_anchor_json"], {})
        return payload

    def load_recent_research_jobs(
        self,
        *,
        limit: int = 24,
        statuses: Sequence[str] | None = None,
    ) -> List[Dict[str, Any]]:
        params: List[Any] = []
        sql = "select * from research_jobs"
        if statuses:
            sql += " where status in (" + ",".join("?" for _ in statuses) + ")"
            params.extend(statuses)
        sql += " order by updated_at_utc desc limit ?"
        params.append(limit)
        rows = self._execute(sql, params).fetchall()
        return [self._research_job_row(row) for row in rows if self._research_job_row(row) is not None]

    def load_case_research_jobs(
        self,
        case_key: str,
        *,
        limit: int = 16,
        statuses: Sequence[str] | None = None,
    ) -> List[Dict[str, Any]]:
        params: List[Any] = [case_key]
        sql = "select * from research_jobs where source_case_key = ?"
        if statuses:
            sql += " and status in (" + ",".join("?" for _ in statuses) + ")"
            params.extend(statuses)
        sql += " order by updated_at_utc desc limit ?"
        params.append(limit)
        rows = self._execute(sql, params).fetchall()
        return [self._research_job_row(row) for row in rows if self._research_job_row(row) is not None]

    def load_research_job_counts(self) -> Dict[str, int]:
        rows = self._execute(
            "select status, count(*) as count from research_jobs group by status"
        ).fetchall()
        counts = {str(row["status"]): int(row["count"]) for row in rows}
        return {
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0),
            "cancelled": counts.get("cancelled", 0),
        }

    def load_active_research_job_keys(self) -> List[str]:
        rows = self._execute(
            "select job_key from research_jobs where status = 'running' order by updated_at_utc desc"
        ).fetchall()
        return [str(row["job_key"]) for row in rows]

    def load_active_run_ids(self) -> List[str]:
        rows = self._execute(
            "select run_id from runs where status in ('starting', 'running') order by started_at_utc desc"
        ).fetchall()
        return [str(row["run_id"]) for row in rows]

    def load_active_runs(self) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from runs where status in ('starting', 'running') order by started_at_utc desc"
        ).fetchall()
        return [{**dict(row), "truth_anchor": _loads_json(row["truth_anchor_json"], {})} for row in rows]

    def load_latest_run(self) -> Dict[str, Any] | None:
        row = self._execute(
            "select * from runs where status in ('completed','sleep','waiting_research') order by started_at_utc desc limit 1"
        ).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["truth_anchor"] = _loads_json(row["truth_anchor_json"], {})
        return payload

    def load_recent_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from runs where status in ('completed','sleep','failed','waiting_research') order by started_at_utc desc limit ?",
            (limit,),
        ).fetchall()
        return [{**dict(row), "truth_anchor": _loads_json(row["truth_anchor_json"], {})} for row in rows]

    def load_recent_process_reports(self, limit: int = 12, *, truth_anchor: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from process_reports order by created_at_utc desc limit ?",
            (max(limit * 4, limit),),
        ).fetchall()
        payloads = []
        for row in rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            payloads.append(
                {
                    **dict(row),
                    "findings": _loads_json(row["findings_json"], []),
                    "metrics": _loads_json(row["metrics_json"], {}),
                    "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
                }
            )
            if len(payloads) >= limit:
                break
        return payloads

    def load_recent_process_publications(self, limit: int = 12) -> List[Dict[str, Any]]:
        publications: List[Dict[str, Any]] = []
        for row in self.load_recent_process_reports(limit=max(limit, 1) * 4):
            publications.extend(derive_process_publications(row, limit=max(limit, 1)))
            if len(publications) >= limit:
                break
        return publications[:limit]

    def load_run(self, run_id: str) -> Dict[str, Any] | None:
        row = self._execute("select * from runs where run_id = ? limit 1", (run_id,)).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["truth_anchor"] = _loads_json(row["truth_anchor_json"], {})
        return payload

    def has_frontier_report_for_source_run(self, source_run_id: str) -> bool:
        row = self._execute(
            "select 1 from frontier_reports where source_run_id = ? limit 1",
            (source_run_id,),
        ).fetchone()
        return row is not None

    def load_next_frontier_source_run(
        self,
        *,
        trigger_classifications: Sequence[str] = ("wake",),
        statuses: Sequence[str] = ("completed",),
    ) -> Dict[str, Any] | None:
        if not trigger_classifications or not statuses:
            return None
        classification_placeholders = ",".join("?" for _ in trigger_classifications)
        status_placeholders = ",".join("?" for _ in statuses)
        row = self._execute(
            f"""
            select r.*
            from runs r
            where r.trigger_classification in ({classification_placeholders})
              and r.status in ({status_placeholders})
              and not exists (
                  select 1
                  from frontier_reports fr
                  where fr.source_run_id = r.run_id
              )
            order by r.started_at_utc asc
            limit 1
            """,
            [*trigger_classifications, *statuses],
        ).fetchone()
        return dict(row) if row else None

    def load_recent_frontier_reports(self, limit: int = 12) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from frontier_reports order by created_at_utc desc limit ?",
            (limit,),
        ).fetchall()
        return [
            {
                **dict(row),
                "proposal_candidates": _loads_json(row["proposal_candidates_json"], []),
                "candidate_hypotheses": _loads_json(row["candidate_hypotheses_json"], []),
                "publication_candidates": _loads_json(row["publication_candidates_json"], []),
                "indicator_requests": _loads_json(row["indicator_requests_json"], []),
                "analysis_requests": _loads_json(row["analysis_requests_json"], []),
                "operator_pings": _loads_json(row["operator_pings_json"], []),
                "open_questions": _loads_json(row["open_questions_json"], []),
            }
            for row in rows
        ]

    def load_recent_frontier_publications(self, limit: int = 12) -> List[Dict[str, Any]]:
        publications: List[Dict[str, Any]] = []
        for row in self.load_recent_frontier_reports(limit=max(limit, 1) * 4):
            publications.extend(derive_frontier_publications(row, limit=max(limit, 1)))
            if len(publications) >= limit:
                break
        return publications[:limit]

    def load_events_after(self, event_id: int, limit: int = 64) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select * from event_log
            where id > ?
            order by id asc
            limit ?
            """,
            (int(event_id), int(limit)),
        ).fetchall()
        return [
            {
                **dict(row),
                "payload": _loads_json(row["payload_json"], {}),
            }
            for row in rows
        ]

    def load_operator_review_queue(self, *, limit: int = 24) -> List[Dict[str, Any]]:
        event_rows = self._execute(
            """
            select *
            from event_log
            where event_type in ('operator_review_required', 'action_proposed', 'operator_ping', 'cycle_failed', 'guardian_restart_failed')
               or instr(coalesce(payload_json, ''), '"operator_attention_required": true') > 0
            order by created_at_utc desc, id desc
            limit ?
            """,
            (max(limit * 3, limit),),
        ).fetchall()
        queue: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for row in event_rows:
            row_dict = dict(row)
            payload = _loads_json(row["payload_json"], {})
            dedupe_key = stable_key(
                row["event_type"],
                payload.get("proposal_key") or payload.get("request_key") or payload.get("sleeve_id") or row["title"],
                row_dict.get("case_key") or "",
            )
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            queue.append(
                {
                    "queue_kind": "event",
                    "queue_key": dedupe_key,
                    **row_dict,
                    "payload": payload,
                }
            )
            if len(queue) >= limit:
                return queue
        request_rows = self._execute(
            """
            select *
            from indicator_requests
            where status = 'proposed'
            order by priority desc, updated_at_utc desc
            limit ?
            """,
            (max(limit, 1),),
        ).fetchall()
        for row in request_rows:
            payload = self._indicator_request_row(row)
            dedupe_key = stable_key("indicator_request", payload["request_key"])
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            queue.append(
                {
                    "queue_kind": "indicator_request",
                    "queue_key": dedupe_key,
                    "event_type": "indicator_request_proposed",
                    "severity": "elevated",
                    "title": payload["title"],
                    "body_markdown": payload.get("objective") or "",
                    "created_at_utc": payload.get("created_at_utc"),
                    "updated_at_utc": payload.get("updated_at_utc"),
                    "run_id": payload.get("source_run_id"),
                    "case_key": payload.get("source_case_key"),
                    "payload": payload,
                }
            )
            if len(queue) >= limit:
                break
        return queue[:limit]

    def load_recent_role_executions(self, *, limit: int = 32) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select *
            from role_executions
            order by created_at_utc desc
            limit ?
            """,
            (max(limit, 1),),
        ).fetchall()
        return [dict(row) for row in rows]

    def load_next_scheduler_deadline(self, now_utc: str) -> str | None:
        row = self._execute(
            """
            select min(deadline_utc) as deadline_utc
            from (
                select next_review_at_utc as deadline_utc
                from hypotheses
                where status in ('open','watch','proposal') and next_review_at_utc is not null and next_review_at_utc > ?
                union all
                select due_at_utc as deadline_utc
                from docket_items
                where status in ('open','watch') and due_at_utc is not null and due_at_utc > ?
                union all
                select next_wake_at_utc as deadline_utc
                from cases
                where status in ('open','watch','sleeping') and next_wake_at_utc is not null and next_wake_at_utc > ?
            )
            """,
            (now_utc, now_utc, now_utc),
        ).fetchone()
        deadline = row["deadline_utc"] if row else None
        return str(deadline) if deadline else None

    def load_open_forecast_contracts(self, limit: int = 12, *, truth_anchor: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from forecast_contracts where status = 'open' order by updated_at_utc desc limit ?",
            (max(limit * 4, limit),),
        ).fetchall()
        payloads = []
        for row in rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            payload = self._forecast_contract_row(row)
            if payload is None:
                continue
            payloads.append(payload)
            if len(payloads) >= limit:
                break
        return payloads

    def _proposal_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        return {
            **dict(row),
            "missing_context_warnings": _loads_json(row["missing_context_warnings_json"], []),
            "artifact_manifest": _loads_json(row["artifact_manifest_json"], {}),
            "proposal_payload": _loads_json(row["proposal_payload_json"], {}),
            "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
        }

    def _proposal_outcome_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        payload = dict(row)
        payload["hit"] = None if row["hit"] is None else bool(row["hit"])
        return payload

    def _audit_pack_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        return dict(row) if row is not None else None

    def load_proposal(self, proposal_key: str) -> Dict[str, Any] | None:
        return self._proposal_row(
            self._execute("select * from proposal_ledger where proposal_key = ? limit 1", (proposal_key,)).fetchone()
        )

    def load_recent_proposals(self, limit: int = 24) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from proposal_ledger order by created_at_utc desc limit ?",
            (limit,),
        ).fetchall()
        return [self._proposal_row(row) for row in rows if self._proposal_row(row) is not None]

    def load_open_proposals(self, limit: int = 128) -> List[Dict[str, Any]]:
        rows = self._execute(
            """
            select *
            from proposal_ledger
            where evaluation_mode in ('directional_long', 'directional_short')
            order by created_at_utc asc
            limit ?
            """,
            (limit,),
        ).fetchall()
        return [self._proposal_row(row) for row in rows if self._proposal_row(row) is not None]

    def load_run_proposals(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from proposal_ledger where run_id = ? order by rank asc, created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [self._proposal_row(row) for row in rows if self._proposal_row(row) is not None]

    def load_proposal_outcomes(self, proposal_key: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from proposal_outcomes where proposal_key = ? order by horizon_hours asc",
            (proposal_key,),
        ).fetchall()
        return [self._proposal_outcome_row(row) for row in rows if self._proposal_outcome_row(row) is not None]

    def load_recent_audit_packs(self, limit: int = 24) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from audit_packs order by created_at_utc desc limit ?",
            (limit,),
        ).fetchall()
        return [self._audit_pack_row(row) for row in rows if self._audit_pack_row(row) is not None]

    def load_run_audit_packs(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from audit_packs where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [self._audit_pack_row(row) for row in rows if self._audit_pack_row(row) is not None]

    def load_proposal_scorecard(self) -> Dict[str, Any]:
        proposals = self.load_recent_proposals(limit=512)
        outcomes = [
            self._proposal_outcome_row(row)
            for row in self._execute(
                "select * from proposal_outcomes where status = 'settled' order by updated_at_utc desc limit 4096"
            ).fetchall()
        ]
        outcome_rows = [row for row in outcomes if row is not None]
        by_horizon: Dict[int, List[Dict[str, Any]]] = {}
        by_proposal = {row["proposal_key"]: row for row in proposals}
        for row in outcome_rows:
            by_horizon.setdefault(int(row["horizon_hours"]), []).append(row)
        horizons: List[Dict[str, Any]] = []
        for horizon, rows in sorted(by_horizon.items()):
            signed = [float(row["signed_return_bps"]) for row in rows if row.get("signed_return_bps") is not None]
            hits = [1.0 for row in rows if row.get("hit") is True]
            confidence_buckets: Dict[str, Dict[str, float]] = {}
            for row in rows:
                bucket = str(row.get("confidence_bucket") or "unknown")
                payload = confidence_buckets.setdefault(bucket, {"count": 0.0, "hit_count": 0.0, "signed_sum": 0.0})
                payload["count"] += 1.0
                payload["hit_count"] += 1.0 if row.get("hit") else 0.0
                payload["signed_sum"] += float(row.get("signed_return_bps") or 0.0)
            horizons.append(
                {
                    "horizon_hours": int(horizon),
                    "settled_count": len(rows),
                    "hit_rate": (sum(hits) / len(rows)) if rows else None,
                    "avg_signed_return_bps": (sum(signed) / len(signed)) if signed else None,
                    "confidence_buckets": {
                        key: {
                            "count": int(value["count"]),
                            "hit_rate": (value["hit_count"] / value["count"]) if value["count"] else None,
                            "avg_signed_return_bps": (value["signed_sum"] / value["count"]) if value["count"] else None,
                        }
                        for key, value in confidence_buckets.items()
                    },
                }
            )
        return {
            "generated_at_utc": utc_timestamp(),
            "proposal_count": len(proposals),
            "settled_outcome_count": len(outcome_rows),
            "by_horizon": horizons,
        }

    def _indicator_request_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        payload = dict(row)
        payload["data_sources"] = _loads_json(row["data_sources_json"], [])
        payload["approval_scope"] = _loads_json(row["approval_scope_json"], {})
        payload["validation_contract"] = _loads_json(row["validation_contract_json"], [])
        payload["request_contract"] = _loads_json(row["request_contract_json"], {})
        return payload

    def load_recent_analysis_reports(self, limit: int = 12, *, truth_anchor: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from analysis_reports order by created_at_utc desc limit ?",
            (max(limit * 4, limit),),
        ).fetchall()
        payloads = []
        for row in rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            payloads.append(self._analysis_report_payload(row))
            if len(payloads) >= limit:
                break
        return payloads

    def load_run_analysis_reports(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from analysis_reports where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [self._analysis_report_payload(row) for row in rows]

    def load_recent_context_nodes(
        self,
        *,
        limit: int = 32,
        kinds: Sequence[str] | None = None,
        include_families: bool = False,
    ) -> List[Dict[str, Any]]:
        params: List[Any] = []
        sql = "select * from context_nodes"
        where: List[str] = []
        if not include_families and (not kinds or FAMILY_NODE_KIND not in kinds):
            where.append("kind != ?")
            params.append(FAMILY_NODE_KIND)
        if kinds:
            where.append("kind in (" + ",".join("?" for _ in kinds) + ")")
            params.extend(kinds)
        if where:
            sql += " where " + " and ".join(where)
        sql += " order by updated_at_utc desc limit ?"
        params.append(limit)
        rows = self._execute(sql, params).fetchall()
        return [self._context_node_row(row) for row in rows if self._context_node_row(row) is not None]

    def render_context_digest(
        self,
        *,
        scope_kind: str | None = None,
        scope_key: str | None = None,
        query_text: str | None = None,
        limit: int = 16,
    ) -> str:
        if scope_kind == "case" and scope_key and not query_text:
            graph = self.load_case_context_graph(scope_key, limit=limit)
            return render_context_digest_markdown(nodes=graph.get("nodes", []), edges=graph.get("edges", []))
        if scope_kind == "hypothesis" and scope_key and not query_text:
            graph = self.load_hypothesis_context_graph(scope_key, limit=limit)
            return render_context_digest_markdown(nodes=graph.get("nodes", []), edges=graph.get("edges", []))
        nodes = self.query_context(
            query_text=query_text,
            scope_kind=scope_kind,
            scope_key=scope_key,
            anchor_node_key=context_node_key(scope_kind, scope_key) if scope_kind in {"case", "hypothesis"} and scope_key else None,
            limit=limit,
            retrieval_attribution={"source_kind": "context_digest", "source_case_key": scope_key if scope_kind == "case" else None, "source_hypothesis_key": scope_key if scope_kind == "hypothesis" else None},
        )
        return render_context_digest_markdown(nodes=nodes, edges=[])

    def load_run_research_jobs(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from research_jobs where source_run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [self._research_job_row(row) for row in rows if self._research_job_row(row) is not None]

    def load_run_forecast_contracts(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from forecast_contracts where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [row for item in rows if (row := self._forecast_contract_row(item)) is not None]

    def load_truth_scorecard(self) -> Dict[str, Any]:
        from .truth_scoring import build_truth_scorecard

        return build_truth_scorecard(self)

    def load_run_adjudications(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from adjudications where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [
            {
                **dict(row),
                "settlement_criteria": _loads_json(row["settlement_criteria_json"], []),
                "support_summary": _loads_json(row["support_summary_json"], []),
                "dissent_summary": _loads_json(row["dissent_summary_json"], []),
            }
            for row in rows
        ]

    def load_run_flaw_assessments(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from flaw_assessments where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [
            {
                **dict(row),
                "repair_tests": _loads_json(row["repair_tests_json"], []),
                "cited_sources": _loads_json(row["cited_sources_json"], []),
                "should_block": bool(row["should_block"]),
            }
            for row in rows
        ]

    def load_run_role_assessments(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from role_assessments where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def load_run_role_executions(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from role_executions where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def load_role_executions(
        self,
        role_name: str,
        *,
        limit: int = 128,
        case_key: str | None = None,
    ) -> List[Dict[str, Any]]:
        if case_key:
            rows = self._execute(
                """
                select * from role_executions
                where role_name = ? and case_key = ?
                order by created_at_utc desc
                limit ?
                """,
                (role_name, case_key, limit),
            ).fetchall()
        else:
            rows = self._execute(
                """
                select * from role_executions
                where role_name = ?
                order by created_at_utc desc
                limit ?
                """,
                (role_name, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def load_run_events(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from event_log where run_id = ? order by created_at_utc asc, id asc",
            (run_id,),
        ).fetchall()
        return [{**dict(row), "payload": _loads_json(row["payload_json"], {})} for row in rows]

    def load_run_artifacts(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from artifacts where run_id = ? order by artifact_type asc, id asc",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def load_run_case_reports(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from case_reports where run_id = ? order by created_at_utc asc",
            (run_id,),
        ).fetchall()
        return [
            {
                **dict(row),
                "artifact_manifest": _loads_json(row["artifact_manifest_json"], {}),
                "truth_anchor": _loads_json(row["truth_anchor_json"], {}),
            }
            for row in rows
        ]

    def upsert_case(
        self,
        *,
        run_id: str,
        case_key: str,
        case_kind: str,
        title: str,
        summary: str,
        scope: Dict[str, Any],
        source_event_types: Sequence[str],
        linked_hypotheses: Sequence[str],
        priority: int,
        status: str,
        confidence: float | None,
        novelty: float | None,
        urgency: float | None,
        owner_role: str | None,
        case_thesis: str | None,
        next_wake_at_utc: str | None,
        last_decision: str | None = None,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> str:
        now = utc_timestamp()
        existing = self._execute('select case_key from cases where case_key = ?', (case_key,)).fetchone()
        payload = (
            case_key,
            case_kind,
            title,
            json.dumps(json_ready(scope), sort_keys=True),
            status,
            json.dumps(list(source_event_types), sort_keys=True),
            summary,
            case_thesis,
            owner_role,
            int(priority),
            confidence,
            novelty,
            urgency,
            json.dumps(list(dict.fromkeys(linked_hypotheses)), sort_keys=True),
            run_id,
            run_id,
            last_decision,
            next_wake_at_utc,
            self._truth_anchor_json(truth_anchor),
            now,
            now,
            None,
        )
        if existing is None:
            self._execute(
                """
                insert into cases(
                    case_key, case_kind, title, scope_json, status, source_event_types_json,
                    summary, case_thesis, owner_role, priority, confidence, novelty, urgency,
                    linked_hypotheses_json, first_seen_run_id, last_seen_run_id, last_decision,
                    next_wake_at_utc, truth_anchor_json, opened_at_utc, updated_at_utc, closed_at_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
        else:
            self._execute(
                """
                update cases
                set case_kind = ?, title = ?, scope_json = ?, status = ?, source_event_types_json = ?,
                    summary = ?, case_thesis = ?, owner_role = ?, priority = ?, confidence = ?,
                    novelty = ?, urgency = ?, linked_hypotheses_json = ?, last_seen_run_id = ?,
                    last_decision = ?, next_wake_at_utc = ?, truth_anchor_json = ?, updated_at_utc = ?, closed_at_utc = ?
                where case_key = ?
                """,
                (
                    case_kind,
                    title,
                    json.dumps(json_ready(scope), sort_keys=True),
                    status,
                    json.dumps(list(source_event_types), sort_keys=True),
                    summary,
                    case_thesis,
                    owner_role,
                    int(priority),
                    confidence,
                    novelty,
                    urgency,
                    json.dumps(list(dict.fromkeys(linked_hypotheses)), sort_keys=True),
                    run_id,
                    last_decision,
                    next_wake_at_utc,
                    self._truth_anchor_json(truth_anchor),
                    now,
                    None if status != 'closed' else now,
                    case_key,
                ),
            )
        self.conn.commit()
        row = self.load_case(case_key)
        if row is not None:
            self._sync_case_node(row)
        return case_key

    def update_case_status(self, *, case_key: str, status: str, last_decision: str | None, next_wake_at_utc: str | None, summary: str | None = None) -> None:
        sql = "update cases set status = ?, last_decision = ?, next_wake_at_utc = ?, updated_at_utc = ?, closed_at_utc = ?, summary = coalesce(?, summary) where case_key = ?"
        self._execute(sql, (status, last_decision, next_wake_at_utc, utc_timestamp(), utc_timestamp() if status == 'closed' else None, summary, case_key))
        self.conn.commit()
        row = self.load_case(case_key)
        if row is not None:
            self._sync_case_node(row)

    def load_active_cases(self, limit: int = 24, statuses: Sequence[str] | None = None) -> List[Dict[str, Any]]:
        params: List[Any] = []
        where = ""
        if statuses:
            placeholders = ','.join('?' for _ in statuses)
            where = f'where status in ({placeholders})'
            params.extend(statuses)
        params.append(limit)
        sql = f'select * from cases {where} order by priority desc, urgency desc, updated_at_utc desc limit ?'
        rows = self._execute(sql, params).fetchall()
        return [self._case_row(row) for row in rows]

    def load_case(self, case_key: str) -> Dict[str, Any] | None:
        row = self._execute('select * from cases where case_key = ?', (case_key,)).fetchone()
        return self._case_row(row) if row else None

    def load_due_cases(self, now_utc: str, limit: int = 24) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from cases where status in ('open','watch','sleeping') and next_wake_at_utc is not null and next_wake_at_utc <= ? order by priority desc, updated_at_utc desc limit ?",
            (now_utc, limit),
        ).fetchall()
        return [self._case_row(row) for row in rows]

    def nudge_case(self, case_key: str, *, next_wake_at_utc: str | None = None) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update cases
            set next_wake_at_utc = ?, updated_at_utc = ?
            where case_key = ?
              and status in ('open','watch','sleeping','escalated')
            """,
            (next_wake_at_utc or now, now, case_key),
        )
        self.conn.commit()
        row = self.load_case(case_key)
        if row is not None:
            self._sync_case_node(row)

    def nudge_hypothesis(self, hypothesis_key: str, *, next_review_at_utc: str | None = None) -> None:
        now = utc_timestamp()
        self._execute(
            """
            update hypotheses
            set next_review_at_utc = ?, updated_at_utc = ?
            where hypothesis_key = ?
              and status in ('open','watch','proposal')
            """,
            (next_review_at_utc or now, now, hypothesis_key),
        )
        self.conn.commit()
        row = self._execute(
            "select * from hypotheses where hypothesis_key = ?",
            (hypothesis_key,),
        ).fetchone()
        if row is not None:
            self._sync_hypothesis_node(dict(row))

    def load_case_posts(self, case_key: str, limit: int = 48) -> List[Dict[str, Any]]:
        return [dict(row) for row in self._execute('select * from forum_posts where case_key = ? order by created_at_utc desc limit ?', (case_key, limit)).fetchall()]

    def load_case_events(self, case_key: str, limit: int = 24) -> List[Dict[str, Any]]:
        return [dict(row) for row in self._execute('select * from event_log where case_key = ? order by created_at_utc desc limit ?', (case_key, limit)).fetchall()]

    def load_case_hypotheses(
        self,
        case_key: str,
        limit: int = 12,
        *,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> List[Dict[str, Any]]:
        row = self._execute('select linked_hypotheses_json from cases where case_key = ?', (case_key,)).fetchone()
        if not row:
            return []
        keys = _loads_json(row['linked_hypotheses_json'], [])[:limit]
        if not keys:
            return []
        placeholders = ','.join('?' for _ in keys)
        rows = self._execute(
            f"""
            select * from hypotheses
            where hypothesis_key in ({placeholders})
              and status in ('open', 'watch', 'proposal')
            order by updated_at_utc desc
            """,
            keys,
        ).fetchall()
        payloads: List[Dict[str, Any]] = []
        for item in rows:
            if truth_anchor and not self._row_truth_anchor_matches(item, truth_anchor):
                continue
            payloads.append({**dict(item), "truth_anchor": _loads_json(item["truth_anchor_json"], {})})
        return payloads

    def record_case_report(
        self,
        *,
        mandate_key: str | None = None,
        case_key: str,
        run_id: str,
        title: str,
        case_kind: str,
        status: str,
        summary: str,
        report_json_path: Path,
        report_md_path: Path,
        artifact_manifest: Dict[str, Any],
        truth_anchor: Dict[str, Any] | None = None,
    ) -> None:
        self._execute(
            "insert into case_reports(mandate_key, case_key, run_id, title, case_kind, status, summary, truth_anchor_json, report_json_path, report_md_path, artifact_manifest_json, created_at_utc) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mandate_key, case_key, run_id, title, case_kind, status, summary, self._truth_anchor_json(truth_anchor), str(report_json_path), str(report_md_path), json.dumps(artifact_manifest, sort_keys=True), utc_timestamp()),
        )
        self.conn.commit()
        self._upsert_case_report_context(
            {
                "case_key": case_key,
                "run_id": run_id,
                "title": title,
                "case_kind": case_kind,
                "status": status,
                "summary": summary,
                "truth_anchor": dict(truth_anchor or {}),
                "report_json_path": str(report_json_path),
                "report_md_path": str(report_md_path),
                "artifact_manifest": artifact_manifest,
                "created_at_utc": utc_timestamp(),
            }
        )

    def load_recent_case_reports(self, limit: int = 24, *, truth_anchor: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
        rows = self._execute('select * from case_reports order by created_at_utc desc limit ?', (max(limit * 4, limit),)).fetchall()
        payloads = []
        for row in rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            payloads.append(
                {
                    **dict(row),
                    'artifact_manifest': _loads_json(row['artifact_manifest_json'], {}),
                    'truth_anchor': _loads_json(row['truth_anchor_json'], {}),
                }
            )
            if len(payloads) >= limit:
                break
        return payloads

    def _case_row(self, row: sqlite3.Row | None) -> Dict[str, Any] | None:
        if row is None:
            return None
        return {
            **dict(row),
            'scope': _loads_json(row['scope_json'], {}),
            'source_event_types': _loads_json(row['source_event_types_json'], []),
            'linked_hypotheses': _loads_json(row['linked_hypotheses_json'], []),
            'truth_anchor': _loads_json(row['truth_anchor_json'], {}),
        }

    def load_memory_snapshot(
        self,
        *,
        max_hypotheses: int,
        max_posts: int,
        max_notes: int,
        max_docket: int,
        max_events: int = 24,
        max_indicator_requests: int = 12,
        max_process_reports: int = 8,
        max_process_publications: int | None = None,
        max_frontier_reports: int = 8,
        max_frontier_publications: int | None = None,
        max_forecast_contracts: int = 12,
        max_proposals: int = 24,
        max_audit_packs: int = 12,
        max_analysis_reports: int = 12,
        max_cases: int = 16,
        max_case_reports: int = 12,
        max_packets: int = 4,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> MemorySnapshot:
        hypothesis_rows = self._execute(
            """
            select * from hypotheses
            where status in ('open','watch','proposal')
            order by updated_at_utc desc
            limit ?
            """,
            (max(max_hypotheses * 4, max_hypotheses),),
        ).fetchall()
        hypotheses = []
        for row in hypothesis_rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            hypotheses.append({**dict(row), "truth_anchor": _loads_json(row["truth_anchor_json"], {})})
            if len(hypotheses) >= max_hypotheses:
                break
        posts = [
            dict(row)
            for row in self._execute(
                "select * from forum_posts order by created_at_utc desc limit ?",
                (max_posts,),
            ).fetchall()
        ]
        note_rows = self._execute(
            "select * from memory_notes where active = 1 order by created_at_utc desc limit ?",
            (max(max_notes * 4, max_notes),),
        ).fetchall()
        notes = []
        for row in note_rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            notes.append({**dict(row), "truth_anchor": _loads_json(row["truth_anchor_json"], {})})
            if len(notes) >= max_notes:
                break
        docket_rows = self._execute(
            "select * from docket_items where status in ('open','watch') order by priority desc, updated_at_utc desc limit ?",
            (max(max_docket * 4, max_docket),),
        ).fetchall()
        docket = []
        for row in docket_rows:
            if truth_anchor and not self._row_truth_anchor_matches(row, truth_anchor):
                continue
            docket.append({**dict(row), "truth_anchor": _loads_json(row["truth_anchor_json"], {})})
            if len(docket) >= max_docket:
                break
        events = [
            dict(row)
            for row in self._execute(
                "select * from event_log order by created_at_utc desc limit ?",
                (max_events,),
            ).fetchall()
        ]
        requests = [
            self._indicator_request_row(row)
            for row in self._execute(
                "select * from indicator_requests where status in ('proposed','approved','planned') order by priority desc, updated_at_utc desc limit ?",
                (max_indicator_requests,),
            ).fetchall()
        ]
        context_nodes = self.load_recent_context_nodes(limit=max(max_notes, max_docket, 12) * 2)
        return MemorySnapshot(
            active_cases=self.load_active_cases(limit=max_cases, statuses=['open','watch','sleeping','escalated']),
            active_hypotheses=hypotheses,
            recent_posts=posts,
            memory_notes=notes,
            docket_items=docket,
            recent_events=events,
            indicator_requests=requests,
            recent_process_reports=self.load_recent_process_reports(limit=max_process_reports, truth_anchor=truth_anchor),
            recent_process_publications=self.load_recent_process_publications(
                limit=max_process_publications if max_process_publications is not None else max_process_reports
            ),
            recent_frontier_reports=self.load_recent_frontier_reports(limit=max_frontier_reports),
            recent_frontier_publications=self.load_recent_frontier_publications(
                limit=max_frontier_publications if max_frontier_publications is not None else max_frontier_reports
            ),
            open_forecast_contracts=self.load_open_forecast_contracts(limit=max_forecast_contracts, truth_anchor=truth_anchor),
            recent_proposals=self.load_recent_proposals(limit=max_proposals),
            proposal_scorecard=self.load_proposal_scorecard(),
            truth_scorecard=self.load_truth_scorecard(),
            recent_audit_packs=self.load_recent_audit_packs(limit=max_audit_packs),
            recent_analysis_reports=self.load_recent_analysis_reports(limit=max_analysis_reports, truth_anchor=truth_anchor),
            recent_case_reports=self.load_recent_case_reports(limit=max_case_reports, truth_anchor=truth_anchor),
            deployment_sleeves=self.list_deployment_sleeves(limit=16, truth_anchor=truth_anchor),
            recent_deployment_decisions=self.load_recent_deployment_decisions(limit=12, truth_anchor=truth_anchor),
            context_summary_pack=build_context_summary_pack(context_nodes),
            recent_packets=self.load_recent_packets(limit=max_packets),
        )

    def load_recent_packets(self, *, limit: int = 4) -> List[Dict[str, Any]]:
        rows = self._execute(
            "select * from packets order by packet_timestamp_ms desc, generated_at_utc desc limit ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(row) for row in rows]

    def count_due_hypotheses(self, now_utc: str) -> int:
        row = self._execute(
            "select count(*) as n from hypotheses where status in ('open','watch','proposal') and next_review_at_utc is not null and next_review_at_utc <= ?",
            (now_utc,),
        ).fetchone()
        return int(row["n"] if row else 0)

    def count_due_docket_items(self, now_utc: str) -> int:
        row = self._execute(
            "select count(*) as n from docket_items where status in ('open','watch') and due_at_utc is not null and due_at_utc <= ?",
            (now_utc,),
        ).fetchone()
        return int(row["n"] if row else 0)

    def count_due_cases(self, now_utc: str) -> int:
        row = self._execute(
            "select count(*) as n from cases where status in ('open','watch','sleeping') and next_wake_at_utc is not null and next_wake_at_utc <= ?",
            (now_utc,),
        ).fetchone()
        return int(row["n"] if row else 0)

    def hypothesis_exists(self, hypothesis_key: str) -> bool:
        row = self._execute(
            "select 1 from hypotheses where hypothesis_key = ? limit 1", (hypothesis_key,)
        ).fetchone()
        return row is not None

    def upsert_hypothesis(
        self,
        *,
        run_id: str,
        title: str,
        thesis: str,
        venue_scope: List[str],
        expression_preferences: List[str],
        confidence: float,
        novelty: float,
        urgency: float,
        support: List[str],
        counter: List[str],
        next_review_at_utc: str | None,
        status: str,
        truth_anchor: Dict[str, Any] | None = None,
    ) -> str:
        hypothesis_key = stable_key(title, thesis)
        now = utc_timestamp()
        existing = self._execute(
            "select hypothesis_key from hypotheses where hypothesis_key = ?", (hypothesis_key,)
        ).fetchone()
        payload = (
            hypothesis_key,
            title,
            thesis,
            json.dumps(venue_scope, sort_keys=True),
            json.dumps(expression_preferences, sort_keys=True),
            status,
            run_id,
            run_id,
            confidence,
            novelty,
            urgency,
            excerpt(thesis, 240),
            json.dumps(support, sort_keys=True),
            json.dumps(counter, sort_keys=True),
            next_review_at_utc,
            self._truth_anchor_json(truth_anchor),
            now,
        )
        if existing is None:
            self._execute(
                """
                insert into hypotheses(
                    hypothesis_key, title, thesis, venue_scope_json, expression_preferences_json,
                    status, first_seen_run_id, last_seen_run_id, last_confidence, last_novelty, last_urgency,
                    last_summary, supporting_evidence_json, counter_evidence_json, next_review_at_utc, truth_anchor_json, updated_at_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
        else:
            self._execute(
                """
                update hypotheses
                set title = ?, thesis = ?, venue_scope_json = ?, expression_preferences_json = ?, status = ?,
                    last_seen_run_id = ?, last_confidence = ?, last_novelty = ?, last_urgency = ?,
                    last_summary = ?, supporting_evidence_json = ?, counter_evidence_json = ?, next_review_at_utc = ?, truth_anchor_json = ?, updated_at_utc = ?
                where hypothesis_key = ?
                """,
                (
                    title,
                    thesis,
                    json.dumps(venue_scope, sort_keys=True),
                    json.dumps(expression_preferences, sort_keys=True),
                    status,
                    run_id,
                    confidence,
                    novelty,
                    urgency,
                    excerpt(thesis, 240),
                    json.dumps(support, sort_keys=True),
                    json.dumps(counter, sort_keys=True),
                    next_review_at_utc,
                    self._truth_anchor_json(truth_anchor),
                    now,
                    hypothesis_key,
                ),
            )
        self.conn.commit()
        row = self._execute("select * from hypotheses where hypothesis_key = ?", (hypothesis_key,)).fetchone()
        if row is not None:
            self._sync_hypothesis_node(dict(row))
        return hypothesis_key

    def add_forum_post(
        self,
        *,
        run_id: str,
        round_name: str,
        role: str,
        post_type: str,
        hypothesis_key: str | None,
        title: str,
        body_markdown: str,
        confidence: float | None,
        novelty: float | None,
        urgency: float | None,
        cited_sources: List[Dict[str, Any]],
        questions: List[str],
        case_key: str | None = None,
    ) -> None:
        self._execute(
            """
            insert into forum_posts(
                run_id, round_name, role, post_type, hypothesis_key, title, body_markdown,
                confidence, novelty, urgency, cited_sources_json, questions_json, created_at_utc, case_key
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                round_name,
                role,
                post_type,
                hypothesis_key,
                title,
                body_markdown,
                confidence,
                novelty,
                urgency,
                json.dumps(cited_sources, sort_keys=True),
                json.dumps(questions, sort_keys=True),
                utc_timestamp(),
                case_key,
            ),
        )
        self.conn.commit()

    def add_ballot(self, *, run_id: str, round_name: str, role: str, hypothesis_key: str, stance: str, confidence: float, rationale: str, case_key: str | None = None) -> None:
        self._execute(
            "insert into ballots(run_id, round_name, role, hypothesis_key, stance, confidence, rationale, created_at_utc, case_key) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, round_name, role, hypothesis_key, stance, confidence, rationale, utc_timestamp(), case_key),
        )
        field = {
            "promote": "support_votes",
            "monitor": "watch_votes",
            "reject": "oppose_votes",
            "abstain": None,
        }[stance]
        if field:
            self._execute(
                f"update hypotheses set {field} = {field} + 1, updated_at_utc = ? where hypothesis_key = ?",
                (utc_timestamp(), hypothesis_key),
            )
        self.conn.commit()

    def create_indicator_request(
        self,
        *,
        run_id: str,
        requester_role: str,
        title: str,
        objective: str,
        hypothesis_key: str | None,
        label_namespace: str,
        target_repo: str,
        scope_markdown: str,
        data_sources: Sequence[str],
        proposed_formula: str | None,
        backfill_window: str | None,
        validation_notes: str | None,
        priority: int,
        owner_role: str | None = None,
        ownership_mode: str | None = None,
        validation_contract: Sequence[str] | None = None,
        request_contract: Dict[str, Any] | None = None,
        status: str = "proposed",
    ) -> str:
        request_key = stable_key(title, objective, label_namespace)
        now = utc_timestamp()
        request_contract_payload = dict(request_contract or {})
        approval_required = bool(request_contract_payload.get("approval_required", True))
        existing = self._execute(
            "select request_key, status from indicator_requests where request_key = ?",
            (request_key,),
        ).fetchone()
        payload = (
            request_key,
            title,
            objective,
            requester_role,
            run_id,
            hypothesis_key,
            owner_role,
            ownership_mode,
            label_namespace,
            target_repo,
            scope_markdown,
            json.dumps(list(data_sources), sort_keys=True),
            proposed_formula,
            backfill_window,
            validation_notes,
            json.dumps(list(validation_contract or []), sort_keys=True),
            json.dumps(request_contract_payload, sort_keys=True),
            priority,
            status,
            now,
        )
        if existing is None:
            self._execute(
                """
                insert into indicator_requests(
                    request_key, title, objective, requester_role, source_run_id, hypothesis_key, owner_role,
                    ownership_mode, label_namespace, target_repo, scope_markdown, data_sources_json, proposed_formula, backfill_window,
                    validation_notes, validation_contract_json, request_contract_json, priority, status, updated_at_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
        elif existing["status"] == "proposed":
            self._execute(
                """
                update indicator_requests
                set title = ?, objective = ?, requester_role = ?, source_run_id = ?, hypothesis_key = ?,
                    owner_role = ?, ownership_mode = ?, label_namespace = ?, target_repo = ?, scope_markdown = ?, data_sources_json = ?,
                    proposed_formula = ?, backfill_window = ?, validation_notes = ?, validation_contract_json = ?, request_contract_json = ?, priority = ?, updated_at_utc = ?
                where request_key = ?
                """,
                (
                    title,
                    objective,
                    requester_role,
                    run_id,
                    hypothesis_key,
                    owner_role,
                    ownership_mode,
                    label_namespace,
                    target_repo,
                    scope_markdown,
                    json.dumps(list(data_sources), sort_keys=True),
                    proposed_formula,
                    backfill_window,
                    validation_notes,
                    json.dumps(list(validation_contract or []), sort_keys=True),
                    json.dumps(request_contract_payload, sort_keys=True),
                    priority,
                    now,
                    request_key,
                ),
            )
        self.conn.commit()
        row = self.load_indicator_request(request_key)
        if row is not None:
            self._upsert_indicator_request_context(row)
        if existing is None and status == "proposed" and approval_required:
            self.record_operator_review_required(
                run_id=run_id,
                title=f"Indicator Approval Required | {title}",
                review_kind="indicator_request_approval",
                body_markdown="\n".join(
                    [
                        objective.strip(),
                        "",
                        f"Request key: {request_key}",
                        f"Requester role: {requester_role}",
                        f"Namespace: {label_namespace}",
                        f"Target repo: {target_repo}",
                        "",
                        "Scope:",
                        scope_markdown.strip(),
                    ]
                ).strip(),
                payload={
                    "request_key": request_key,
                    "requester_role": requester_role,
                    "hypothesis_key": hypothesis_key,
                    "label_namespace": label_namespace,
                    "target_repo": target_repo,
                    "priority": int(priority),
                },
            )
        return request_key

    def list_indicator_requests(self, *, statuses: Sequence[str] | None = None, limit: int = 50) -> List[Dict[str, Any]]:
        params: List[Any] = []
        where = ""
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            where = f"where status in ({placeholders})"
            params.extend(statuses)
        params.append(limit)
        sql = f"select * from indicator_requests {where} order by priority desc, updated_at_utc desc limit ?"
        return [self._indicator_request_row(row) for row in self._execute(sql, params).fetchall()]

    def load_indicator_request(self, request_key: str) -> Dict[str, Any] | None:
        row = self._execute("select * from indicator_requests where request_key = ?", (request_key,)).fetchone()
        return self._indicator_request_row(row)

    def approve_indicator_request(self, *, request_key: str, approved_by: str, approval_scope: Dict[str, Any], operator_notes: str | None) -> None:
        existing = self.load_indicator_request(request_key)
        if existing is None:
            raise RuntimeError(f"unknown indicator request: {request_key}")
        if existing.get("status") not in {"proposed", "approved"}:
            raise RuntimeError(
                f"indicator request {request_key} cannot be approved from status {existing.get('status')}"
            )
        self._execute(
            """
            update indicator_requests
            set status = 'approved', approved_by = ?, approved_at_utc = ?, approval_scope_json = ?, operator_notes = ?, updated_at_utc = ?
            where request_key = ?
            """,
            (approved_by, utc_timestamp(), json.dumps(approval_scope, sort_keys=True), operator_notes, utc_timestamp(), request_key),
        )
        self.conn.commit()
        row = self.load_indicator_request(request_key)
        if row is not None:
            self._upsert_indicator_request_context(row)

    def update_indicator_request_status(
        self,
        *,
        request_key: str,
        status: str,
        plan_run_id: str | None = None,
        operator_notes: str | None = None,
    ) -> None:
        self._execute(
            "update indicator_requests set status = ?, plan_run_id = coalesce(?, plan_run_id), operator_notes = coalesce(?, operator_notes), updated_at_utc = ? where request_key = ?",
            (status, plan_run_id, operator_notes, utc_timestamp(), request_key),
        )
        self.conn.commit()
        row = self.load_indicator_request(request_key)
        if row is not None:
            self._upsert_indicator_request_context(row)

    def mark_indicator_request_planned(self, *, request_key: str, plan_run_id: str, operator_notes: str | None = None) -> None:
        self.update_indicator_request_status(
            request_key=request_key,
            status="planned",
            plan_run_id=plan_run_id,
            operator_notes=operator_notes,
        )

    def apply_memory_actions(self, *, run_id: str, memory_actions: Dict[str, Any], truth_anchor: Dict[str, Any] | None = None) -> None:
        now = utc_timestamp()
        for note in memory_actions.get("memory_notes", []):
            self._execute(
                "insert into memory_notes(created_at_utc, scope, title, body_markdown, hypothesis_key, source_run_id, truth_anchor_json, active) values (?, ?, ?, ?, ?, ?, ?, 1)",
                (
                    now,
                    note["scope"],
                    note["title"],
                    note["body_markdown"],
                    note.get("hypothesis_key"),
                    run_id,
                    self._truth_anchor_json(truth_anchor),
                ),
            )
        for item in memory_actions.get("docket_updates", []):
            self._execute(
                "insert into docket_items(title, body_markdown, priority, status, due_at_utc, source_run_id, hypothesis_key, truth_anchor_json, updated_at_utc) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item["title"],
                    item["body_markdown"],
                    item["priority"],
                    item["status"],
                    item.get("due_at_utc"),
                    run_id,
                    item.get("hypothesis_key"),
                    self._truth_anchor_json(truth_anchor),
                    now,
                ),
            )
        for action in memory_actions.get("hypothesis_actions", []):
            self._execute(
                "update hypotheses set status = ?, next_review_at_utc = ?, truth_anchor_json = coalesce(?, truth_anchor_json), updated_at_utc = ? where hypothesis_key = ?",
                (
                    action["status"],
                    action.get("next_review_at_utc"),
                    self._truth_anchor_json(truth_anchor),
                    now,
                    action["hypothesis_key"],
                ),
            )
        self.conn.commit()
        for row in self._execute(
            "select * from memory_notes where source_run_id = ? and created_at_utc = ?",
            (run_id, now),
        ).fetchall():
            self._upsert_memory_note_context(dict(row))
        for row in self._execute(
            "select * from docket_items where source_run_id = ? and updated_at_utc = ?",
            (run_id, now),
        ).fetchall():
            self._upsert_docket_item_context(dict(row))
        for action in memory_actions.get("hypothesis_actions", []):
            row = self._execute(
                "select * from hypotheses where hypothesis_key = ?",
                (action["hypothesis_key"],),
            ).fetchone()
            if row is not None:
                self._sync_hypothesis_node(dict(row))
        for item in memory_actions.get("pattern_memories", []):
            self.upsert_context_node(
                structured_memory_node(
                    kind="pattern",
                    title=item["title"],
                    body_markdown=item["body_markdown"],
                    source_run_id=run_id,
                    scope_kind=str(item.get("scope_kind") or "memory"),
                    scope_key=item.get("scope_key"),
                    source_case_key=item.get("case_key"),
                    source_hypothesis_key=item.get("hypothesis_key"),
                    metadata={"signals": item.get("signals", []), "evidence": item.get("evidence", [])},
                    importance=float(item.get("importance") or 0.0),
                )
            )
        for item in memory_actions.get("failure_mode_memories", []):
            self.upsert_context_node(
                structured_memory_node(
                    kind="failure_mode",
                    title=item["title"],
                    body_markdown=item["body_markdown"],
                    source_run_id=run_id,
                    scope_kind=str(item.get("scope_kind") or "memory"),
                    scope_key=item.get("scope_key"),
                    source_case_key=item.get("case_key"),
                    source_hypothesis_key=item.get("hypothesis_key"),
                    metadata={
                        "trigger_signals": item.get("trigger_signals", []),
                        "repair_tests": item.get("repair_tests", []),
                    },
                    importance=float(item.get("importance") or 0.0),
                )
            )
        for item in memory_actions.get("source_reliability_notes", []):
            self.upsert_context_node(
                structured_memory_node(
                    kind="source_note",
                    title=item["title"],
                    body_markdown=item["body_markdown"],
                    source_run_id=run_id,
                    scope_kind=str(item.get("scope_kind") or "memory"),
                    scope_key=item.get("scope_key"),
                    source_case_key=item.get("case_key"),
                    source_hypothesis_key=item.get("hypothesis_key"),
                    metadata={
                        "source_label": item.get("source_label"),
                        "reliability_assessment": item.get("reliability_assessment"),
                    },
                    importance=float(item.get("importance") or 0.0),
                )
            )
        for item in memory_actions.get("process_lessons", []):
            self.upsert_context_node(
                structured_memory_node(
                    kind="process_lesson",
                    title=item["title"],
                    body_markdown=item["body_markdown"],
                    source_run_id=run_id,
                    scope_kind=str(item.get("scope_kind") or "memory"),
                    scope_key=item.get("scope_key"),
                    source_case_key=item.get("case_key"),
                    source_hypothesis_key=item.get("hypothesis_key"),
                    metadata={
                        "recommended_action": item.get("recommended_action"),
                        "evidence": item.get("evidence", []),
                    },
                    importance=float(item.get("importance") or 0.0),
                )
            )
        for item in memory_actions.get("analog_links", []):
            source_scope_kind = str(item.get("source_scope_kind") or "hypothesis")
            source_scope_key = str(item.get("source_scope_key") or item.get("hypothesis_key") or "").strip()
            target_scope_kind = str(item.get("target_scope_kind") or "case")
            target_scope_key = str(item.get("target_scope_key") or "").strip()
            if not source_scope_key or not target_scope_key:
                continue
            self.upsert_context_edge(
                analog_edge(
                    source_node_key=context_node_key(
                        source_scope_kind if source_scope_kind in {"case", "hypothesis"} else "hypothesis",
                        source_scope_key,
                    ),
                    target_node_key=context_node_key(
                        target_scope_kind if target_scope_kind in {"case", "hypothesis"} else "case",
                        target_scope_key,
                    ),
                    source_run_id=run_id,
                    reason=item["reason"],
                    weight=float(item.get("weight") or 0.0) if item.get("weight") is not None else None,
                )
            )

    def render_memory_digest(self, snapshot: MemorySnapshot) -> str:
        def iter_rows(rows: Sequence[Dict[str, Any]], *, head: int = 3, tail: int = 2) -> List[Dict[str, Any]]:
            rendered: List[Dict[str, Any]] = []
            for item in compact_head_tail(list(rows), head=head, tail=tail):
                if isinstance(item, dict) and "_prompt_note" in item:
                    rendered.append({"_compression_note": str(item["_prompt_note"])})
                elif isinstance(item, dict):
                    rendered.append(item)
            return rendered

        lines = ["# Research Memory Digest", "", "## Active Cases"]
        if not snapshot.active_cases:
            lines.append("- No active cases.")
        for row in iter_rows(snapshot.active_cases, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(f"- `{row['case_key']}` [{row['status']}] P{row['priority']} {row['title']}")
            lines.append(f"  Kind: {row['case_kind']} | Decision: {row.get('last_decision') or '-'} | Summary: {excerpt(row['summary'], 220)}")
        lines.extend(["", "## Active Hypotheses"])
        if not snapshot.active_hypotheses:
            lines.append("- No active hypotheses.")
        for row in iter_rows(snapshot.active_hypotheses, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- `{row['hypothesis_key']}` [{row['status']}] support={row['support_votes']} oppose={row['oppose_votes']} watch={row['watch_votes']}: {row['title']}"
            )
            lines.append(f"  Thesis: {excerpt(row['thesis'], 240)}")
        lines.extend(["", "## Recent Forum Posts"])
        if not snapshot.recent_posts:
            lines.append("- No recent forum activity.")
        for row in iter_rows(snapshot.recent_posts, head=4, tail=3):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} {row['role']} {row['post_type']} {row['hypothesis_key'] or '-'}: {row['title']}"
            )
            lines.append(f"  {excerpt(row['body_markdown'], 220)}")
        lines.extend(["", "## Recent Events"])
        if not snapshot.recent_events:
            lines.append("- No recent events.")
        for row in iter_rows(snapshot.recent_events, head=3, tail=3):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(f"- {row['created_at_utc']} [{row['severity']}] {row['event_type']}: {row['title']}")
            lines.append(f"  {excerpt(row['body_markdown'], 220)}")
        lines.extend(["", "## Open Forecast Contracts"])
        if not snapshot.open_forecast_contracts:
            lines.append("- No open forecast contracts.")
        for row in iter_rows(snapshot.open_forecast_contracts, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- [{row['status']}] {row['owner_role']} {row['contract_kind']} {row['hypothesis_key'] or 'global'}"
            )
            lines.append(f"  Q: {excerpt(row['question'], 180)}")
            lines.append(f"  Prediction: {excerpt(row['prediction'], 180)}")
        lines.extend(["", "## Indicator Requests"])
        if not snapshot.indicator_requests:
            lines.append("- No active indicator requests.")
        for row in iter_rows(snapshot.indicator_requests, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- [{row['status']}] P{row['priority']} `{row['label_namespace']}` {row['title']} ({row['requester_role']})"
            )
            lines.append(f"  {excerpt(row['objective'], 220)}")
            lines.append(
                "  "
                f"Owner: {row.get('owner_role') or '-'} | "
                f"Mode: {row.get('ownership_mode') or '-'} | "
                f"Target: {row.get('target_repo') or '-'}"
            )
            validation_contract = ", ".join(row.get("validation_contract", []))
            if validation_contract:
                lines.append(f"  Validation: {validation_contract}")
        lines.extend(["", "## Process Research Reports"])
        if not snapshot.recent_process_reports:
            lines.append("- No recent process reports.")
        for row in iter_rows(snapshot.recent_process_reports, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} pub={row['publication_candidates']} {excerpt(row['summary'], 200)}"
            )
        lines.extend(["", "## Process Publication Lane"])
        if not snapshot.recent_process_publications:
            lines.append("- No recent process publication candidates.")
        for row in iter_rows(snapshot.recent_process_publications, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} {row['source_role']} {row['title']} [{row.get('publication_target', 'internal')}]"
            )
            lines.append(f"  {excerpt(row['summary'], 200)}")
        lines.extend(["", "## Frontier Research Reports"])
        if not snapshot.recent_frontier_reports:
            lines.append("- No recent frontier research reports.")
        for row in iter_rows(snapshot.recent_frontier_reports, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} {row['frontier_run_id']} from {row['source_run_id']} [{row['status']}]"
            )
            lines.append(f"  {excerpt(row['summary'], 220)}")
        lines.extend(["", "## Frontier Publications"])
        if not snapshot.recent_frontier_publications:
            lines.append("- No recent frontier publication candidates.")
        for row in iter_rows(snapshot.recent_frontier_publications, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} {row['title']} [{row.get('publication_target', 'internal')}]"
            )
            lines.append(f"  {excerpt(row['summary'], 200)}")
        lines.extend(["", "## Recent Analysis Reports"])
        if not snapshot.recent_analysis_reports:
            lines.append("- No recent analysis reports.")
        for row in iter_rows(snapshot.recent_analysis_reports, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(
                f"- {row['created_at_utc']} [{row['status']}] {row['request_title']} ({row['request_key']})"
            )
            lines.append(f"  {excerpt(row['summary'], 220)}")
        lines.extend(["", "## Recent Case Reports"])
        if not snapshot.recent_case_reports:
            lines.append("- No recent case reports.")
        for row in iter_rows(snapshot.recent_case_reports, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(f"- {row['created_at_utc']} {row['case_key']} [{row['status']}] {row['title']}")
            lines.append(f"  {excerpt(row['summary'], 220)}")
        lines.extend(["", "## Context Spine"])
        families = (snapshot.context_summary_pack or {}).get("family_summaries", [])
        if families:
            lines.append("- Families")
            for row in families[:4]:
                lines.append(
                    f"  - [{row.get('family_kind')}] {row.get('title')} | members={row.get('member_count') or 0}"
                )
        featured = (snapshot.context_summary_pack or {}).get("featured_nodes", [])
        if not featured:
            lines.append("- No context spine nodes yet.")
        for row in featured[:10]:
            lines.append(f"- [{row.get('kind')}] {row.get('title')}")
            lines.append(f"  {excerpt(str(row.get('abstract_markdown') or ''), 220)}")
        lines.extend(["", "## Memory Notes"])
        if not snapshot.memory_notes:
            lines.append("- No active memory notes.")
        for row in iter_rows(snapshot.memory_notes, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(f"- [{row['scope']}] {row['title']}: {excerpt(row['body_markdown'], 220)}")
        lines.extend(["", "## Open Docket"])
        if not snapshot.docket_items:
            lines.append("- No open docket items.")
        for row in iter_rows(snapshot.docket_items, head=3, tail=2):
            if "_compression_note" in row:
                lines.append(f"- [{row['_compression_note']}]")
                continue
            lines.append(f"- P{row['priority']} [{row['status']}] {row['title']}: {excerpt(row['body_markdown'], 220)}")
        lines.append("")
        return "\n".join(lines)
