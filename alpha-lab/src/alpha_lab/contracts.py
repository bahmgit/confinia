from __future__ import annotations

from dataclasses import dataclass
from typing import Any


MINUTE_MS = 60_000
HOUR_MS = 3_600_000


@dataclass(frozen=True)
class EventBar:
    bucket_ms: int
    open_px: float
    high_px: float
    low_px: float
    close_px: float
    trades: int
    total_qty: float
    total_quote_qty: float
    signed_quote_flow: float
    taker_share: float | None


@dataclass(frozen=True)
class EventObservation:
    event_key: str
    event_timestamp_ms: int
    event_timestamp_utc: str
    level_id: str
    indicator_type: str
    timeframe: str
    exchange: str
    level_price: float
    approach_side: str
    touch_kind: str
    naked: bool
    level_age_ms: int | None
    event_bar_bucket_ms: int
    event_bar_close_px: float
    prior_close_px: float
    feature_snapshot: dict[str, float | str | None]
    event_context: dict[str, float | str | bool | None]


@dataclass(frozen=True)
class PolicyEvaluation:
    evaluation_key: str
    event_key: str
    event_timestamp_ms: int
    indicator_type: str
    timeframe: str
    approach_side: str
    side: str
    stop_distance_pct: float
    holding_hours: int
    entry_price: float
    exit_price: float
    exit_timestamp_ms: int
    exit_reason: str
    return_bps: float
    mfe_bps: float
    mae_bps: float
    feature_snapshot: dict[str, float | str | None]
    event_context: dict[str, float | str | bool | None]


@dataclass(frozen=True)
class PolicyInputSet:
    as_of_ms: int
    as_of_utc: str
    current_price: float | None
    event_bars: list[EventBar]
    touched_levels: list[dict[str, Any]]
    active_levels: list[dict[str, Any]]
    feature_rows: list[dict[str, float | str | None]]
    current_feature_snapshot: dict[str, float | str | None]
    data_quality_snapshot: dict[str, float | int | str | None]
    issues: list[str]


@dataclass(frozen=True)
class DataManifest:
    manifest_id: str
    as_of_ms: int
    as_of_utc: str
    time_range: dict[str, int | None]
    sources: dict[str, Any]
    hashes: dict[str, str]
    coverage: dict[str, Any]
    freshness: dict[str, Any]
    integrity_status: str


@dataclass(frozen=True)
class StrategyCandidate:
    candidate_id: str
    family_id: str
    parent_id: str | None
    generator: str
    mechanism: str
    expression: dict[str, Any]
    instrument_expression: dict[str, Any]
    state_dependencies: dict[str, Any]
    execution_assumptions: dict[str, Any]
    program_contract: dict[str, Any]
    search_context: dict[str, Any]


@dataclass(frozen=True)
class TrialPackage:
    trial_id: str
    candidate_id: str
    manifest_id: str
    evaluation_plan_id: str
    execution_semantics_version: str
    config_hash: str
    code_hash: str
    seed: str
    created_at: str
    verification_contract: dict[str, Any]
    score_summary: dict[str, Any]


@dataclass(frozen=True)
class Sleeve:
    sleeve_id: str
    candidate_id: str
    promotion_state: str
    mechanism: str
    active_expression: dict[str, Any]
    risk_envelope: dict[str, Any]
    instrument_expression: dict[str, Any]
    deployment_program: dict[str, Any]
    verification_program: dict[str, Any]
    monitoring_contract: dict[str, Any]


@dataclass(frozen=True)
class DiscoveryLedgerEntry:
    ledger_id: str
    family_id: str
    trial_count: int
    active_candidates: int
    retired_candidates: int
    promotion_count: int
    demotion_count: int
    search_budget_state: dict[str, Any]
    last_updated_at: str
