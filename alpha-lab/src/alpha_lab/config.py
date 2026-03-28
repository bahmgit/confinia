from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any

try:
    import tomllib  # type: ignore[attr-defined]
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]


@dataclass(frozen=True)
class AlphaLabConfig:
    root: Path
    raw: dict[str, Any]

    def _section(self, name: str) -> dict[str, Any]:
        defaults = _DEFAULT_CONFIG.get(name, {})
        current = self.raw.get(name, {})
        if isinstance(defaults, dict) and isinstance(current, dict):
            return _merge_defaults(defaults, current)
        if isinstance(current, dict):
            return current
        return {}

    @property
    def runtime(self) -> dict[str, Any]:
        return self._section("runtime")

    @property
    def output(self) -> dict[str, Any]:
        return self._section("output")

    @property
    def polling(self) -> dict[str, Any]:
        return self._section("polling")

    @property
    def data(self) -> dict[str, Any]:
        return self._section("data")

    @property
    def event_bars(self) -> dict[str, Any]:
        return self._section("event_bars")

    @property
    def features(self) -> dict[str, Any]:
        return self._section("features")

    @property
    def policy(self) -> dict[str, Any]:
        return self._section("policy")

    @property
    def evaluation(self) -> dict[str, Any]:
        return self._section("evaluation")

    @property
    def experiment(self) -> dict[str, Any]:
        return self._section("experiment")

    @property
    def predicate_search(self) -> dict[str, Any]:
        return self._section("predicate_search")

    @property
    def search_controller(self) -> dict[str, Any]:
        return self._section("search_controller")

    @property
    def research_charter(self) -> dict[str, Any]:
        return self._section("research_charter")

    @property
    def study(self) -> dict[str, Any]:
        return self._section("study")

    @property
    def sequence_model(self) -> dict[str, Any]:
        return self._section("sequence_model")

    @property
    def domain(self) -> dict[str, Any]:
        return self._section("domain")

    def resolve_path(self, raw: str) -> Path:
        expanded = _expand_env(raw)
        path = Path(expanded)
        if path.is_absolute():
            return path
        return (self.root / expanded).resolve()


_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_POLICY_INPUT_PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "postgres_policy_input": {
        "aliases": ("postgres", "reference"),
        "required_all": ("market_core_dsn", "market_indicator_dsn", "macro_dsn", "options_dsn"),
    },
    "file_policy_input": {
        "aliases": ("file",),
        "required_all": ("policy_input_json_path",),
    },
}

_DEFAULT_CONFIG: dict[str, Any] = {
    "runtime": {
        "db_statement_timeout_ms": 60_000,
        "trade_bar_statement_timeout_ms": 240_000,
        "sqlite_busy_timeout_ms": 15_000,
        "sqlite_journal_mode": "WAL",
        "sqlite_synchronous": "NORMAL",
        "sqlite_auto_vacuum": "INCREMENTAL",
        "sqlite_incremental_vacuum_pages": 4096,
    },
    "output": {
        "max_snapshot_age_ms": 900_000,
        "max_live_registry_rows": 16,
        "retain_artifact_runs": 288,
        "retain_state_runs": 12,
        "retain_research_runs": 48,
        "prune_buffer_runs": 4,
        "persist_raw_events_modes": ["backfill", "live"],
        "persist_raw_evaluations_modes": ["backfill", "live"],
        "publish_max_candidates": 48,
        "publish_max_attention": 24,
        "publish_max_focus": 12,
        "publish_max_sleeves": 64,
    },
    "polling": {
        "poll_sec": 300,
    },
    "data": {
        "provider": "postgres_policy_input",
        "exchange": "primary",
        "symbol": "PRIMARY-USD",
        "macro_series_source": "fred",
        "options_surface_metrics_relation": "options_surface_metrics",
        "policy_input_json_path": "",
        "relation_overrides": {},
    },
    "domain": {
        "asset_label": "PRIMARY",
        "asset_code": "PRIMARY",
        "asset_scope": "primary_asset",
        "perp_label": "primary_perp",
        "options_label": "primary_options",
        "put_structure_label": "primary_put_structure",
        "call_structure_label": "primary_call_structure",
    },
    "event_bars": {
        "lookback_hours": 720,
        "bar_ms": 60_000,
    },
    "features": {
        "context_feature_blocks": [
            "micro",
            "realized_vol",
            "return_zscore",
            "spread_stats",
            "ofi",
            "queue_imbalance",
            "base_imbalance",
        ],
        "macro_series_ids": [
            "DGS10",
            "T10Y2Y",
            "DTWEXBGS",
            "VIXCLS",
            "NFCI",
            "BAMLH0A0HYM2",
        ],
    },
    "policy": {
        "stop_distances_pct": [0.5, 1.0, 2.0, 3.0, 4.0, 5.0],
        "holding_hours": [2, 6, 12, 24],
        "min_events_per_family": 12,
        "min_ready_families": 3,
        "min_ready_events": 48,
        "min_expectancy_bps": 5.0,
        "max_registry_distance_bps": 150.0,
        "wake_distance_bps": 35.0,
        "trigger_zone_bps": 8.0,
        "recent_window_events": 24,
        "high_significance_threshold": 0.65,
        "medium_significance_threshold": 0.4,
    },
    "evaluation": {
        "drift_penalty_ratio": 0.75,
        "recent_weight": 0.55,
        "sample_scale": 64.0,
        "challenger_min_events": 12,
        "promoted_min_events": 24,
        "challenger_significance_threshold": 0.4,
        "promoted_significance_threshold": 0.75,
        "search_budget_trial_threshold": 250,
        "parallel_family_workers": 4,
        "parallel_batch_factor": 3,
        "parallel_min_family_count": 12,
        "parallel_scoring_timeout_sec": 900,
    },
    "predicate_search": {
        "max_numeric_fields": 32,
        "max_pairwise_numeric_fields": 8,
        "max_categorical_fields": 8,
        "max_categorical_values": 6,
        "max_clause_depth": 3,
        "beam_width": 10,
        "max_expansions_per_depth": 48,
        "max_single_predicates_per_base": 16,
        "max_pairwise_predicates_per_base": 24,
        "max_candidates_per_base": 16,
        "min_events_per_predicate": 6,
        "min_support_ratio": 0.12,
        "min_edge_lift_bps": 2.0,
        "min_pairwise_lift_bps": 3.0,
        "max_rejected_candidates": 12,
    },
    "search_controller": {
        "progressive_widening_base_children": 6,
        "progressive_widening_growth": 2.5,
        "max_children_per_parent": 18,
        "family_prior_weight": 0.65,
        "judge_weight": 0.28,
        "history_weight": 0.34,
        "exploration_weight": 0.24,
        "judge_min_observations": 3,
        "judge_max_candidate_rows": 1024,
        "crowded_child_scale": 0.55,
        "crowded_expansion_scale": 0.70,
        "crowded_support_ratio_bump": 0.04,
        "crowded_min_lift_bps_bump": 1.0,
        "crowded_seed_penalty": 0.12,
    },
    "research_charter": {
        "title": "Continuous Event-Conditioned Strategy Research",
        "objective": "Continuously discover, test, keep, discard, promote, and retire event-conditioned strategy sleeves over the configured market, derivatives, macro, and contextual state.",
        "event_universe": "Configured event anchors define the event universe; conditional predicates, expression choices, and risk logic define the strategies.",
        "mutable_surface": [
            "predicate_program",
            "execution_program",
            "verification_program",
            "stop_distance_pct",
            "holding_hours",
            "instrument_expression",
            "hedge_overlay",
        ],
        "truth_arbiter": "deterministic_replay",
        "simplicity_bias": "Prefer simpler sleeves when empirical quality is comparable.",
        "keep_rule": "Keep only candidates that improve empirical quality enough to survive promotion and drift rules.",
        "discard_rule": "Discard rejected or dominated branches; preserve them only as institutional memory.",
        "memory_rule": "Every promotion, retirement, ablation, and rejected branch should compound lab memory.",
    },
    "experiment": {
        "default_indicator_limit": 16,
        "default_stop_grid": [0.5, 1.0, 2.0, 3.0],
        "default_holding_hours": [2, 6, 12, 24],
        "default_min_improvement_fraction": 0.05,
    },
    "study": {
        "enabled": True,
        "archive_root": "runtime/study_archive",
        "top_promoted_sleeves": 24,
        "top_challenger_sleeves": 24,
        "top_attention_rows": 16,
        "top_rejected_candidates": 16,
        "top_ablation_rows": 16,
    },
    "sequence_model": {
        "enabled": False,
        "model_path": "runtime/models/sequence_state_model.json",
        "context_bars": 64,
        "hidden_size": 16,
        "max_training_samples": 4096,
        "sample_step_bars": 5,
        "epochs": 36,
        "learning_rate": 0.03,
        "weight_decay": 0.0001,
        "batch_size": 64,
        "validation_fraction": 0.2,
        "gradient_clip_norm": 5.0,
        "seed": 7,
        "excluded_input_columns": ["close_px"],
        "targets": {
            "seq_future_flow_context_score_horizon_bars": 30,
            "seq_future_vol_stress_score_horizon_bars": 60,
            "seq_future_options_context_score_horizon_bars": 120,
            "seq_future_macro_context_score_horizon_bars": 240,
            "seq_future_range_context_score_horizon_bars": 60,
            "seq_future_range_context_score_scale_bps": 35.0,
        },
        "inference": {
            "confidence_soft_cap": 3.0,
        },
    },
}


def _expand_env_string(value: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        resolved = os.environ.get(key)
        if resolved is None:
            raise RuntimeError(f"missing environment variable referenced in alpha-lab config: {key}")
        return resolved

    return _ENV_PATTERN.sub(replace, value)


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _expand_env_string(value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value


def _merge_defaults(defaults: Any, overrides: Any) -> Any:
    if isinstance(defaults, dict) and isinstance(overrides, dict):
        merged = {key: _merge_defaults(value, overrides.get(key)) for key, value in defaults.items()}
        for key, value in overrides.items():
            if key not in merged:
                merged[key] = value
        return merged
    if overrides is None:
        return defaults
    return overrides


def _resolve_extends_path(base_path: Path, raw: str) -> Path:
    candidate = Path(str(raw).strip()).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (base_path.parent / candidate).resolve()


def canonical_trigger_state(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text == "trigger":
        return "trigger"
    if text == "setup":
        return "setup"
    return text or "monitor"


def render_trigger_state(config: AlphaLabConfig, canonical: str) -> str:
    del config
    return canonical_trigger_state(canonical)


def load_config(path: Path) -> AlphaLabConfig:
    source = _expand_env(_load_toml(path))
    payload = _merge_defaults(_DEFAULT_CONFIG, source)
    required = ["runtime", "output", "polling", "data"]
    missing = [section for section in required if section not in payload]
    if missing:
        raise RuntimeError(f"alpha-lab config missing sections: {', '.join(missing)}")
    payload["data"]["provider"] = normalize_policy_input_provider(payload.get("data") or {})
    issues = validate_alpha_lab_config(payload)
    if issues:
        raise RuntimeError(f"alpha-lab config invalid: {'; '.join(issues)}")
    return AlphaLabConfig(root=path.parent.parent.resolve(), raw=payload)


def _load_toml(path: Path, *, _seen: set[Path] | None = None) -> dict[str, Any]:
    seen = set(_seen or set())
    resolved = path.resolve()
    if resolved in seen:
        raise RuntimeError(f"alpha-lab config extends cycle detected: {resolved}")
    seen.add(resolved)
    payload = tomllib.loads(resolved.read_text(encoding="utf-8"))
    extends = payload.pop("extends", None)
    if extends in (None, "", []):
        return payload
    merged: dict[str, Any] = {}
    parents = extends if isinstance(extends, list) else [extends]
    for item in parents:
        parent_payload = _load_toml(_resolve_extends_path(resolved, str(item)), _seen=seen)
        merged = _merge_defaults(merged, parent_payload)
    return _merge_defaults(merged, payload)


def normalize_policy_input_provider(data_cfg: dict[str, Any]) -> str:
    raw = str(data_cfg.get("provider") or "").strip().lower()
    if not raw:
        return "postgres_policy_input"
    for name, spec in _POLICY_INPUT_PROVIDER_SPECS.items():
        aliases = {name.lower(), *(str(item).strip().lower() for item in spec.get("aliases", ()) if str(item).strip())}
        if raw in aliases:
            return name
    supported = ", ".join(sorted(_POLICY_INPUT_PROVIDER_SPECS))
    raise RuntimeError(f"unsupported alpha-lab policy input provider: {raw} (supported: {supported})")


def validate_alpha_lab_config(payload: dict[str, Any]) -> list[str]:
    data_cfg = dict(payload.get("data") or {})
    provider = normalize_policy_input_provider(data_cfg)
    spec = _POLICY_INPUT_PROVIDER_SPECS[provider]
    issues: list[str] = []
    for key in spec.get("required_all", ()):
        value = data_cfg.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(f"data:{provider}:missing_{key}")
    return issues
