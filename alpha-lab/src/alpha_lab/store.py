from __future__ import annotations

from dataclasses import asdict, is_dataclass
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping, Sequence

from .util import ensure_dir, utc_timestamp


SCHEMA = """
create table if not exists lab_runs (
    run_key text primary key,
    mode text not null,
    as_of_ms integer not null,
    as_of_utc text not null,
    manifest_id text not null,
    validation_state text not null,
    summary_json text not null,
    issues_json text not null,
    latest_json_path text,
    created_at_utc text not null
);

create index if not exists lab_runs_asof_idx on lab_runs(as_of_ms desc, created_at_utc desc);

create table if not exists manifests (
    manifest_id text primary key,
    manifest_json text not null,
    created_at_utc text not null
);

create table if not exists candidates (
    run_key text not null,
    candidate_id text not null,
    family_id text not null,
    generator text not null,
    mechanism text not null,
    promotion_state text,
    summary_json text not null,
    primary key (run_key, candidate_id)
);

create table if not exists trials (
    run_key text not null,
    trial_id text not null,
    candidate_id text not null,
    manifest_id text not null,
    evaluation_plan_id text not null,
    execution_semantics_version text not null,
    summary_json text not null,
    primary key (run_key, trial_id)
);

create table if not exists sleeves (
    run_key text not null,
    sleeve_id text not null,
    candidate_id text not null,
    promotion_state text not null,
    summary_json text not null,
    updated_at_utc text not null,
    primary key (run_key, sleeve_id)
);

create index if not exists sleeves_candidate_idx on sleeves(candidate_id, updated_at_utc desc);

create table if not exists current_sleeve_states (
    candidate_id text primary key,
    promotion_state text not null,
    updated_at_utc text not null
);

create table if not exists attention (
    run_key text not null,
    attention_key text not null,
    sleeve_id text,
    candidate_id text not null,
    trigger_state text not null,
    significance_band text not null,
    summary_json text not null,
    primary key (run_key, attention_key)
);

create table if not exists discovery_ledger (
    family_id text primary key,
    ledger_json text not null,
    last_updated_at text not null
);

create table if not exists search_nodes (
    family_id text not null,
    node_key text not null,
    parent_node_key text,
    depth integer not null,
    visits integer not null,
    accept_count integer not null,
    reject_count integer not null,
    reward_sum real not null,
    reward_mean real not null,
    best_reward real not null,
    summary_json text not null,
    updated_at_utc text not null,
    primary key (family_id, node_key)
);

create index if not exists search_nodes_family_idx on search_nodes(family_id, updated_at_utc desc);

create table if not exists research_runs (
    research_key text primary key,
    request_key text not null,
    source_job_key text,
    summary text not null,
    request_json text not null,
    scoreboard_json text not null,
    latest_json_path text,
    created_at_utc text not null
);

create table if not exists research_candidates (
    research_key text not null,
    candidate_key text not null,
    indicator_type text not null,
    timeframe text not null,
    approach_side text not null,
    stop_distance_pct real not null,
    holding_hours integer not null,
    promoted integer not null,
    retired integer not null,
    summary_json text not null,
    primary key (research_key, candidate_key)
);

create table if not exists runtime_meta (
    meta_key text primary key,
    meta_json text not null,
    updated_at_utc text not null
);
"""


class AlphaLabStore:
    def __init__(
        self,
        path: Path,
        *,
        busy_timeout_ms: int = 15_000,
        journal_mode: str = "WAL",
        synchronous: str = "NORMAL",
        auto_vacuum: str = "INCREMENTAL",
    ) -> None:
        ensure_dir(path.parent)
        self.path = path
        timeout_seconds = max(1, int(busy_timeout_ms)) / 1000.0
        self.conn = sqlite3.connect(path, timeout=timeout_seconds)
        self.conn.row_factory = sqlite3.Row
        self._configure_sqlite(
            busy_timeout_ms=int(busy_timeout_ms),
            journal_mode=journal_mode,
            synchronous=synchronous,
            auto_vacuum=auto_vacuum,
        )
        self.conn.executescript(SCHEMA)
        self._bootstrap_current_sleeve_states()
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def history_counts(self) -> dict[str, int]:
        row = self.conn.execute(
            """
            select
                (select count(*) from lab_runs) as lab_runs,
                (select count(*) from research_runs) as research_runs
            """
        ).fetchone()
        return {
            "lab_runs": int(row["lab_runs"] or 0) if row is not None else 0,
            "research_runs": int(row["research_runs"] or 0) if row is not None else 0,
        }

    def _select_stale_lab_run_keys(self, *, keep_lab_runs: int) -> list[str]:
        keep_lab = max(1, int(keep_lab_runs))
        rows = self.conn.execute(
            """
            select run_key
            from lab_runs
            order by as_of_ms desc, created_at_utc desc
            limit -1 offset ?
            """,
            (keep_lab,),
        ).fetchall()
        return [str(row["run_key"]) for row in rows]

    def _select_stale_research_keys(self, *, keep_research_runs: int) -> list[str]:
        keep_research = max(1, int(keep_research_runs))
        rows = self.conn.execute(
            """
            select research_key
            from research_runs
            order by created_at_utc desc
            limit -1 offset ?
            """,
            (keep_research,),
        ).fetchall()
        return [str(row["research_key"]) for row in rows]

    def _delete_rows_for_keys(
        self,
        *,
        table: str,
        key_column: str,
        keys: Sequence[str],
        chunk_size: int = 64,
    ) -> None:
        key_values = [str(key) for key in keys if str(key)]
        if not key_values:
            return
        bounded_chunk_size = max(1, int(chunk_size))
        for start in range(0, len(key_values), bounded_chunk_size):
            chunk = key_values[start : start + bounded_chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            self.conn.execute(
                f"delete from {table} where {key_column} in ({placeholders})",
                tuple(chunk),
            )

    def _bootstrap_current_sleeve_states(self) -> None:
        row = self.conn.execute("select count(*) as count from current_sleeve_states").fetchone()
        existing = int(row["count"] or 0) if row is not None else 0
        if existing > 0:
            return
        latest_run = self.conn.execute(
            "select run_key from lab_runs order by as_of_ms desc, created_at_utc desc limit 1"
        ).fetchone()
        if latest_run is None:
            return
        self.conn.execute(
            """
            insert or replace into current_sleeve_states(candidate_id, promotion_state, updated_at_utc)
            select candidate_id, promotion_state, updated_at_utc
            from sleeves
            where run_key = ?
            """
            ,
            (str(latest_run["run_key"]),),
        )

    def _normalize(self, value: Any) -> dict[str, Any]:
        if is_dataclass(value):
            return asdict(value)
        if isinstance(value, Mapping):
            return dict(value)
        raise TypeError(f"unsupported row type: {type(value)!r}")

    def _compact_json_tree(self, value: Any, *, max_depth: int = 2, max_items: int = 12) -> Any:
        if max_depth <= 0:
            if isinstance(value, Mapping):
                return {}
            if isinstance(value, (list, tuple, set, frozenset)):
                return []
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for key in list(sorted(value.keys(), key=lambda item: str(item)))[:max_items]:
                compacted = self._compact_json_tree(value[key], max_depth=max_depth - 1, max_items=max_items)
                if compacted not in (None, {}, []):
                    out[str(key)] = compacted
            return out
        if isinstance(value, (list, tuple, set, frozenset)):
            out = []
            for item in list(value)[:max_items]:
                compacted = self._compact_json_tree(item, max_depth=max_depth - 1, max_items=max_items)
                if compacted not in (None, {}, []):
                    out.append(compacted)
            return out
        return str(value)

    def _compact_scalar_mapping(self, value: Any, *, max_items: int = 12) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            return {}
        out: dict[str, Any] = {}
        for key in list(sorted(value.keys(), key=lambda item: str(item)))[:max_items]:
            item = value[key]
            if item is None or isinstance(item, (str, int, float, bool)):
                out[str(key)] = item
        return out

    def _compact_candidate_store_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._candidate_search_view(self._normalize(row))
        instrument_expression = dict(payload.get("instrument_expression") or {})
        state_dependencies = dict(payload.get("state_dependencies") or {})
        program_contract = dict(payload.get("program_contract") or {})
        signatures = dict(program_contract.get("signatures") or {})
        return {
            key: payload.get(key)
            for key in [
                "candidate_id",
                "candidate_key",
                "family_id",
                "family_stream_id",
                "parent_id",
                "generator",
                "mechanism",
                "indicator_type",
                "timeframe",
                "approach_side",
                "side",
                "stop_distance_pct",
                "holding_hours",
                "status",
                "event_count",
                "expectancy_bps",
                "recent_expectancy_bps",
                "median_return_bps",
                "win_rate",
                "recent_win_rate",
                "tail_10_bps",
                "stability_score",
                "significance_score",
                "support_ratio",
                "edge_lift_bps",
                "drift_status",
                "predicate",
                "predicate_summary",
                "predicate_fields",
                "predicate_clause_count",
                "search_depth",
                "search_node_key",
                "search_parent_candidate_key",
                "search_pressure_score",
                "controller_score",
                "judge_prior_score",
                "historical_reward_mean",
                "historical_visit_count",
                "exploration_bonus",
                "operative_label",
                "reason",
            ]
            if payload.get(key) is not None
        } | {
            "instrument_expression": {
                key: instrument_expression.get(key)
                for key in ["primary_instrument", "expression_style", "hedge_overlay", "delta_mode"]
                if instrument_expression.get(key) is not None
            },
            "state_dependencies": {
                key: state_dependencies.get(key)
                for key in sorted(state_dependencies)
                if state_dependencies.get(key) not in (None, False, "", [], {})
            },
            "program_contract": {
                "version": program_contract.get("version"),
                "planner_type": ((program_contract.get("planner_output") or {}).get("program_type")),
                "executor_type": ((program_contract.get("executor_input") or {}).get("program_type")),
                "verifier_type": ((program_contract.get("verifier_input") or {}).get("program_type")),
                "signatures": {
                    key: signatures.get(key)
                    for key in ("planner_program", "executor_program", "verifier_program", "bundle")
                    if signatures.get(key) is not None
                },
            },
        }

    def _compact_trial_store_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._normalize(row)
        return {
            key: payload.get(key)
            for key in [
                "trial_id",
                "candidate_id",
                "manifest_id",
                "evaluation_plan_id",
                "execution_semantics_version",
                "config_hash",
                "code_hash",
                "seed",
                "created_at",
            ]
            if payload.get(key) is not None
        } | {
            "verification_contract": self._compact_json_tree(payload.get("verification_contract") or {}, max_depth=2, max_items=12),
            "score_summary": self._compact_json_tree(payload.get("score_summary") or {}, max_depth=2, max_items=12)
        }

    def _compact_sleeve_store_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._normalize(row)
        active_expression = dict(payload.get("active_expression") or {})
        instrument_expression = dict(payload.get("instrument_expression") or {})
        deployment_program = dict(payload.get("deployment_program") or {})
        verification_program = dict(payload.get("verification_program") or {})
        return {
            key: payload.get(key)
            for key in ["sleeve_id", "candidate_id", "promotion_state", "mechanism"]
            if payload.get(key) is not None
        } | {
            "active_expression": {
                key: active_expression.get(key)
                for key in [
                    "candidate_key",
                    "operative_label",
                    "indicator_type",
                    "timeframe",
                    "approach_side",
                    "side",
                    "stop_distance_pct",
                    "holding_hours",
                    "predicate_summary",
                    "event_count",
                    "expectancy_bps",
                    "recent_expectancy_bps",
                    "significance_score",
                    "controller_score",
                ]
                if active_expression.get(key) is not None
            },
            "instrument_expression": {
                key: instrument_expression.get(key)
                for key in ["primary_instrument", "expression_style", "hedge_overlay", "delta_mode"]
                if instrument_expression.get(key) is not None
            },
            "deployment_program": {
                "program_type": deployment_program.get("program_type"),
                "candidate_program_bundle_signature": deployment_program.get("candidate_program_bundle_signature"),
                "recommended_side": deployment_program.get("recommended_side"),
                "allowed_actions": list(deployment_program.get("allowed_actions") or [])[:8],
            },
            "verification_program": {
                key: verification_program.get(key)
                for key in ("program_type", "truth_arbiter")
                if verification_program.get(key) is not None
            },
            "risk_envelope": self._compact_scalar_mapping(payload.get("risk_envelope") or {}, max_items=10),
            "monitoring_contract": self._compact_scalar_mapping(payload.get("monitoring_contract") or {}, max_items=10),
        }

    def _compact_attention_store_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._normalize(row)
        return {
            key: payload.get(key)
            for key in [
                "attention_key",
                "sleeve_id",
                "candidate_id",
                "trigger_state",
                "significance_band",
                "indicator_type",
                "timeframe",
                "approach_side",
                "recommended_side",
                "proximity_bps",
                "candidate_key",
                "operative_label",
                "predicate_summary",
                "controller_score",
                "significance_score",
            ]
            if payload.get(key) is not None
        }

    def _compact_research_candidate_store_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._normalize(row)
        return {
            key: payload.get(key)
            for key in [
                "candidate_key",
                "indicator_type",
                "timeframe",
                "approach_side",
                "stop_distance_pct",
                "holding_hours",
                "promoted",
                "retired",
                "predicate_summary",
                "operative_label",
                "event_count",
                "expectancy_bps",
                "recent_expectancy_bps",
                "significance_score",
                "controller_score",
                "judge_prior_score",
                "historical_reward_mean",
                "historical_visit_count",
                "predicate_clause_count",
                "search_depth",
                "reason",
            ]
            if payload.get(key) is not None
        }

    def _chunked(self, values: Sequence[str], *, size: int = 500) -> Iterable[list[str]]:
        step = max(1, int(size))
        for index in range(0, len(values), step):
            yield list(values[index : index + step])

    def _chunked_pairs(
        self,
        values: Sequence[tuple[str, str]],
        *,
        size: int = 250,
    ) -> Iterable[list[tuple[str, str]]]:
        step = max(1, int(size))
        for index in range(0, len(values), step):
            yield list(values[index : index + step])

    def _sqlite_pragma_token(self, value: str, *, allowed: set[str], default: str) -> str:
        token = str(value or "").strip().upper()
        return token if token in allowed else default

    def _configure_sqlite(
        self,
        *,
        busy_timeout_ms: int,
        journal_mode: str,
        synchronous: str,
        auto_vacuum: str,
    ) -> None:
        timeout_ms = max(1, int(busy_timeout_ms))
        self.conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
        vacuum_mode = self._sqlite_pragma_token(
            auto_vacuum,
            allowed={"NONE", "FULL", "INCREMENTAL"},
            default="INCREMENTAL",
        )
        self.conn.execute(f"PRAGMA auto_vacuum = {vacuum_mode}")
        mode = self._sqlite_pragma_token(
            journal_mode,
            allowed={"DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF"},
            default="WAL",
        )
        self.conn.execute(f"PRAGMA journal_mode = {mode}")
        sync = self._sqlite_pragma_token(
            synchronous,
            allowed={"OFF", "NORMAL", "FULL", "EXTRA"},
            default="NORMAL",
        )
        self.conn.execute(f"PRAGMA synchronous = {sync}")

    def maybe_run_incremental_vacuum(self, *, max_pages: int) -> int:
        pages = max(0, int(max_pages))
        if pages <= 0:
            return 0
        row = self.conn.execute("PRAGMA freelist_count").fetchone()
        free_pages = int(row[0] or 0) if row is not None else 0
        if free_pages <= 0:
            return 0
        reclaim_pages = min(free_pages, pages)
        self.conn.execute(f"PRAGMA incremental_vacuum({reclaim_pages})")
        return reclaim_pages

    def _clamp(self, value: float, lower: float, upper: float) -> float:
        return max(lower, min(upper, float(value)))

    def _predicate_clauses(self, predicate: Mapping[str, Any] | None) -> list[dict[str, Any]]:
        payload = dict(predicate or {})
        clauses = [dict(clause) for clause in list(payload.get("clauses") or []) if isinstance(clause, Mapping)]
        for group in list(payload.get("groups") or []):
            if isinstance(group, Mapping):
                clauses.extend(self._predicate_clauses(group))
        return clauses

    def _canonicalize_value(self, value: Any) -> Any:
        if isinstance(value, Mapping):
            return {str(key): self._canonicalize_value(val) for key, val in sorted(value.items(), key=lambda item: str(item[0]))}
        if isinstance(value, (list, tuple)):
            return [self._canonicalize_value(item) for item in value]
        if isinstance(value, (set, frozenset)):
            normalized = [self._canonicalize_value(item) for item in value]
            return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True))
        if isinstance(value, float) and math.isnan(value):
            return None
        return value

    def _clause_signature(self, clause: Mapping[str, Any]) -> str:
        explicit = str(clause.get("field_signature") or "").strip()
        label = str(clause.get("label") or "").strip()
        value_signature = json.dumps(self._canonicalize_value(clause.get("value")), sort_keys=True, separators=(",", ":"))
        if explicit:
            return ":".join(item for item in (explicit, label, value_signature) if item)
        field = str(clause.get("field") or "").strip()
        op = str(clause.get("op") or "").strip()
        payload = [item for item in (field, op, label, value_signature) if item]
        return ":".join(payload)

    def _candidate_reward_signal(
        self,
        row: Mapping[str, Any],
        *,
        promotion_state: str | None,
        accepted: bool,
    ) -> float:
        significance = self._clamp(float(row.get("significance_score") or 0.0), 0.0, 1.5)
        expectancy = self._clamp(float(row.get("expectancy_bps") or 0.0) / 20.0, -1.5, 2.0)
        recent = self._clamp(float(row.get("recent_expectancy_bps") or 0.0) / 20.0, -1.5, 2.0)
        edge = self._clamp(float(row.get("edge_lift_bps") or 0.0) / 10.0, -1.0, 1.5)
        support = self._clamp(float(row.get("support_ratio") or 0.0), 0.0, 1.0)
        depth = max(0, int(row.get("predicate_clause_count") or row.get("search_depth") or 0))
        depth_penalty = max(0.65, 1.0 - (0.08 * max(0, depth - 1)))
        drift_status = str(row.get("drift_status") or "stable").strip().lower()
        drift_factor = 1.0 if drift_status == "stable" else (0.75 if drift_status == "degrading" else 0.35)
        status = str(row.get("status") or "").strip().lower()
        status_bonus = {"ready": 0.35, "monitor": 0.05, "ignore": -0.2}.get(status, 0.0)
        state_bonus = {
            "promoted": 1.25,
            "challenger": 0.7,
            "shadow": 0.2,
            "research": 0.0,
            "retired": -1.0,
        }.get(str(promotion_state or "").strip().lower(), 0.0)
        accepted_bonus = 0.0 if accepted else -0.35
        blended = (
            (0.35 * significance)
            + (0.25 * expectancy)
            + (0.20 * recent)
            + (0.10 * edge)
            + (0.10 * support)
        )
        return float((depth_penalty * drift_factor * blended) + status_bonus + state_bonus + accepted_bonus)

    def _candidate_search_view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(row)
        search_context = payload.get("search_context")
        if isinstance(search_context, Mapping):
            flattened = dict(search_context)
            flattened.update(payload)
            return flattened
        return payload

    def _latest_sleeve_states_for_candidates(self, candidate_ids: Sequence[str]) -> dict[str, str]:
        if not candidate_ids:
            return {}
        out: dict[str, str] = {}
        for chunk in self._chunked(list(dict.fromkeys(candidate_ids))):
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                select candidate_id, promotion_state
                from current_sleeve_states
                where candidate_id in ({placeholders})
                """,
                tuple(chunk),
            ).fetchall()
            for row in rows:
                out[str(row["candidate_id"])] = str(row["promotion_state"])
        return out

    def load_current_sleeve_states(self, candidate_ids: Sequence[str]) -> dict[str, str]:
        return self._latest_sleeve_states_for_candidates(candidate_ids)

    def _current_discovery_entries(self, family_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not family_ids:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for chunk in self._chunked(list(dict.fromkeys(family_ids))):
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"select family_id, ledger_json from discovery_ledger where family_id in ({placeholders})",
                tuple(chunk),
            ).fetchall()
            for row in rows:
                out[str(row["family_id"])] = json.loads(str(row["ledger_json"]))
        return out

    def _load_runtime_meta_json(self, key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "select meta_json from runtime_meta where meta_key = ?",
            (str(key),),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(str(row["meta_json"]))
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def _write_runtime_meta_json(self, key: str, payload: Mapping[str, Any], *, updated_at_utc: str) -> None:
        self.conn.execute(
            """
            insert or replace into runtime_meta(meta_key, meta_json, updated_at_utc)
            values (?, ?, ?)
            """,
            (str(key), json.dumps(dict(payload), sort_keys=True), updated_at_utc),
        )

    @staticmethod
    def _discovery_summary_from_entry(entry: Mapping[str, Any] | None) -> dict[str, int]:
        if not entry:
            return {
                "family_count": 0,
                "trial_count": 0,
                "promotion_count": 0,
                "demotion_count": 0,
                "crowded_family_count": 0,
            }
        budget_state = dict(entry.get("search_budget_state") or {})
        return {
            "family_count": 1,
            "trial_count": int(entry.get("trial_count") or 0),
            "promotion_count": int(entry.get("promotion_count") or 0),
            "demotion_count": int(entry.get("demotion_count") or 0),
            "crowded_family_count": 1 if str(budget_state.get("status") or "").strip().lower() == "crowded" else 0,
        }

    @staticmethod
    def _merge_discovery_summary(
        summary: Mapping[str, Any],
        *,
        old_entry: Mapping[str, Any] | None,
        new_entry: Mapping[str, Any] | None,
    ) -> dict[str, int]:
        merged = {
            "family_count": int(summary.get("family_count") or 0),
            "trial_count": int(summary.get("trial_count") or 0),
            "promotion_count": int(summary.get("promotion_count") or 0),
            "demotion_count": int(summary.get("demotion_count") or 0),
            "crowded_family_count": int(summary.get("crowded_family_count") or 0),
        }
        old_values = AlphaLabStore._discovery_summary_from_entry(old_entry)
        new_values = AlphaLabStore._discovery_summary_from_entry(new_entry)
        for key in merged:
            merged[key] = max(0, merged[key] - old_values[key] + new_values[key])
        return merged

    def discovery_summary(self) -> dict[str, int]:
        cached = self._load_runtime_meta_json("discovery_summary")
        if cached is not None:
            return {
                "family_count": int(cached.get("family_count") or 0),
                "trial_count": int(cached.get("trial_count") or 0),
                "promotion_count": int(cached.get("promotion_count") or 0),
                "demotion_count": int(cached.get("demotion_count") or 0),
                "crowded_family_count": int(cached.get("crowded_family_count") or 0),
            }
        row = self.conn.execute(
            """
            select
                count(*) as family_count,
                coalesce(sum(coalesce(json_extract(ledger_json, '$.trial_count'), 0)), 0) as trial_count,
                coalesce(sum(coalesce(json_extract(ledger_json, '$.promotion_count'), 0)), 0) as promotion_count,
                coalesce(sum(coalesce(json_extract(ledger_json, '$.demotion_count'), 0)), 0) as demotion_count,
                coalesce(sum(case when json_extract(ledger_json, '$.search_budget_state.status') = 'crowded' then 1 else 0 end), 0) as crowded_family_count
            from discovery_ledger
            """
        ).fetchone()
        summary = {
            "family_count": int(row["family_count"] or 0),
            "trial_count": int(row["trial_count"] or 0),
            "promotion_count": int(row["promotion_count"] or 0),
            "demotion_count": int(row["demotion_count"] or 0),
            "crowded_family_count": int(row["crowded_family_count"] or 0),
        }
        self._write_runtime_meta_json("discovery_summary", summary, updated_at_utc=utc_timestamp())
        self.conn.commit()
        return summary

    def _existing_search_nodes(self, node_refs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        if not node_refs:
            return {}
        out: dict[tuple[str, str], dict[str, Any]] = {}
        deduped = list(dict.fromkeys((str(family_id), str(node_key)) for family_id, node_key in node_refs if family_id and node_key))
        for chunk in self._chunked_pairs(deduped):
            values_sql = ",".join("(?, ?)" for _ in chunk)
            parameters: list[str] = []
            for family_id, node_key in chunk:
                parameters.extend([family_id, node_key])
            rows = self.conn.execute(
                f"""
                with wanted(family_id, node_key) as (
                    values {values_sql}
                )
                select family_id, node_key, parent_node_key, depth, visits, accept_count,
                       reject_count, reward_sum, reward_mean, best_reward, summary_json
                from search_nodes
                where (family_id, node_key) in (select family_id, node_key from wanted)
                """,
                tuple(parameters),
            ).fetchall()
            for row in rows:
                out[(str(row["family_id"]), str(row["node_key"]))] = {
                    "family_id": str(row["family_id"]),
                    "node_key": str(row["node_key"]),
                    "parent_node_key": row["parent_node_key"],
                    "depth": int(row["depth"] or 0),
                    "visits": int(row["visits"] or 0),
                    "accept_count": int(row["accept_count"] or 0),
                    "reject_count": int(row["reject_count"] or 0),
                    "reward_sum": float(row["reward_sum"] or 0.0),
                    "reward_mean": float(row["reward_mean"] or 0.0),
                    "best_reward": float(row["best_reward"] or 0.0),
                    "summary": json.loads(str(row["summary_json"])),
                }
        return out

    def _record_search_nodes(
        self,
        *,
        payload: Mapping[str, Any],
        sleeves_by_candidate: Mapping[str, Mapping[str, Any]],
        created_at_utc: str,
    ) -> None:
        node_updates: list[dict[str, Any]] = []
        for row in [self._normalize(item) for item in payload.get("candidates", []) or []]:
            search_row = self._candidate_search_view(row)
            candidate_id = str(search_row.get("candidate_id") or search_row.get("candidate_key") or "").strip()
            family_id = str(search_row.get("family_id") or search_row.get("family_stream_id") or search_row.get("family_key") or "").strip()
            node_key = str(search_row.get("candidate_key") or candidate_id).strip()
            if not family_id or not node_key:
                continue
            sleeve_row = sleeves_by_candidate.get(candidate_id) or {}
            promotion_state = str(sleeve_row.get("promotion_state") or "")
            node_updates.append(
                {
                    "family_id": family_id,
                    "node_key": node_key,
                    "parent_node_key": None
                    if search_row.get("search_parent_candidate_key") in (None, "")
                    else str(search_row.get("search_parent_candidate_key")),
                    "depth": int(search_row.get("search_depth") or 0),
                    "reward": self._candidate_reward_signal(search_row, promotion_state=promotion_state, accepted=True),
                    "accepted": True,
                    "summary": self._compact_candidate_store_view(search_row),
                }
            )
        for row in [self._normalize(item) for item in payload.get("rejected_candidates", []) or []]:
            family_id = str(row.get("family_stream_id") or row.get("family_key") or "").strip()
            node_key = str(row.get("candidate_key") or row.get("family_key") or "").strip()
            if not family_id or not node_key:
                continue
            node_updates.append(
                {
                    "family_id": family_id,
                    "node_key": node_key,
                    "parent_node_key": None
                    if row.get("search_parent_candidate_key") in (None, "")
                    else str(row.get("search_parent_candidate_key")),
                    "depth": int(row.get("search_depth") or 0),
                    "reward": self._candidate_reward_signal(row, promotion_state=None, accepted=False),
                    "accepted": False,
                    "summary": self._compact_candidate_store_view(row),
                }
            )
        if not node_updates:
            return
        existing_nodes = self._existing_search_nodes(
            [(str(item["family_id"]), str(item["node_key"])) for item in node_updates]
        )
        updated_nodes: dict[tuple[str, str], dict[str, Any]] = {}
        for item in node_updates:
            key = (str(item["family_id"]), str(item["node_key"]))
            current = dict(updated_nodes.get(key) or existing_nodes.get(key) or {})
            visits = int(current.get("visits") or 0) + 1
            accept_count = int(current.get("accept_count") or 0) + (1 if item["accepted"] else 0)
            reject_count = int(current.get("reject_count") or 0) + (0 if item["accepted"] else 1)
            reward_sum = float(current.get("reward_sum") or 0.0) + float(item["reward"])
            best_reward = max(float(current.get("best_reward") or item["reward"]), float(item["reward"]))
            updated_nodes[key] = {
                "family_id": str(item["family_id"]),
                "node_key": str(item["node_key"]),
                "parent_node_key": item["parent_node_key"],
                "depth": int(item["depth"]),
                "visits": visits,
                "accept_count": accept_count,
                "reject_count": reject_count,
                "reward_sum": reward_sum,
                "reward_mean": reward_sum / float(max(1, visits)),
                "best_reward": best_reward,
                "summary": dict(item["summary"]),
                "updated_at_utc": created_at_utc,
            }
        self.conn.executemany(
            """
            insert or replace into search_nodes(
                family_id, node_key, parent_node_key, depth, visits, accept_count,
                reject_count, reward_sum, reward_mean, best_reward, summary_json, updated_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    item["family_id"],
                    item["node_key"],
                    item["parent_node_key"],
                    item["depth"],
                    item["visits"],
                    item["accept_count"],
                    item["reject_count"],
                    item["reward_sum"],
                    item["reward_mean"],
                    item["best_reward"],
                    json.dumps(item["summary"], sort_keys=True),
                    item["updated_at_utc"],
                )
                for item in updated_nodes.values()
            ],
        )

    def _update_prior_bucket(self, bucket: dict[str, Any], key: str, *, reward: float, promotion_state: str | None) -> None:
        stats = dict(bucket.get(key) or {})
        count = int(stats.get("count") or 0) + 1
        reward_sum = float(stats.get("reward_sum") or 0.0) + float(reward)
        promoted = int(stats.get("promoted_count") or 0) + (1 if str(promotion_state or "").strip().lower() == "promoted" else 0)
        retired = int(stats.get("retired_count") or 0) + (1 if str(promotion_state or "").strip().lower() == "retired" else 0)
        stats.update(
            {
                "count": count,
                "reward_sum": reward_sum,
                "reward_mean": reward_sum / float(max(1, count)),
                "promoted_count": promoted,
                "promotion_rate": float(promoted) / float(max(1, count)),
                "retired_count": retired,
                "retirement_rate": float(retired) / float(max(1, count)),
            }
        )
        bucket[key] = stats

    def load_search_controller(self, *, max_candidate_rows: int = 2048) -> dict[str, Any]:
        node_rows = self.conn.execute(
            """
            select family_id, node_key, parent_node_key, depth, visits, accept_count, reject_count,
                   reward_sum, reward_mean, best_reward, summary_json, updated_at_utc
            from search_nodes
            order by updated_at_utc desc, family_id asc, node_key asc
            """
        ).fetchall()
        node_stats: dict[str, dict[str, Any]] = {}
        for row in node_rows:
            family_id = str(row["family_id"])
            family_bucket = node_stats.setdefault(family_id, {})
            family_bucket[str(row["node_key"])] = {
                "family_id": family_id,
                "node_key": str(row["node_key"]),
                "parent_node_key": row["parent_node_key"],
                "depth": int(row["depth"] or 0),
                "visits": int(row["visits"] or 0),
                "accept_count": int(row["accept_count"] or 0),
                "reject_count": int(row["reject_count"] or 0),
                "reward_sum": float(row["reward_sum"] or 0.0),
                "reward_mean": float(row["reward_mean"] or 0.0),
                "best_reward": float(row["best_reward"] or 0.0),
                "summary": json.loads(str(row["summary_json"])),
                "updated_at_utc": str(row["updated_at_utc"]),
            }

        candidate_rows = self.conn.execute(
            """
            select c.family_id, c.summary_json, css.promotion_state
            from candidates c
            left join current_sleeve_states css
              on css.candidate_id = c.candidate_id
            order by c.rowid desc
            limit ?
            """,
            (max(1, int(max_candidate_rows)),),
        ).fetchall()
        global_prior = {"clauses": {}, "fields": {}, "depths": {}}
        family_priors: dict[str, dict[str, Any]] = {}
        sample_count = 0
        for row in candidate_rows:
            family_id = str(row["family_id"] or "")
            candidate = self._candidate_search_view(json.loads(str(row["summary_json"])))
            promotion_state = None if row["promotion_state"] is None else str(row["promotion_state"])
            reward = self._candidate_reward_signal(candidate, promotion_state=promotion_state, accepted=True)
            sample_count += 1
            depth = str(int(candidate.get("predicate_clause_count") or candidate.get("search_depth") or 0))
            family_bucket = family_priors.setdefault(family_id, {"clauses": {}, "fields": {}, "depths": {}})
            self._update_prior_bucket(global_prior["depths"], depth, reward=reward, promotion_state=promotion_state)
            self._update_prior_bucket(family_bucket["depths"], depth, reward=reward, promotion_state=promotion_state)
            predicate = candidate.get("predicate")
            fields = [str(field).strip() for field in list(candidate.get("predicate_fields") or []) if str(field).strip()]
            for field in fields:
                self._update_prior_bucket(global_prior["fields"], field, reward=reward, promotion_state=promotion_state)
                self._update_prior_bucket(family_bucket["fields"], field, reward=reward, promotion_state=promotion_state)
            for clause in self._predicate_clauses(predicate if isinstance(predicate, Mapping) else {}):
                signature = self._clause_signature(clause)
                if not signature:
                    continue
                self._update_prior_bucket(global_prior["clauses"], signature, reward=reward, promotion_state=promotion_state)
                self._update_prior_bucket(family_bucket["clauses"], signature, reward=reward, promotion_state=promotion_state)
        family_budget: dict[str, dict[str, Any]] = {}
        ledger_rows = self.conn.execute(
            """
            select family_id, ledger_json
            from discovery_ledger
            order by last_updated_at desc, family_id asc
            """
        ).fetchall()
        crowded_family_count = 0
        for row in ledger_rows:
            ledger = json.loads(str(row["ledger_json"]))
            budget_state = dict(ledger.get("search_budget_state") or {})
            family_budget[str(row["family_id"])] = budget_state
            if str(budget_state.get("status") or "").strip().lower() == "crowded":
                crowded_family_count += 1
        return {
            "node_stats": node_stats,
            "family_budget": family_budget,
            "judge_prior": {
                "global": global_prior,
                "families": family_priors,
                "summary": {
                    "sample_count": sample_count,
                    "family_count": len(family_priors),
                    "node_count": sum(len(bucket) for bucket in node_stats.values()),
                    "clause_prior_count": len(global_prior["clauses"]),
                    "field_prior_count": len(global_prior["fields"]),
                    "crowded_family_count": crowded_family_count,
                },
            },
        }

    def record_lab_run(
        self,
        *,
        run_key: str,
        mode: str,
        lab_payload: Mapping[str, Any],
        latest_json_path: str | None,
        crowding_threshold: int = 250,
    ) -> dict[str, int]:
        created_at = utc_timestamp()
        payload = dict(lab_payload)
        manifest = dict(payload.get("manifest") or {})
        manifest_id = str(manifest.get("manifest_id") or "")
        candidates = [self._normalize(row) for row in payload.get("candidates", []) or []]
        trials = [self._normalize(row) for row in payload.get("trials", []) or []]
        sleeves = [self._normalize(row) for row in payload.get("sleeves", []) or []]
        attention = [self._normalize(row) for row in payload.get("attention", []) or []]
        sleeve_by_candidate = {str(row["candidate_id"]): row for row in sleeves}
        candidate_ids = [str(row["candidate_id"]) for row in candidates]
        family_ids = [str(row["family_id"]) for row in candidates]
        prior_states = self._latest_sleeve_states_for_candidates(candidate_ids)
        discovery_entries = self._current_discovery_entries(family_ids)
        discovery_summary = self.discovery_summary()

        if manifest_id:
            self.conn.execute(
                """
                insert or replace into manifests(manifest_id, manifest_json, created_at_utc)
                values (?, ?, ?)
                """,
                (manifest_id, json.dumps(manifest, sort_keys=True), created_at),
            )
        self.conn.execute(
            """
            insert or replace into lab_runs(
                run_key, mode, as_of_ms, as_of_utc, manifest_id, validation_state,
                summary_json, issues_json, latest_json_path, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_key,
                mode,
                int(payload.get("as_of_ms") or 0),
                str(payload.get("as_of_utc") or ""),
                manifest_id,
                str(payload.get("validation_state") or "calibrating"),
                json.dumps(payload.get("summary") or {}, sort_keys=True),
                json.dumps(payload.get("issues") or [], sort_keys=True),
                latest_json_path,
                created_at,
            ),
        )
        self.conn.execute("delete from candidates where run_key = ?", (run_key,))
        self.conn.execute("delete from trials where run_key = ?", (run_key,))
        self.conn.execute("delete from sleeves where run_key = ?", (run_key,))
        self.conn.execute("delete from attention where run_key = ?", (run_key,))
        candidate_insert_rows: list[tuple[Any, ...]] = []
        discovery_updates: dict[str, dict[str, Any]] = {}
        for row in candidates:
            promotion_state = None
            sleeve_row = sleeve_by_candidate.get(str(row["candidate_id"]))
            if sleeve_row is not None:
                promotion_state = str(sleeve_row.get("promotion_state") or "")
            candidate_insert_rows.append(
                (
                    run_key,
                    str(row["candidate_id"]),
                    str(row["family_id"]),
                    str(row["generator"]),
                    str(row["mechanism"]),
                    promotion_state,
                    json.dumps(self._compact_candidate_store_view(row), sort_keys=True),
                )
            )
            family_id = str(row["family_id"])
            existing = discovery_updates.get(family_id) or discovery_entries.get(family_id) or {
                "ledger_id": family_id,
                "family_id": family_id,
                "trial_count": 0,
                "active_candidates": 0,
                "retired_candidates": 0,
                "promotion_count": 0,
                "demotion_count": 0,
                "search_budget_state": {"status": "normal"},
                "last_updated_at": created_at,
            }
            existing["trial_count"] = int(existing.get("trial_count") or 0) + 1
            if promotion_state == "retired":
                existing["retired_candidates"] = int(existing.get("retired_candidates") or 0) + 1
            else:
                existing["active_candidates"] = int(existing.get("active_candidates") or 0) + 1
            prior_state = prior_states.get(str(row["candidate_id"]))
            if promotion_state in {"challenger", "promoted"} and prior_state not in {"challenger", "promoted"}:
                existing["promotion_count"] = int(existing.get("promotion_count") or 0) + 1
            if promotion_state == "retired" and prior_state in {"challenger", "promoted", "shadow"}:
                existing["demotion_count"] = int(existing.get("demotion_count") or 0) + 1
            existing["search_budget_state"] = {
                "status": "crowded" if int(existing["trial_count"]) >= max(1, int(crowding_threshold)) else "normal",
                "trial_count": int(existing["trial_count"]),
                "crowding_threshold": int(crowding_threshold),
            }
            existing["last_updated_at"] = created_at
            discovery_updates[family_id] = existing
        if candidate_insert_rows:
            self.conn.executemany(
                """
                insert or replace into candidates(
                    run_key, candidate_id, family_id, generator, mechanism, promotion_state, summary_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                """,
                candidate_insert_rows,
            )
        if trials:
            self.conn.executemany(
                """
                insert or replace into trials(
                    run_key, trial_id, candidate_id, manifest_id, evaluation_plan_id,
                    execution_semantics_version, summary_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        run_key,
                        str(row["trial_id"]),
                        str(row["candidate_id"]),
                        str(row["manifest_id"]),
                        str(row["evaluation_plan_id"]),
                        str(row["execution_semantics_version"]),
                        json.dumps(self._compact_trial_store_view(row), sort_keys=True),
                    )
                    for row in trials
                ],
            )
        if sleeves:
            self.conn.executemany(
                """
                insert or replace into sleeves(
                    run_key, sleeve_id, candidate_id, promotion_state, summary_json, updated_at_utc
                ) values (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        run_key,
                        str(row["sleeve_id"]),
                        str(row["candidate_id"]),
                        str(row["promotion_state"]),
                        json.dumps(self._compact_sleeve_store_view(row), sort_keys=True),
                        created_at,
                    )
                    for row in sleeves
                ],
            )
            self.conn.execute("delete from current_sleeve_states")
            self.conn.executemany(
                """
                insert or replace into current_sleeve_states(
                    candidate_id, promotion_state, updated_at_utc
                ) values (?, ?, ?)
                """,
                [
                    (
                        str(row["candidate_id"]),
                        str(row["promotion_state"]),
                        created_at,
                    )
                    for row in sleeves
                ],
            )
        if attention:
            self.conn.executemany(
                """
                insert or replace into attention(
                    run_key, attention_key, sleeve_id, candidate_id, trigger_state, significance_band, summary_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        run_key,
                        str(row["attention_key"]),
                        None if row.get("sleeve_id") in (None, "") else str(row["sleeve_id"]),
                        str(row["candidate_id"]),
                        str(row["trigger_state"]),
                        str(row["significance_band"]),
                        json.dumps(self._compact_attention_store_view(row), sort_keys=True),
                    )
                    for row in attention
                ],
            )
        if discovery_updates:
            self.conn.executemany(
                """
                insert or replace into discovery_ledger(family_id, ledger_json, last_updated_at)
                values (?, ?, ?)
                """,
                [
                    (family_id, json.dumps(entry, sort_keys=True), created_at)
                    for family_id, entry in discovery_updates.items()
                ],
            )
            for family_id, entry in discovery_updates.items():
                discovery_summary = self._merge_discovery_summary(
                    discovery_summary,
                    old_entry=discovery_entries.get(family_id),
                    new_entry=entry,
                )
            self._write_runtime_meta_json(
                "discovery_summary",
                discovery_summary,
                updated_at_utc=created_at,
            )

        self._record_search_nodes(
            payload=payload,
            sleeves_by_candidate=sleeve_by_candidate,
            created_at_utc=created_at,
        )
        self.conn.commit()
        return discovery_summary

    def prune_history(
        self,
        *,
        retain_lab_runs: int,
        retain_research_runs: int,
        incremental_vacuum_pages: int = 0,
    ) -> dict[str, int]:
        before = self.history_counts()
        stale_lab_run_keys = self._select_stale_lab_run_keys(keep_lab_runs=retain_lab_runs)
        stale_research_keys = self._select_stale_research_keys(keep_research_runs=retain_research_runs)
        deleted_any = False
        if stale_lab_run_keys:
            self._delete_rows_for_keys(table="candidates", key_column="run_key", keys=stale_lab_run_keys)
            self._delete_rows_for_keys(table="trials", key_column="run_key", keys=stale_lab_run_keys)
            self._delete_rows_for_keys(table="sleeves", key_column="run_key", keys=stale_lab_run_keys)
            self._delete_rows_for_keys(table="attention", key_column="run_key", keys=stale_lab_run_keys)
            self._delete_rows_for_keys(table="lab_runs", key_column="run_key", keys=stale_lab_run_keys)
            self.conn.execute(
                """
                delete from manifests
                where manifest_id not in (
                    select distinct manifest_id
                    from lab_runs
                    where manifest_id is not null and manifest_id != ''
                )
                """
            )
            deleted_any = True
        if stale_research_keys:
            self._delete_rows_for_keys(table="research_candidates", key_column="research_key", keys=stale_research_keys)
            self._delete_rows_for_keys(table="research_runs", key_column="research_key", keys=stale_research_keys)
            deleted_any = True
        self._write_runtime_meta_json("discovery_summary", self.discovery_summary(), updated_at_utc=utc_timestamp())
        vacuumed_pages = 0
        if deleted_any and incremental_vacuum_pages > 0:
            vacuumed_pages = self.maybe_run_incremental_vacuum(max_pages=incremental_vacuum_pages)
        if deleted_any:
            try:
                self.conn.execute("PRAGMA optimize")
            except sqlite3.DatabaseError:
                pass
        self.conn.commit()
        after = self.history_counts()
        return {
            "lab_runs_before": int(before["lab_runs"]),
            "lab_runs_after": int(after["lab_runs"]),
            "research_runs_before": int(before["research_runs"]),
            "research_runs_after": int(after["research_runs"]),
            "stale_lab_runs_pruned": len(stale_lab_run_keys),
            "stale_research_runs_pruned": len(stale_research_keys),
            "vacuumed_pages": int(vacuumed_pages),
        }

    def update_lab_run_summary(
        self,
        run_key: str,
        summary: Mapping[str, Any],
        *,
        latest_json_path: str | None = None,
    ) -> None:
        if latest_json_path is None:
            self.conn.execute(
                "update lab_runs set summary_json = ? where run_key = ?",
                (json.dumps(dict(summary), sort_keys=True), run_key),
            )
        else:
            self.conn.execute(
                "update lab_runs set summary_json = ?, latest_json_path = ? where run_key = ?",
                (json.dumps(dict(summary), sort_keys=True), latest_json_path, run_key),
            )
        self.conn.commit()

    def latest_lab_run(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "select * from lab_runs order by as_of_ms desc, created_at_utc desc limit 1"
        ).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["summary"] = json.loads(str(out.pop("summary_json")))
        out["issues"] = json.loads(str(out.pop("issues_json")))
        manifest_row = self.conn.execute(
            "select manifest_json from manifests where manifest_id = ?",
            (out["manifest_id"],),
        ).fetchone()
        out["manifest"] = None if manifest_row is None else json.loads(str(manifest_row["manifest_json"]))
        out["candidates"] = [
            json.loads(str(item["summary_json"]))
            for item in self.conn.execute(
                "select summary_json from candidates where run_key = ? order by candidate_id asc",
                (out["run_key"],),
            ).fetchall()
        ]
        out["trials"] = [
            json.loads(str(item["summary_json"]))
            for item in self.conn.execute(
                "select summary_json from trials where run_key = ? order by trial_id asc",
                (out["run_key"],),
            ).fetchall()
        ]
        out["sleeves"] = [
            json.loads(str(item["summary_json"]))
            for item in self.conn.execute(
                "select summary_json from sleeves where run_key = ? order by updated_at_utc desc, sleeve_id asc",
                (out["run_key"],),
            ).fetchall()
        ]
        out["attention"] = [
            json.loads(str(item["summary_json"]))
            for item in self.conn.execute(
                """
                select summary_json from attention
                where run_key = ?
                order by
                    case trigger_state when 'trigger' then 0 when 'trigger' then 0 when 'setup' then 1 when 'setup' then 1 else 2 end,
                    case significance_band when 'high' then 0 when 'medium' then 1 else 2 end,
                    attention_key asc
                """,
                (out["run_key"],),
            ).fetchall()
        ]
        out["discovery_ledger"] = [
            json.loads(str(item["ledger_json"]))
            for item in self.conn.execute(
                "select ledger_json from discovery_ledger order by family_id asc"
            ).fetchall()
        ]
        return out

    def record_research_run(
        self,
        *,
        research_key: str,
        request_key: str,
        source_job_key: str | None,
        summary: str,
        request_payload: dict[str, Any],
        scoreboard: dict[str, Any],
        latest_json_path: str | None,
        candidates: Iterable[dict[str, Any]],
    ) -> None:
        created_at = utc_timestamp()
        self.conn.execute(
            """
            insert or replace into research_runs(
                research_key, request_key, source_job_key, summary, request_json,
                scoreboard_json, latest_json_path, created_at_utc
            ) values (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                research_key,
                request_key,
                source_job_key,
                summary,
                json.dumps(request_payload, sort_keys=True),
                json.dumps(scoreboard, sort_keys=True),
                latest_json_path,
                created_at,
            ),
        )
        self.conn.execute("delete from research_candidates where research_key = ?", (research_key,))
        candidate_rows = [dict(row) for row in candidates]
        if candidate_rows:
            self.conn.executemany(
                """
                insert or replace into research_candidates(
                    research_key, candidate_key, indicator_type, timeframe, approach_side,
                    stop_distance_pct, holding_hours, promoted, retired, summary_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        research_key,
                        str(row["candidate_key"]),
                        str(row["indicator_type"]),
                        str(row["timeframe"]),
                        str(row["approach_side"]),
                        float(row["stop_distance_pct"]),
                        int(row["holding_hours"]),
                        1 if bool(row.get("promoted")) else 0,
                        1 if bool(row.get("retired")) else 0,
                        json.dumps(self._compact_research_candidate_store_view(row), sort_keys=True),
                    )
                    for row in candidate_rows
                ],
            )
        self.conn.commit()

    def latest_research_run(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "select * from research_runs order by created_at_utc desc limit 1"
        ).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["request"] = json.loads(str(out.pop("request_json")))
        out["scoreboard"] = json.loads(str(out.pop("scoreboard_json")))
        out["candidates"] = [
            json.loads(str(item["summary_json"]))
            for item in self.conn.execute(
                """
                select summary_json
                from research_candidates
                where research_key = ?
                order by promoted desc, retired asc, rowid asc
                """,
                (out["research_key"],),
            ).fetchall()
        ]
        return out
