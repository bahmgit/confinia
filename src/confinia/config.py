from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Dict, List

try:
    import tomllib  # type: ignore[attr-defined]
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]

from .providers import (
    normalize_data_sources_config,
    normalize_program_runtime_config,
    validate_data_sources_config,
    validate_program_runtime_config,
)
from .domain_profile import materialize_domain_overlay


_PROGRAM_DEFAULTS: Dict[str, Any] = {
    "agent_runtime": {
        "default_backend": "codex_cli",
        "default_profile": "openai_auth",
        "profiles": {
            "openai_auth": {
                "backend": "codex_cli",
                "provider_mode": "openai_auth",
                "codex_bin": "codex",
            }
        },
        "role_profiles": {},
        "control": {
            "host": "127.0.0.1",
            "port": 8765,
            "open_browser": True,
        },
    },
    "research_packet": {
        "required_trade_windows": ["5m", "1h", "4h"],
        "directional_confirmation_windows": ["5m", "1h"],
        "required_consecutive_admissible_packets": 2,
        "max_trade_end_lag_ms": 120_000,
        "max_orderbook_age_ms": 120_000,
        "max_indicator_age_ms": 120_000,
        "max_confirmation_gap_ms": 3_600_000,
        "min_trade_return_samples": 1,
    },
    "forum": {
        "max_context_posts": 64,
        "max_rounds": 2,
        "require_scarce_escalation": True,
    },
    "memory": {
        "max_active_hypotheses": 12,
        "max_memory_notes": 16,
        "max_docket_items": 12,
    },
    "context_files": {
        "enabled": True,
        "names": ["CONFINIA.md", "AGENTS.md"],
        "max_parent_hops": 6,
        "max_chars_per_file": 8000,
        "max_files": 8,
        "scan_for_injection": True,
        "block_on_injection": True,
    },
    "research_jobs": {
        "fallback_max_runtime_seconds": 1800,
    },
    "domain": {
        "asset_label": "PRIMARY",
        "asset_code": "PRIMARY",
        "price_symbol": "PRIMARY-USD",
        "asset_scope": "primary_asset",
        "perp_label": "primary_perp",
        "options_label": "primary_options",
        "put_structure_label": "primary_put_structure",
        "call_structure_label": "primary_call_structure",
        "macro_thesis_kind": "macro_context_thesis",
        "generated_root": "var/domain/generated",
        "profile_path": "var/domain/profile.toml",
        "exchange_id": "primary",
        "position_backend_label": "Position Backend",
    },
    "frontier": {
        "max_recent_reports": 12,
        "max_recent_publications": 12,
    },
    "notifier": {
        "data_sources_path": "ops/confinia/config/data_sources.toml",
        "alpha_lab_promotion_notify": True,
        "event_types": [
            "operator_review_required",
            "operator_ping",
            "action_proposed",
            "cycle_failed",
            "guardian_restart_failed",
        ],
    },
    "guardian": {
        "poll_sec": 60,
        "restart_cooldown_sec": 900,
        "failures_before_restart": 2,
        "service_label_prefix": "ai.confinia",
    },
    "cases": {
        "max_open_cases": 24,
        "max_cases_per_run": 3,
        "max_case_budget": 6,
        "max_cross_context_cases_per_run": 1,
        "max_hypothesis_cases_per_run": 1,
        "max_event_cases_per_run": 1,
        "max_domain_cases_per_run": 1,
        "max_review_queue_cases_per_run": 1,
        "max_review_cases_per_run": 3,
        "max_case_posts": 24,
        "max_case_events": 16,
        "max_case_hypotheses": 8,
        "max_case_context_nodes": 24,
        "default_sleep_seconds": 1800,
        "route_active_hypotheses": True,
        "route_non_due_active_hypotheses": False,
        "route_domain_cases": True,
        "specialist_activation": {
            "flow_source_events": ["price_move", "flow_regime_change", "event_trigger", "event_setup", "event_state_change"],
            "flow_trigger_states": ["setup", "trigger"],
            "options_source_events": ["options_iv_move", "options_surface_change"],
            "macro_source_events": ["macro_update"],
            "macro_regime_statuses": ["stressed", "risk_off", "fragile"],
            "external_case_kinds": ["cross_context_research", "macro_regime", "options_surface"],
            "external_source_events": ["macro_update", "options_surface_change", "options_iv_move"],
            "external_min_priority": 4,
            "review_disable_external": True,
        },
    },
    "deployment": {
        "max_active_sleeves": 8,
        "max_watchlist_rows": 8,
        "defensive_skew_abs_threshold": 0.03,
        "approval_required_for_active": True,
        "book_watch_statuses": ["approved", "shadow_active", "paper_risk", "active"],
        "book_active_statuses": ["shadow_active", "paper_risk", "active"],
        "book_blocked_statuses": ["retired"],
        "book_status_factors": {
            "approved": 0.0,
            "shadow_active": 1.0,
            "paper_risk": 1.05,
            "active": 1.10,
            "retired": 0.0,
        },
        "attention_state_factors": {
            "promoted": 1.0,
            "challenger": 0.7,
            "shadow": 0.35,
            "research": 0.15,
            "retired": 0.0,
        },
        "trigger_factors": {
            "trigger": 1.0,
            "setup": 0.75,
            "monitor": 0.35,
        },
        "significance_band_factors": {
            "high": 1.0,
            "medium": 0.7,
            "monitor": 0.4,
        },
        "regime_thresholds": {
            "stressed_vol": 0.55,
            "stressed_macro": -0.45,
            "supportive_flow": 0.30,
            "supportive_macro": 0.15,
            "supportive_max_vol": 0.35,
            "fragile_options": 0.45,
            "fragile_macro": 0.0,
        },
        "alignment": {
            "promotion_promoted": 1.10,
            "promotion_challenger": 1.0,
            "promotion_other": 0.75,
            "drift_degrading": 0.8,
            "drift_broken": 0.25,
            "stressed_long": 0.45,
            "stressed_short": 0.75,
            "supportive_long": 1.05,
            "supportive_other": 0.75,
            "fragile": 0.85,
            "reduced_delta_regime_bonus": 1.05,
            "hedged_regime_bonus": 1.10,
        },
        "judge_alignment": {
            "judge_prior_weight": 0.10,
            "history_weight": 0.08,
            "controller_weight": 0.05,
            "minimum": 0.60,
            "maximum": 1.25,
        },
        "sequence_state_blend": {
            "enabled": True,
            "minimum_confidence": 0.35,
            "flow_weight": 0.25,
            "vol_weight": 0.25,
            "options_weight": 0.25,
            "macro_weight": 0.20,
            "range_stress_weight": 0.20,
        },
    },
}

_DATA_SOURCES_DEFAULTS: Dict[str, Any] = {
    "web": {
        "enabled": True,
        "require_citations": True,
        "max_sources_per_cycle": 12,
    },
    "alpha_lab": {
        "enabled": True,
        "required": False,
        "max_snapshot_age_ms": 21_600_000,
        "max_candidate_rows": 24,
        "max_attention_rows": 16,
        "max_focus_rows": 6,
        "max_sleeve_rows": 12,
    },
    "position_backend": {
        "enabled": True,
        "timeout_s": 3,
        "required": True,
    },
}


def _config_root(path: Path) -> Path:
    resolved = path.resolve()
    if (
        resolved.parent.name == "config"
        and resolved.parent.parent.name == "confinia"
        and resolved.parent.parent.parent.name == "ops"
    ):
        return resolved.parents[3]
    return resolved.parent


def _runtime_root_from_raw(config_path: Path, raw: Dict[str, Any]) -> Path:
    runtime = raw.get("runtime")
    if not isinstance(runtime, dict):
        return _config_root(config_path)
    raw_root = str(runtime.get("root_dir") or "").strip()
    if not raw_root:
        return _config_root(config_path)
    expanded = os.path.expandvars(raw_root)
    path = Path(expanded).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (_config_root(config_path) / path).resolve()


def _kernel_root(runtime_root: Path) -> Path:
    direct = runtime_root / "ops" / "confinia" / "prompts"
    if direct.exists():
        return runtime_root
    package_root = Path(__file__).resolve().parents[2]
    if (package_root / "ops" / "confinia" / "prompts").exists():
        return package_root
    return runtime_root


@dataclass(frozen=True)
class ProgramConfig:
    root: Path
    raw: Dict[str, Any]

    @property
    def program(self) -> Dict[str, Any]:
        return self.raw["program"]

    @property
    def runtime(self) -> Dict[str, Any]:
        return self.raw["runtime"]

    @property
    def operator(self) -> Dict[str, Any]:
        return self.raw["operator"]

    @property
    def data(self) -> Dict[str, Any]:
        return self.raw["data"]

    @property
    def research_packet(self) -> Dict[str, Any]:
        return self.raw["research_packet"]

    @property
    def forum(self) -> Dict[str, Any]:
        return self.raw["forum"]

    @property
    def memory(self) -> Dict[str, Any]:
        return self.raw["memory"]

    @property
    def context_files(self) -> Dict[str, Any]:
        return self.raw.get("context_files", {})

    @property
    def dialogue(self) -> Dict[str, Any]:
        return self.raw.get("dialogue", {})

    @property
    def supervisor(self) -> Dict[str, Any]:
        return self.raw["supervisor"]

    @property
    def artifacts(self) -> Dict[str, Any]:
        return self.raw["artifacts"]

    @property
    def output(self) -> Dict[str, Any]:
        return self.raw["output"]

    @property
    def agent_roster(self) -> Dict[str, Any]:
        return self.raw["agent_roster"]

    @property
    def agent_runtime(self) -> Dict[str, Any]:
        return self.raw["agent_runtime"]

    @property
    def prompting(self) -> Dict[str, Any]:
        return self.raw["prompting"]

    @property
    def positions(self) -> Dict[str, Any]:
        return self.raw["positions"]

    @property
    def quant_engineering(self) -> Dict[str, Any]:
        return self.raw["quant_engineering"]

    @property
    def publishing(self) -> Dict[str, Any]:
        return self.raw["publishing"]

    @property
    def analysis(self) -> Dict[str, Any]:
        return self.raw["analysis"]

    @property
    def domain(self) -> Dict[str, Any]:
        return self.raw.get("domain", {})

    @property
    def frontier(self) -> Dict[str, Any]:
        return self.raw.get("frontier", {})

    @property
    def notifier(self) -> Dict[str, Any]:
        return self.raw.get("notifier", {})

    @property
    def guardian(self) -> Dict[str, Any]:
        return self.raw.get("guardian", {})

    @property
    def research_jobs(self) -> Dict[str, Any]:
        return self.raw.get("research_jobs", {})

    @property
    def proposal_evaluation(self) -> Dict[str, Any]:
        return self.raw.get("proposal_evaluation", {})

    @property
    def compatibility(self) -> Dict[str, Any]:
        return self.raw.get("compatibility", {})

    @property
    def cases(self) -> Dict[str, Any]:
        return self.raw["cases"]

    @property
    def deployment(self) -> Dict[str, Any]:
        return self.raw.get("deployment", {})

    def resolve_path(self, raw: str) -> Path:
        return (self.root / raw).resolve()

    def prompt_paths(self) -> List[Path]:
        prompting = self.prompting
        keys = [
            "constitution_path",
            "research_program_path",
            "default_mandate_program_path",
            "analysis_worker_program_path",
            "memory_curator_program_path",
            "operator_directive_prompt_path",
            "system_prompt_path",
            "regime_scout_prompt_path",
            "flow_scout_prompt_path",
            "options_scout_prompt_path",
            "macro_scout_prompt_path",
            "portfolio_scout_prompt_path",
            "external_research_desk_prompt_path",
            "research_editor_prompt_path",
            "research_skeptic_prompt_path",
            "chief_strategist_prompt_path",
            "memory_curator_prompt_path",
            "quant_engineer_prompt_path",
            "analysis_worker_prompt_path",
            "frontier_explorer_prompt_path",
            "expert_schema_path",
            "research_editor_schema_path",
            "skeptic_schema_path",
            "chief_schema_path",
            "memory_schema_path",
            "engineer_schema_path",
            "analysis_schema_path",
            "frontier_schema_path",
        ]
        paths: List[Path] = []
        seen: set[str] = set()
        for key in keys:
            if key not in prompting:
                continue
            raw = prompting[key]
            if isinstance(raw, list):
                values = [self.resolve_path(str(item)) for item in raw if str(item).strip()]
            else:
                values = [self.resolve_path(str(raw))]
            for path in values:
                token = str(path)
                if token in seen:
                    continue
                seen.add(token)
                paths.append(path)
        return paths

    def constitution_prompt_path(self) -> Path:
        prompting = self.prompting
        raw = prompting.get("constitution_path") or prompting.get("research_program_path")
        if not raw:
            raise RuntimeError("program config missing prompting.constitution_path (or research_program_path)")
        return self.resolve_path(str(raw))

    def default_mandate_program_path(self) -> Path | None:
        raw = self.prompting.get("default_mandate_program_path")
        if raw in (None, ""):
            return None
        return self.resolve_path(str(raw))

    def role_program_map(self) -> Dict[str, List[Path]]:
        prompting = self.prompting
        mapping: Dict[str, List[Path]] = {}
        key_map = {
            "analysis_worker": "analysis_worker_program_path",
            "memory_curator": "memory_curator_program_path",
        }
        for role_name, key in key_map.items():
            raw = prompting.get(key)
            if raw in (None, ""):
                continue
            if isinstance(raw, list):
                values = [self.resolve_path(str(item)) for item in raw if str(item).strip()]
            else:
                values = [self.resolve_path(str(raw))]
            if values:
                mapping[role_name] = values
        return mapping

    def role_prompt_map(self) -> Dict[str, Path]:
        prompting = self.prompting
        return {
            "regime_scout": self.resolve_path(prompting["regime_scout_prompt_path"]),
            "flow_scout": self.resolve_path(prompting["flow_scout_prompt_path"]),
            "options_scout": self.resolve_path(prompting["options_scout_prompt_path"]),
            "macro_scout": self.resolve_path(prompting["macro_scout_prompt_path"]),
            "portfolio_scout": self.resolve_path(prompting["portfolio_scout_prompt_path"]),
            "external_research_desk": self.resolve_path(prompting["external_research_desk_prompt_path"]),
            "research_editor": self.resolve_path(prompting["research_editor_prompt_path"]),
            "research_skeptic": self.resolve_path(prompting["research_skeptic_prompt_path"]),
            "chief_strategist": self.resolve_path(prompting["chief_strategist_prompt_path"]),
            "memory_curator": self.resolve_path(prompting["memory_curator_prompt_path"]),
            "quant_engineer": self.resolve_path(prompting["quant_engineer_prompt_path"]),
            "analysis_worker": self.resolve_path(prompting["analysis_worker_prompt_path"]),
            **(
                {"frontier_explorer": self.resolve_path(prompting["frontier_explorer_prompt_path"])}
                if "frontier_explorer_prompt_path" in prompting
                else {}
            ),
        }

    def schema_map(self) -> Dict[str, Path]:
        prompting = self.prompting
        return {
            "expert": self.resolve_path(prompting["expert_schema_path"]),
            "research_editor": self.resolve_path(prompting["research_editor_schema_path"]),
            "skeptic": self.resolve_path(prompting["skeptic_schema_path"]),
            "chief": self.resolve_path(prompting["chief_schema_path"]),
            "memory": self.resolve_path(prompting["memory_schema_path"]),
            "engineer": self.resolve_path(prompting["engineer_schema_path"]),
            "analysis": self.resolve_path(prompting["analysis_schema_path"]),
            **(
                {"frontier": self.resolve_path(prompting["frontier_schema_path"])}
                if "frontier_schema_path" in prompting
                else {}
            ),
        }


@dataclass(frozen=True)
class DataSourcesConfig:
    root: Path
    raw: Dict[str, Any]

    @property
    def market_core(self) -> Dict[str, Any]:
        return self.raw["market_core"]

    @property
    def market_indicator(self) -> Dict[str, Any]:
        return self.raw["market_indicator"]

    @property
    def macro(self) -> Dict[str, Any]:
        return self.raw["macro"]

    @property
    def options(self) -> Dict[str, Any]:
        return self.raw["options"]

    @property
    def web(self) -> Dict[str, Any]:
        return self.raw["web"]

    @property
    def alpha_lab(self) -> Dict[str, Any]:
        return self.raw["alpha_lab"]

    @property
    def position_backend(self) -> Dict[str, Any]:
        return self.raw.get("position_backend", {})

    @property
    def compatibility(self) -> Dict[str, Any]:
        return self.raw.get("compatibility", {})



def _resolve_extends_path(base_path: Path, raw: str) -> Path:
    candidate = Path(str(raw).strip()).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (base_path.parent / candidate).resolve()


def _load_toml(path: Path, *, _seen: set[Path] | None = None) -> Dict[str, Any]:
    seen = set(_seen or set())
    resolved = path.resolve()
    if resolved in seen:
        raise RuntimeError(f"config extends cycle detected: {resolved}")
    seen.add(resolved)
    payload = tomllib.loads(resolved.read_text(encoding="utf-8"))
    extends = payload.pop("extends", None)
    if extends in (None, "", []):
        return payload
    merged: Dict[str, Any] = {}
    parents = extends if isinstance(extends, list) else [extends]
    for item in parents:
        parent_payload = _load_toml(_resolve_extends_path(resolved, str(item)), _seen=seen)
        merged = _merge_defaults(merged, parent_payload)
    return _merge_defaults(merged, payload)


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


def load_program(path: Path) -> ProgramConfig:
    source = _load_toml(path)
    raw = _merge_defaults(_PROGRAM_DEFAULTS, source)
    raw = normalize_program_runtime_config(raw)
    runtime_root = _runtime_root_from_raw(path.resolve(), raw)
    materialize_domain_overlay(
        runtime_root=runtime_root,
        kernel_root=_kernel_root(runtime_root),
        raw_program=raw,
        raw_data_sources={},
    )
    required = [
        "program",
        "runtime",
        "operator",
        "data",
        "research_packet",
        "forum",
        "memory",
        "context_files",
        "supervisor",
        "artifacts",
        "output",
        "agent_roster",
        "positions",
        "quant_engineering",
        "publishing",
        "analysis",
        "domain",
        "cases",
        "agent_runtime",
        "prompting",
    ]
    missing = [name for name in required if name not in raw]
    if missing:
        raise RuntimeError(f"program config missing sections: {', '.join(missing)}")
    issues = validate_program_runtime_config(raw)
    if issues:
        raise RuntimeError(f"program config invalid: {'; '.join(issues)}")
    return ProgramConfig(root=runtime_root, raw=raw)


def load_data_sources(path: Path) -> DataSourcesConfig:
    source = _load_toml(path)
    raw = _merge_defaults(_DATA_SOURCES_DEFAULTS, source)
    raw = normalize_data_sources_config(raw)
    required = ["market_core", "market_indicator", "macro", "options", "web", "alpha_lab"]
    missing = [name for name in required if name not in raw]
    if missing:
        raise RuntimeError(f"data source config missing sections: {', '.join(missing)}")
    issues = validate_data_sources_config(raw)
    if issues:
        raise RuntimeError(f"data source config invalid: {'; '.join(issues)}")
    return DataSourcesConfig(root=_config_root(path), raw=raw)
