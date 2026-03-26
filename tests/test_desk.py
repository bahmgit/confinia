from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from confinia.cycle import CycleInvalidated
from confinia.desk import (
    _build_mandate_evaluation,
    _case_chief_briefing,
    _case_roles,
    _derive_case_seeds,
    _live_role_timeout_sec,
    _rate_limit_backoff_seconds,
    _research_job_status_counts,
    _revalidate_position_awareness,
    _select_cases,
    _selected_follow_up_roles,
    _should_run_skeptic,
)
from confinia.storage import Storage


class _ProgramStub:
    def __init__(self, cases):
        self.cases = {
            "max_cases_per_run": 3,
            "max_case_budget": 6,
            "max_cross_context_cases_per_run": 1,
            "max_hypothesis_cases_per_run": 1,
            "max_event_cases_per_run": 1,
            "max_domain_cases_per_run": 1,
            "max_review_queue_cases_per_run": 1,
            "max_review_cases_per_run": 3,
            "max_case_events": 16,
            "max_case_posts": 24,
            "max_case_hypotheses": 8,
            "max_case_context_nodes": 24,
            "default_sleep_seconds": 1800,
            "route_active_hypotheses": True,
            "route_non_due_active_hypotheses": False,
            "route_domain_cases": True,
            **cases,
        }
        self.deployment = {
            "regime_thresholds": {
                "stressed_macro": -0.45,
                "supportive_macro": 0.15,
            }
        }
        self.runtime = {}


class DeskTests(unittest.TestCase):
    def test_case_chief_briefing_builds_compact_decision_ready_summary(self) -> None:
        brief = _case_chief_briefing(
            case_payload={
                "case_key": "domain::packet_freshness",
                "case_kind": "packet_freshness",
                "title": "Packet freshness check",
                "status": "open",
                "priority": 5,
                "summary": "Freshness gate needs confirmation before the desk can act.",
                "case_thesis": "Stay monitor-only until two consecutive admissible packets land.",
                "source_event_types": ["price_move", "macro_update"],
                "scope": {"management_routing_allowed": False, "primary_inventory_proven": False},
                "linked_hypotheses": [
                    {
                        "hypothesis_key": "hypo-1",
                        "title": "Wait for confirmation",
                        "status": "watch",
                        "thesis": "The next admissible packet should unlock review.",
                        "confidence": 0.7,
                        "novelty": 0.3,
                        "urgency": 0.8,
                    }
                ],
                "recent_case_events": [
                    {
                        "created_at_utc": "2026-03-24T12:00:00Z",
                        "event_type": "price_move",
                        "severity": "normal",
                        "title": "PRIMARY moved toward the level",
                        "body_markdown": "The desk saw a local move but freshness stayed gated.",
                    }
                ],
                "research_jobs": [{"job_key": "job-1", "job_kind": "analysis", "status": "completed", "title": "Quick check", "summary": "No action yet."}],
                "context_summary": {"node_count": 4},
                "context_views": {"patterns": [{"title": "wait", "summary": "Wait for confirmation.", "status": "active"}]},
            },
            packet={"freshness_and_lineage": {"primary_decision_gate": {"status": "monitor_only"}}},
            analysis_reports=[
                {
                    "request_key": "analysis-1",
                    "request_title": "Packet audit",
                    "status": "completed",
                    "summary": "Packet audit agreed with monitor-only.",
                    "key_findings": ["No second admissible packet yet."],
                    "follow_up_questions": [],
                    "created_artifacts": [],
                    "cited_sources": [],
                }
            ],
            case_jobs=[{"job_key": "job-1", "job_kind": "analysis", "status": "completed", "priority": 3, "title": "Quick check", "summary": "No action yet."}],
            skeptic_output={"summary": "Do not escalate until freshness is proven.", "key_challenges": ["Packet lineage is incomplete."]},
            editor_output={"summary": "Keep the case open and wait.", "continue_dialogue": False},
            expert_rounds=[
                {
                    "round_name": "case_round1",
                    "roles": ["flow_scout"],
                    "failures": [],
                    "reports": {
                        "flow_scout": {
                            "summary": "Flow supports waiting.",
                            "observations": [{"title": "Flow is not decisive", "confidence": 0.6, "urgency": 0.4}],
                            "candidate_hypotheses": [{"title": "Wait for a second packet", "should_escalate_now": False, "confidence": 0.7, "novelty": 0.2, "urgency": 0.8, "why_now": "Freshness blocks action."}],
                            "replies": [],
                            "votes": [{"hypothesis_key": "hypo-1", "vote": "monitor", "confidence": 0.7, "rationale": "Stay patient."}],
                            "indicator_requests": [],
                            "analysis_requests": [],
                        }
                    },
                }
            ],
            editor_rounds=[{"round_name": "case_editor_1", "output": {"summary": "Monitor-only remains best.", "continue_dialogue": False}}],
            trigger_report={"event_types": ["price_move"], "recommended_sleep_seconds": 300},
        )

        self.assertEqual(brief["briefing_contract"]["version"], "case_chief_briefing_v1")
        self.assertEqual(brief["case_snapshot"]["case_key"], "domain::packet_freshness")
        self.assertEqual(len(brief["case_snapshot"]["linked_hypotheses"]), 1)
        self.assertEqual(brief["debate_summary"]["expert_round_count"], 1)
        self.assertEqual(brief["debate_summary"]["key_observations"][0]["title"], "Flow is not decisive")
        self.assertEqual(brief["debate_summary"]["escalated_hypotheses"][0]["title"], "Wait for a second packet")

    def test_research_job_status_counts_counts_known_statuses(self) -> None:
        counts = _research_job_status_counts(
            [
                {"status": "queued"},
                {"status": "running"},
                {"status": "completed"},
                {"status": "completed"},
                {"status": "failed"},
                {"status": "cancelled"},
                {"status": "unknown"},
            ]
        )
        self.assertEqual(
            counts,
            {
                "queued": 1,
                "running": 1,
                "completed": 2,
                "failed": 1,
                "cancelled": 1,
            },
        )

    def test_build_mandate_evaluation_prefers_live_research_job_state(self) -> None:
        mandate_program = SimpleNamespace(title="PRIMARY Decision Review")
        final_chief_output = {
            "executive_summary": "Stay disciplined.",
            "cycle_decision": "monitor",
            "objective_answered": True,
            "completion_state": "completed",
            "recommended_sleep_seconds": 1800,
            "monitoring_board": ["wait for repair"],
            "ranked_proposals": [],
            "adjudications": [],
        }
        case_manifests = [
            {
                "expert_rounds": [{"roles": ["flow_scout", "macro_scout"]}],
                "research_jobs": [{"status": "queued"}],
                "analysis_reports": [],
                "expert_round1": {},
            }
        ]
        process_report = {"metrics": {"publication_candidate_count": 0}}
        evaluation = _build_mandate_evaluation(
            mandate_program=mandate_program,
            final_chief_output=final_chief_output,
            case_manifests=case_manifests,
            all_analysis_reports=[],
            process_report=process_report,
            run_research_jobs=[{"status": "completed"}, {"status": "completed"}],
        )
        self.assertEqual(evaluation["completion_state"], "completed")
        self.assertEqual(evaluation["queued_research_job_count"], 0)
        self.assertEqual(evaluation["running_research_job_count"], 0)
        self.assertEqual(evaluation["completed_research_job_count"], 2)

    def test_rate_limit_backoff_seconds_uses_reset_time(self) -> None:
        now = datetime.fromisoformat("2026-03-12T18:00:00+01:00")
        backoff = _rate_limit_backoff_seconds(
            "RuntimeError: You've hit your usage limit for GPT-5.3-Codex-Spark. Switch to another model now, or try again at 11:27 PM.",
            now=now,
        )
        self.assertEqual(backoff, (5 * 3600) + (27 * 60) + 60)

    def test_rate_limit_backoff_seconds_ignores_non_limit_errors(self) -> None:
        self.assertIsNone(_rate_limit_backoff_seconds("RuntimeError: something else broke"))

    def test_live_role_timeout_sec_allows_configured_unbounded_roles(self) -> None:
        program = _ProgramStub({})
        program.runtime = {"unbounded_live_roles": ["research_skeptic", "chief_strategist"]}
        policy = {
            "role_timeout_sec": 900,
            "role_overrides": {
                "research_skeptic": {"timeout_sec": 1500},
                "chief_strategist": {"timeout_sec": 1800},
                "memory_curator": {"timeout_sec": 600},
            },
        }
        self.assertEqual(_live_role_timeout_sec(program, policy, "research_skeptic"), 0)
        self.assertEqual(_live_role_timeout_sec(program, policy, "chief_strategist"), 0)
        self.assertEqual(_live_role_timeout_sec(program, policy, "memory_curator"), 600)

    def test_live_role_timeout_sec_respects_mandate_disable_timeouts(self) -> None:
        program = _ProgramStub({})
        policy = {
            "role_timeout_sec": 900,
            "role_overrides": {
                "chief_strategist": {"timeout_sec": 1800},
            },
        }
        mandate_program = SimpleNamespace(execution_bool=lambda key, default=False: True if key == "disable_timeouts" else default)
        self.assertEqual(_live_role_timeout_sec(program, policy, "chief_strategist", mandate_program), 0)

    def test_should_run_skeptic_conditional_skips_simple_case(self) -> None:
        mandate_program = SimpleNamespace(
            execution_str=lambda key, default="": "conditional" if key == "skeptic_mode" else default
        )
        round_reports = {
            "flow_scout": {
                "candidate_hypotheses": [
                    {
                        "title": "Maintain packet-freshness gate",
                        "should_escalate_now": False,
                    }
                ],
                "analysis_requests": [],
                "watch_items": ["wait for second admissible packet"],
                "votes": [
                    {
                        "hypothesis_key": "packet-gate",
                        "vote": "monitor",
                    }
                ],
            }
        }
        self.assertFalse(
            _should_run_skeptic(
                mandate_program,
                round_reports=round_reports,
                analysis_reports=[],
            )
        )

    def test_should_run_skeptic_conditional_runs_on_conflict(self) -> None:
        mandate_program = SimpleNamespace(
            execution_str=lambda key, default="": "conditional" if key == "skeptic_mode" else default
        )
        round_reports = {
            "flow_scout": {
                "candidate_hypotheses": [
                    {
                        "title": "Fade NY POC from below",
                        "should_escalate_now": False,
                    }
                ],
                "analysis_requests": [],
                "watch_items": [],
                "votes": [
                    {
                        "hypothesis_key": "event-short",
                        "vote": "promote",
                    }
                ],
            },
            "macro_scout": {
                "candidate_hypotheses": [
                    {
                        "title": "Fade NY POC from below",
                        "should_escalate_now": False,
                    }
                ],
                "analysis_requests": [],
                "watch_items": [],
                "votes": [
                    {
                        "hypothesis_key": "event-short",
                        "vote": "monitor",
                    }
                ],
            },
        }
        self.assertTrue(
            _should_run_skeptic(
                mandate_program,
                round_reports=round_reports,
                analysis_reports=[],
            )
        )

    def test_case_roles_use_review_routes_for_non_material_review_work(self) -> None:
        program = _ProgramStub({
            "role_routes": {
                "hypothesis_followup": ["regime_scout", "options_scout", "portfolio_scout"],
            },
            "review_role_routes": {
                "hypothesis_followup": ["regime_scout", "options_scout"],
            },
        })
        role_prompt_paths = {
            "regime_scout": Path("regime.md"),
            "options_scout": Path("options.md"),
            "portfolio_scout": Path("portfolio.md"),
        }
        roles = _case_roles(
            program,
            {"case_kind": "hypothesis_followup"},
            role_prompt_paths,
            {"classification": "review", "material_wake": False},
        )
        self.assertEqual([role for role, _ in roles], ["regime_scout", "options_scout"])

    def test_case_roles_keep_core_routes_and_add_only_needed_specialists(self) -> None:
        program = _ProgramStub({
            "role_routes": {
                "market_regime": ["regime_scout", "portfolio_scout"],
            },
            "specialist_activation": {
                "flow_source_events": ["price_move", "flow_regime_change"],
                "flow_trigger_states": ["setup", "trigger"],
                "options_source_events": ["options_iv_move", "options_surface_change"],
                "macro_source_events": ["macro_update"],
                "macro_regime_statuses": ["stressed", "risk_off", "fragile"],
                "external_case_kinds": ["cross_context_research", "macro_regime", "options_surface"],
                "external_source_events": ["macro_update", "options_surface_change", "options_iv_move"],
                "external_min_priority": 4,
                "review_disable_external": True,
            },
        })
        role_prompt_paths = {
            "regime_scout": Path("regime.md"),
            "flow_scout": Path("flow.md"),
            "options_scout": Path("options.md"),
            "macro_scout": Path("macro.md"),
            "portfolio_scout": Path("portfolio.md"),
            "external_research_desk": Path("external.md"),
        }
        roles = _case_roles(
            program,
            {
                "case_kind": "market_regime",
                "source_event_types": ["price_move"],
                "scope": {"latest_orderbook": {"spread_bps": 1.0}},
                "priority": 5,
            },
            role_prompt_paths,
            {"classification": "wake", "material_wake": True},
        )
        self.assertEqual([role for role, _ in roles], ["regime_scout", "portfolio_scout", "flow_scout"])

    def test_case_roles_add_macro_options_and_external_only_when_case_demands_it(self) -> None:
        program = _ProgramStub({
            "role_routes": {
                "cross_context_research": ["regime_scout", "portfolio_scout"],
            },
            "specialist_activation": {
                "flow_source_events": ["price_move", "flow_regime_change"],
                "flow_trigger_states": ["setup", "trigger"],
                "options_source_events": ["options_iv_move", "options_surface_change"],
                "macro_source_events": ["macro_update"],
                "macro_regime_statuses": ["stressed", "risk_off", "fragile"],
                "external_case_kinds": ["cross_context_research", "macro_regime", "options_surface"],
                "external_source_events": ["macro_update", "options_surface_change", "options_iv_move"],
                "external_min_priority": 4,
                "review_disable_external": True,
            },
        })
        role_prompt_paths = {
            "regime_scout": Path("regime.md"),
            "flow_scout": Path("flow.md"),
            "options_scout": Path("options.md"),
            "macro_scout": Path("macro.md"),
            "portfolio_scout": Path("portfolio.md"),
            "external_research_desk": Path("external.md"),
        }
        roles = _case_roles(
            program,
            {
                "case_kind": "cross_context_research",
                "source_event_types": ["flow_regime_change", "options_surface_change", "macro_update"],
                "scope": {
                    "macro_db": {"regime_status": "stressed", "regime_score": -0.6},
                    "deployment_preview": {"execution_posture": {"hedge_friendly": True}},
                },
                "priority": 5,
            },
            role_prompt_paths,
            {"classification": "wake", "material_wake": True},
        )
        self.assertEqual(
            [role for role, _ in roles],
            ["regime_scout", "portfolio_scout", "flow_scout", "options_scout", "macro_scout", "external_research_desk"],
        )

    def test_case_roles_disable_external_for_review_only_cycles(self) -> None:
        program = _ProgramStub({
            "role_routes": {
                "options_surface": ["portfolio_scout"],
            },
            "review_role_routes": {
                "options_surface": ["portfolio_scout"],
            },
            "specialist_activation": {
                "flow_source_events": ["price_move", "flow_regime_change"],
                "flow_trigger_states": ["setup", "trigger"],
                "options_source_events": ["options_iv_move", "options_surface_change"],
                "macro_source_events": ["macro_update"],
                "macro_regime_statuses": ["stressed", "risk_off", "fragile"],
                "external_case_kinds": ["cross_context_research", "macro_regime", "options_surface"],
                "external_source_events": ["macro_update", "options_surface_change", "options_iv_move"],
                "external_min_priority": 4,
                "review_disable_external": True,
            },
        })
        role_prompt_paths = {
            "options_scout": Path("options.md"),
            "portfolio_scout": Path("portfolio.md"),
            "external_research_desk": Path("external.md"),
        }
        roles = _case_roles(
            program,
            {
                "case_kind": "options_surface",
                "source_event_types": ["options_surface_change"],
                "scope": {},
                "priority": 5,
            },
            role_prompt_paths,
            {"classification": "review", "material_wake": False},
        )
        self.assertEqual([role for role, _ in roles], ["portfolio_scout", "options_scout"])

    def test_derive_case_seeds_routes_domain_and_hypothesis_cases(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": True,
            "route_active_hypotheses": True,
            "route_non_due_active_hypotheses": False,
            "max_case_hypotheses": 8,
            "default_sleep_seconds": 1800,
        })
        packet = {
            "market_regime_pack": {"latest_trade": {"price": 70000.0}},
            "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.2}},
            "indicator_pack": {"levels": [{"level_id": "lvl-1"}]},
            "options_surface_pack": {"underlying_price": 70000.0, "expiries": [{"expiry": "2026-03-27"}]},
            "macro_pack": {"macro_db": {"status": "ok"}, "macro_overlay": {"score": 0.1}},
            "position_awareness_pack": {"aggregate": {"observation_ready": True}},
        }
        trigger_report = {"event_types": ["price_move", "macro_update", "position_update", "options_surface_change"]}
        snapshot = SimpleNamespace(active_hypotheses=[{
            "hypothesis_key": "hypo-1",
            "title": "Follow up thesis",
            "thesis": "Watch PRIMARY acceptance above value.",
            "status": "watch",
            "venue_scope_json": ["primary_perp"],
            "expression_preferences_json": ["perp continuation"],
            "last_confidence": 0.62,
            "last_novelty": 0.51,
            "last_urgency": 0.64,
            "last_summary": "Track acceptance above the weekly anchor.",
            "next_review_at_utc": "2000-01-01T00:00:00Z",
        }])

        seeds = _derive_case_seeds(packet=packet, trigger_report=trigger_report, snapshot=snapshot, program=program)
        case_keys = {item["case_key"] for item in seeds}
        self.assertIn("domain::market_regime", case_keys)
        self.assertIn("domain::options_surface", case_keys)
        self.assertIn("domain::macro_regime", case_keys)
        self.assertIn("domain::portfolio_interaction", case_keys)
        self.assertIn("domain::cross_context_research", case_keys)
        self.assertIn("hypothesis::hypo-1", case_keys)

    def test_derive_case_seeds_routes_packet_freshness_when_directional_gate_is_blocked(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": True,
            "route_active_hypotheses": False,
            "default_sleep_seconds": 1800,
        })
        packet = {
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "status": "blocked",
                    "directional_routing_allowed": False,
                    "blocking_reasons": ["trade_windows:trade_window_end_incomplete:5m"],
                }
            },
            "market_regime_pack": {"latest_trade": {"price": 70000.0}},
            "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.2}},
            "indicator_pack": {"levels": [{"level_id": "lvl-1"}]},
            "options_surface_pack": {"underlying_price": 70000.0, "expiries": [{"expiry": "2026-03-27"}]},
            "macro_pack": {"macro_db": {"status": "ok"}, "macro_overlay": {"score": 0.1}},
            "position_awareness_pack": {"aggregate": {"observation_ready": True}},
        }
        trigger_report = {"event_types": ["price_move", "macro_update", "options_surface_change"]}
        snapshot = SimpleNamespace(active_hypotheses=[])

        seeds = _derive_case_seeds(packet=packet, trigger_report=trigger_report, snapshot=snapshot, program=program)
        case_keys = {item["case_key"] for item in seeds}
        self.assertIn("domain::packet_freshness", case_keys)
        self.assertNotIn("domain::market_regime", case_keys)
        self.assertNotIn("domain::options_surface", case_keys)
        self.assertNotIn("domain::macro_regime", case_keys)
        self.assertNotIn("domain::cross_context_research", case_keys)

    def test_derive_case_seeds_allows_management_cases_for_live_inventory_under_single_admissible_packet(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": True,
            "route_active_hypotheses": False,
            "default_sleep_seconds": 1800,
        })
        packet = {
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "status": "admissible",
                    "current_packet_admissible": True,
                    "inventory_management_allowed": True,
                    "directional_routing_allowed": False,
                    "blocking_reasons": ["lineage_confirmation:need_2_consecutive_packets_have_1"],
                }
            },
            "market_regime_pack": {"latest_trade": {"price": 70000.0}},
            "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.2}},
            "indicator_pack": {"levels": [{"level_id": "lvl-1"}]},
            "options_surface_pack": {"underlying_price": 70000.0, "expiries": [{"expiry": "2026-03-27"}]},
            "macro_pack": {"macro_db": {"status": "ok"}, "macro_overlay": {"score": 0.1}},
            "position_awareness_pack": {
                "aggregate": {"observation_ready": True, "decision_safe": True},
                "position_backend": {
                    "exposure": {"netDelta": 2.0},
                    "summary": {"positions_count": 1, "primary_position": {"coin": "PRIMARY", "size": 0.25}},
                    "position": {"coin": "PRIMARY", "size": 0.25},
                },
            },
        }
        trigger_report = {"event_types": ["price_move", "macro_update", "options_surface_change"]}
        snapshot = SimpleNamespace(active_hypotheses=[])

        seeds = _derive_case_seeds(packet=packet, trigger_report=trigger_report, snapshot=snapshot, program=program)
        case_keys = {item["case_key"] for item in seeds}
        self.assertIn("domain::packet_freshness", case_keys)
        self.assertIn("domain::market_regime", case_keys)
        self.assertIn("domain::options_surface", case_keys)
        self.assertIn("domain::macro_regime", case_keys)
        self.assertIn("domain::cross_context_research", case_keys)

    def test_derive_case_seeds_avoids_primary_inventory_language_without_primary_position_proof(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": True,
            "route_active_hypotheses": False,
            "default_sleep_seconds": 1800,
        })
        packet = {
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "status": "admissible",
                    "current_packet_admissible": True,
                    "inventory_management_allowed": True,
                    "directional_routing_allowed": False,
                    "blocking_reasons": ["lineage_confirmation:need_2_consecutive_packets_have_1"],
                }
            },
            "market_regime_pack": {"latest_trade": {"price": 70000.0}},
            "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.2}},
            "indicator_pack": {"levels": [{"level_id": "lvl-1"}]},
            "options_surface_pack": {"underlying_price": 70000.0, "expiries": [{"expiry": "2026-03-27"}]},
            "macro_pack": {"macro_db": {"status": "ok"}, "macro_overlay": {"score": 0.1}},
            "position_awareness_pack": {
                "aggregate": {"observation_ready": True, "decision_safe": True},
                "position_backend": {
                    "exposure": {"netDelta": 2.0},
                    "summary": {"positions_count": 1, "primary_position": None},
                    "position": {"coin": "PRIMARY", "size": 0.0},
                    "orders": {"orders": []},
                },
            },
        }
        trigger_report = {"event_types": ["price_move", "macro_update", "options_surface_change"]}
        snapshot = SimpleNamespace(active_hypotheses=[])

        seeds = _derive_case_seeds(packet=packet, trigger_report=trigger_report, snapshot=snapshot, program=program)
        packet_case = next(item for item in seeds if item["case_key"] == "domain::packet_freshness")
        self.assertFalse(packet_case["scope"]["management_routing_allowed"])
        self.assertFalse(packet_case["scope"]["primary_inventory_proven"])
        self.assertIn("stay monitor-only", packet_case["summary"])

    def test_derive_case_seeds_skips_low_authority_event_reviews(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": True,
            "route_active_hypotheses": False,
            "default_sleep_seconds": 1800,
        })
        packet = {
            "freshness_and_lineage": {"primary_decision_gate": {"directional_routing_allowed": True}},
            "market_regime_pack": {"latest_trade": {"price": 70000.0}},
            "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.2}},
            "indicator_pack": {"levels": [{"level_id": "lvl-1"}]},
            "options_surface_pack": {"underlying_price": 70000.0},
            "macro_pack": {"macro_db": {"status": "ok"}},
            "position_awareness_pack": {"aggregate": {"observation_ready": True}},
            "alpha_lab_pack": {
                "focus": [
                    {
                        "level_id": "lvl-low",
                        "attention_key": "focus-low",
                        "candidate_id": "cand-low",
                        "indicator_type": "window_context_anchor",
                        "timeframe": "1h",
                        "trigger_state": "setup",
                        "significance_band": "monitor",
                        "significance_score": 0.22,
                        "promotion_state": "candidate",
                        "proximity_bps": 12.0,
                    }
                ],
                "attention": [],
                "sleeves": [],
            },
        }
        trigger_report = {"event_types": ["event_setup"]}
        snapshot = SimpleNamespace(active_hypotheses=[])

        seeds = _derive_case_seeds(packet=packet, trigger_report=trigger_report, snapshot=snapshot, program=program)
        case_keys = {item["case_key"] for item in seeds}
        self.assertNotIn("domain::event::lvl-low", case_keys)

    def test_select_cases_prioritizes_high_priority_and_persists_cases(self) -> None:
        program = _ProgramStub({"max_open_cases": 24, "max_cases_per_run": 2})
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            seeds = [
                {
                    "case_key": "domain::market_regime",
                    "case_kind": "market_regime",
                    "title": "Market regime",
                    "summary": "High priority",
                    "priority": 5,
                    "status": "open",
                    "source_event_types": ["price_move"],
                    "case_thesis": "Recheck regime",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.4,
                    "novelty": 0.3,
                    "urgency": 0.7,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
                {
                    "case_key": "domain::review_queue",
                    "case_kind": "review_queue",
                    "title": "Review queue",
                    "summary": "Lower priority",
                    "priority": 2,
                    "status": "watch",
                    "source_event_types": ["docket_due"],
                    "case_thesis": "Review open work",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.2,
                    "novelty": 0.2,
                    "urgency": 0.2,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
                {
                    "case_key": "domain::portfolio_interaction",
                    "case_kind": "portfolio_interaction",
                    "title": "Portfolio interaction",
                    "summary": "Medium priority",
                    "priority": 4,
                    "status": "watch",
                    "source_event_types": ["position_update"],
                    "case_thesis": "Check exposure",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.5,
                    "novelty": 0.4,
                    "urgency": 0.6,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
            ]
            selected = _select_cases(storage, seeds, "2026-03-10T01:00:00Z", program, {"classification": "wake", "material_wake": True})
            self.assertEqual([item["case_key"] for item in selected], ["domain::market_regime", "domain::review_queue"])
            self.assertIsNotNone(storage.load_case("domain::market_regime"))
            self.assertIsNotNone(storage.load_case("domain::review_queue"))
            storage.close()

    def test_select_cases_applies_runtime_budget_and_category_caps(self) -> None:
        program = _ProgramStub(
            {
                "max_open_cases": 24,
                "max_cases_per_run": 3,
                "max_case_budget": 6,
                "max_cross_context_cases_per_run": 1,
                "max_hypothesis_cases_per_run": 1,
                "max_domain_cases_per_run": 1,
                "max_review_queue_cases_per_run": 1,
                "case_costs": {
                    "cross_context_research": 3,
                    "hypothesis_followup": 2,
                    "review_queue": 1,
                },
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            seeds = [
                {
                    "case_key": "domain::cross_context_research",
                    "case_kind": "cross_context_research",
                    "title": "Cross context",
                    "summary": "Broad synthesis",
                    "priority": 6,
                    "status": "open",
                    "source_event_types": ["price_move", "macro_update"],
                    "case_thesis": "Synthesize the full state.",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.7,
                    "novelty": 0.7,
                    "urgency": 0.8,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
                {
                    "case_key": "hypothesis::h1",
                    "case_kind": "hypothesis_followup",
                    "title": "Hypothesis",
                    "summary": "Highest-priority follow-up",
                    "priority": 5,
                    "status": "watch",
                    "source_event_types": ["indicator_update"],
                    "case_thesis": "Follow up one thesis.",
                    "scope": {},
                    "linked_hypotheses": ["h1"],
                    "confidence": 0.8,
                    "novelty": 0.5,
                    "urgency": 0.7,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
                {
                    "case_key": "domain::market_regime",
                    "case_kind": "market_regime",
                    "title": "Market regime",
                    "summary": "Domain case",
                    "priority": 4,
                    "status": "watch",
                    "source_event_types": ["price_move"],
                    "case_thesis": "Check regime.",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.5,
                    "novelty": 0.4,
                    "urgency": 0.6,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
            ]
            selected = _select_cases(
                storage,
                seeds,
                "2026-03-10T01:00:00Z",
                program,
                {"classification": "wake", "material_wake": True},
            )
            self.assertEqual(
                [item["case_key"] for item in selected],
                ["domain::cross_context_research", "hypothesis::h1"],
            )
            storage.close()

    def test_select_cases_keeps_event_review_alongside_domain_case(self) -> None:
        program = _ProgramStub(
            {
                "max_open_cases": 24,
                "max_cases_per_run": 3,
                "max_case_budget": 6,
                "max_cross_context_cases_per_run": 1,
                "max_hypothesis_cases_per_run": 1,
                "max_event_cases_per_run": 1,
                "max_domain_cases_per_run": 1,
                "max_review_queue_cases_per_run": 1,
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            seeds = [
                {
                    "case_key": "domain::event::lvl-1",
                    "case_kind": "event_review",
                    "title": "Event review",
                    "summary": "Trigger-range event anchor",
                    "priority": 6,
                    "status": "open",
                    "source_event_types": ["event_trigger"],
                    "case_thesis": "Assess live event significance.",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.6,
                    "novelty": 0.5,
                    "urgency": 0.9,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
                {
                    "case_key": "domain::packet_freshness",
                    "case_kind": "packet_freshness",
                    "title": "Packet freshness",
                    "summary": "Control-plane blocker",
                    "priority": 6,
                    "status": "open",
                    "source_event_types": ["indicator_update"],
                    "case_thesis": "Maintain fail-closed discipline.",
                    "scope": {},
                    "linked_hypotheses": [],
                    "confidence": 0.7,
                    "novelty": 0.4,
                    "urgency": 0.8,
                    "owner_role": None,
                    "next_wake_at_utc": "2026-03-10T00:00:00Z",
                },
            ]
            selected = _select_cases(
                storage,
                seeds,
                "2026-03-10T01:00:00Z",
                program,
                {"classification": "wake", "material_wake": True},
            )
            self.assertEqual(
                [item["case_key"] for item in selected],
                ["domain::event::lvl-1", "domain::packet_freshness"],
            )
            storage.close()

    def test_revalidate_position_awareness_raises_cycle_invalidated_on_change(self) -> None:
        packet = {
            "position_awareness_pack": {
                "aggregate": {
                    "ready": True,
                    "observation_ready": True,
                    "execution_ready": False,
                    "degraded": False,
                    "issues": [],
                    "degraded_sources": [],
                    "known_sources": ["position_backend"],
                    "position_state_hash": "expected",
                },
                "position_backend": {"summary": {"venue": "position_backend", "mode": "read_only"}},
            }
        }
        observed = {
            "aggregate": {
                "ready": False,
                "observation_ready": False,
                "execution_ready": False,
                "degraded": True,
                "issues": ["position_backend observation not ready"],
                "degraded_sources": ["position_backend"],
                "known_sources": [],
                "position_state_hash": "observed",
            },
            "position_backend": {"summary": {"venue": "position_backend", "mode": "read_only"}},
        }

        with patch("confinia.desk.fetch_position_awareness", return_value=observed):
            with self.assertRaises(CycleInvalidated):
                _revalidate_position_awareness(
                    data_sources=SimpleNamespace(),
                    program=SimpleNamespace(),
                    packet=packet,
                    phase="unit_test",
                )

    def test_derive_case_seeds_skips_non_due_active_hypotheses_by_default(self) -> None:
        program = _ProgramStub({
            "route_domain_cases": False,
            "route_active_hypotheses": True,
            "route_non_due_active_hypotheses": False,
            "max_case_hypotheses": 8,
            "default_sleep_seconds": 1800,
        })
        snapshot = SimpleNamespace(active_hypotheses=[{
            "hypothesis_key": "hypo-1",
            "title": "Non-due thesis",
            "thesis": "Wait for new evidence.",
            "status": "watch",
            "venue_scope_json": ["primary_perp"],
            "expression_preferences_json": ["monitor"],
            "last_confidence": 0.4,
            "last_novelty": 0.3,
            "last_urgency": 0.2,
            "last_summary": "Still monitoring.",
            "next_review_at_utc": "2999-01-01T00:00:00Z",
        }])
        seeds = _derive_case_seeds(
            packet={
                "market_regime_pack": {"latest_trade": {}},
                "flow_microstructure_pack": {"latest_orderbook": {}},
                "indicator_pack": {"levels": []},
                "options_surface_pack": {},
                "macro_pack": {},
                "position_awareness_pack": {"aggregate": {}},
            },
            trigger_report={"event_types": []},
            snapshot=snapshot,
            program=program,
        )
        self.assertEqual(seeds, [])

    def test_selected_follow_up_roles_deduplicates_editor_choices(self) -> None:
        roles = [
            ("macro_scout", Path("macro.md")),
            ("options_scout", Path("options.md")),
            ("flow_scout", Path("flow.md")),
        ]
        selected = _selected_follow_up_roles(
            {
                "selected_follow_up_roles": [
                    "macro_scout",
                    "macro_scout",
                    "flow_scout",
                ]
            },
            roles,
            limit=4,
        )
        self.assertEqual([role for role, _ in selected], ["macro_scout", "flow_scout"])


if __name__ == "__main__":
    unittest.main()
