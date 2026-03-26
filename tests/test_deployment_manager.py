import unittest

from confinia.deployment_manager import build_live_deployment_preview


class DeploymentManagerTests(unittest.TestCase):
    def test_preview_does_not_promote_non_deployable_attention_rows_into_active_sleeves(self) -> None:
        deployment_policy = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "approval_required_for_active": False,
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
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
        }
        packet = {
            "deployment_policy_pack": deployment_policy,
            "alpha_lab_pack": {
                "status": "ok",
                "lab_run_key": "lab-1",
                "validation_state": "calibrating",
                "attention": [
                    {
                        "attention_key": "att-1",
                        "candidate_id": "cand-1",
                        "sleeve_id": "sleeve-1",
                        "promotion_state": "research",
                        "recommended_side": "long",
                        "trigger_state": "setup",
                        "significance_band": "high",
                        "significance_score": 0.9,
                        "proximity_bps": 12.0,
                        "rationale": ["watch this level"],
                    }
                ],
                "sleeves": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "promotion_state": "research",
                    }
                ],
            },
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "directional_routing_allowed": True,
                    "fresh_directional_sponsorship_allowed": True,
                    "inventory_management_allowed": True,
                    "blocking_reasons": [],
                }
            },
            "position_awareness_pack": {"aggregate": {"decision_safe": True}},
            "macro_pack": {"macro_db": {"regime_status": "neutral"}},
            "options_surface_pack": {"expiries": []},
        }

        preview = build_live_deployment_preview(packet)

        self.assertEqual(preview["deployment_mode"], "monitor_only")
        self.assertEqual(preview["active_sleeves"], [])
        self.assertEqual(len(preview["monitoring_watchlist"]), 1)
        self.assertEqual(preview["monitoring_watchlist"][0]["attention_key"], "att-1")
        self.assertEqual(preview["inventory_targets"]["directional_bias_score"], 0.0)

    def test_preview_uses_only_promoted_and_challenger_rows_for_active_deployment(self) -> None:
        deployment_policy = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "approval_required_for_active": False,
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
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
        }
        packet = {
            "deployment_policy_pack": deployment_policy,
            "alpha_lab_pack": {
                "status": "ok",
                "lab_run_key": "lab-2",
                "validation_state": "deployment_ready",
                "attention": [
                    {
                        "attention_key": "att-1",
                        "candidate_id": "cand-1",
                        "sleeve_id": "sleeve-1",
                        "promotion_state": "promoted",
                        "recommended_side": "long",
                        "trigger_state": "trigger",
                        "significance_band": "high",
                        "significance_score": 0.8,
                        "proximity_bps": 3.0,
                        "rationale": ["promoted long sleeve"],
                    },
                    {
                        "attention_key": "att-2",
                        "candidate_id": "cand-2",
                        "sleeve_id": "sleeve-2",
                        "promotion_state": "shadow",
                        "recommended_side": "short",
                        "trigger_state": "trigger",
                        "significance_band": "high",
                        "significance_score": 0.95,
                        "proximity_bps": 2.0,
                        "rationale": ["shadow short sleeve"],
                    },
                ],
                "sleeves": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "promotion_state": "promoted",
                        "instrument_expression": {
                            "primary_instrument": "primary_perp",
                            "hedge_overlay": "protective_put_or_put_spread",
                            "delta_mode": "reduced_delta",
                        },
                        "risk_envelope": {"base_weight": 1.0, "max_weight": 1.0, "drift_status": "stable"},
                        "monitoring_contract": {"drift_status": "stable"},
                    },
                    {"sleeve_id": "sleeve-2", "candidate_id": "cand-2", "promotion_state": "shadow"},
                ],
                "current_context": {
                    "flow_context_score": 0.7,
                    "vol_stress_score": 0.6,
                    "options_context_score": 0.5,
                    "macro_context_score": -0.2,
                },
            },
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "directional_routing_allowed": True,
                    "fresh_directional_sponsorship_allowed": True,
                    "inventory_management_allowed": True,
                    "blocking_reasons": [],
                }
            },
            "position_awareness_pack": {"aggregate": {"decision_safe": True}},
            "macro_pack": {"macro_db": {"regime_status": "neutral"}},
            "options_surface_pack": {"expiries": []},
        }

        preview = build_live_deployment_preview(packet)

        self.assertEqual(preview["deployment_mode"], "validated_sleeve_deployment")
        self.assertEqual(len(preview["active_sleeves"]), 1)
        self.assertEqual(preview["active_sleeves"][0]["sleeve_id"], "sleeve-1")
        self.assertEqual((preview["active_sleeves"][0]["supervisory_program"] or {}).get("program_type"), "desk_supervisory_program.v1")
        self.assertIn("overlay_hedge", (preview["active_sleeves"][0]["supervisory_program"] or {}).get("allowed_actions") or [])
        self.assertGreater(preview["inventory_targets"]["directional_bias_score"], 0.0)
        self.assertEqual(preview["regime"]["name"], "stressed")
        self.assertEqual(preview["portfolio_blueprint"]["hedge_directive"], "prefer_optional_overlay")
        self.assertEqual((preview["portfolio_program"] or {}).get("program_type"), "portfolio_supervision_program.v1")
        self.assertEqual(len(preview["monitoring_watchlist"]), 2)

    def test_preview_blends_sequence_state_into_regime_when_confident(self) -> None:
        deployment_policy = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "approval_required_for_active": False,
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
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
                "flow_weight": 0.40,
                "vol_weight": 0.20,
                "options_weight": 0.20,
                "macro_weight": 0.20,
                "range_stress_weight": 0.0,
            },
        }
        packet = {
            "deployment_policy_pack": deployment_policy,
            "alpha_lab_pack": {
                "status": "ok",
                "lab_run_key": "lab-3",
                "validation_state": "deployment_ready",
                "attention": [],
                "sleeves": [],
                "current_context": {
                    "flow_context_score": 0.10,
                    "vol_stress_score": 0.20,
                    "options_context_score": 0.10,
                    "macro_context_score": 0.10,
                    "seq_future_flow_context_score": 0.95,
                    "seq_future_vol_stress_score": 0.05,
                    "seq_future_options_context_score": 0.05,
                    "seq_future_macro_context_score": 0.40,
                    "seq_future_range_context_score": 0.05,
                    "seq_model_confidence_score": 0.80,
                },
            },
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "directional_routing_allowed": False,
                    "fresh_directional_sponsorship_allowed": False,
                    "inventory_management_allowed": True,
                    "blocking_reasons": [],
                }
            },
            "position_awareness_pack": {"aggregate": {"decision_safe": True}},
            "macro_pack": {"macro_db": {"regime_status": "neutral"}},
            "options_surface_pack": {"expiries": []},
        }
        preview = build_live_deployment_preview(packet)
        self.assertEqual(preview["regime"]["name"], "supportive")
        self.assertTrue(preview["regime"]["sequence_state_blended"])
        self.assertAlmostEqual(preview["regime"]["base_context"]["flow"], 0.10)
        self.assertGreater(preview["regime"]["flow_context_score"], 0.30)

    def test_preview_requires_operator_approval_before_active_selection(self) -> None:
        deployment_policy = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "approval_required_for_active": True,
            "book_watch_statuses": ["approved", "shadow_active", "paper_risk", "active"],
            "book_active_statuses": ["shadow_active", "paper_risk", "active"],
            "book_blocked_statuses": ["retired"],
            "book_status_factors": {"approved": 0.0, "shadow_active": 1.0, "paper_risk": 1.05, "active": 1.10, "retired": 0.0},
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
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
        }
        packet = {
            "deployment_policy_pack": deployment_policy,
            "deployment_book_pack": {
                "entries": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "status": "approved",
                        "approval_class": "watch_only",
                    }
                ]
            },
            "alpha_lab_pack": {
                "status": "ok",
                "lab_run_key": "lab-4",
                "validation_state": "deployment_ready",
                "attention": [
                    {
                        "attention_key": "att-1",
                        "candidate_id": "cand-1",
                        "sleeve_id": "sleeve-1",
                        "promotion_state": "promoted",
                        "recommended_side": "long",
                        "trigger_state": "trigger",
                        "significance_band": "high",
                        "significance_score": 0.8,
                        "proximity_bps": 3.0,
                        "rationale": ["approved but not shadow-active yet"],
                    }
                ],
                "sleeves": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "promotion_state": "promoted",
                        "risk_envelope": {"base_weight": 1.0, "max_weight": 1.0},
                        "monitoring_contract": {"drift_status": "stable"},
                    }
                ],
                "current_context": {
                    "flow_context_score": 0.7,
                    "vol_stress_score": 0.2,
                    "options_context_score": 0.1,
                    "macro_context_score": 0.2,
                },
            },
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "directional_routing_allowed": True,
                    "fresh_directional_sponsorship_allowed": True,
                    "inventory_management_allowed": True,
                    "blocking_reasons": [],
                }
            },
            "position_awareness_pack": {"aggregate": {"decision_safe": True}},
            "macro_pack": {"macro_db": {"regime_status": "neutral"}},
            "options_surface_pack": {"expiries": []},
        }
        preview = build_live_deployment_preview(packet)
        self.assertEqual(preview["deployment_mode"], "approved_watchlist_only")
        self.assertEqual(preview["active_sleeves"], [])
        self.assertEqual(preview["deployment_ladder"]["book_entry_count"], 1)
        self.assertEqual(preview["deployment_ladder"]["next_operator_action"], "advance_approved_sleeves_to_shadow")
        self.assertEqual(preview["monitoring_watchlist"][0]["deployment_status"], "approved")

    def test_preview_activates_shadow_approved_sleeve_when_book_allows_it(self) -> None:
        deployment_policy = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "approval_required_for_active": True,
            "book_watch_statuses": ["approved", "shadow_active", "paper_risk", "active"],
            "book_active_statuses": ["shadow_active", "paper_risk", "active"],
            "book_blocked_statuses": ["retired"],
            "book_status_factors": {"approved": 0.0, "shadow_active": 1.0, "paper_risk": 1.05, "active": 1.10, "retired": 0.0},
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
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
        }
        packet = {
            "deployment_policy_pack": deployment_policy,
            "deployment_book_pack": {
                "entries": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "status": "shadow_active",
                        "approval_class": "shadow_supervision",
                        "approved_by": "operator",
                        "weight_envelope": {"max_weight": 0.5},
                        "activation_policy": {"require_hedge": False},
                    }
                ]
            },
            "alpha_lab_pack": {
                "status": "ok",
                "lab_run_key": "lab-5",
                "validation_state": "deployment_ready",
                "attention": [
                    {
                        "attention_key": "att-1",
                        "candidate_id": "cand-1",
                        "sleeve_id": "sleeve-1",
                        "promotion_state": "promoted",
                        "recommended_side": "long",
                        "trigger_state": "trigger",
                        "significance_band": "high",
                        "significance_score": 0.8,
                        "proximity_bps": 3.0,
                        "rationale": ["shadow-active sleeve"],
                    }
                ],
                "sleeves": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "promotion_state": "promoted",
                        "risk_envelope": {"base_weight": 1.0, "max_weight": 1.0},
                        "monitoring_contract": {"drift_status": "stable"},
                    }
                ],
                "current_context": {
                    "flow_context_score": 0.7,
                    "vol_stress_score": 0.2,
                    "options_context_score": 0.1,
                    "macro_context_score": 0.2,
                },
            },
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "directional_routing_allowed": True,
                    "fresh_directional_sponsorship_allowed": True,
                    "inventory_management_allowed": True,
                    "blocking_reasons": [],
                }
            },
            "position_awareness_pack": {"aggregate": {"decision_safe": True}},
            "macro_pack": {"macro_db": {"regime_status": "neutral"}},
            "options_surface_pack": {"expiries": []},
        }
        preview = build_live_deployment_preview(packet)
        self.assertEqual(preview["deployment_mode"], "validated_sleeve_deployment")
        self.assertEqual(preview["deployment_ladder"]["active_stage"], "shadow_active")
        self.assertEqual(len(preview["active_sleeves"]), 1)
        self.assertEqual(preview["active_sleeves"][0]["deployment_status"], "shadow_active")


if __name__ == "__main__":
    unittest.main()
