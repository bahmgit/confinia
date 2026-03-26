import unittest
from pathlib import Path

from alpha_lab.candidate_engine import _candidate_key, _predicate_summary, build_live_registry, score_candidate_families
from alpha_lab.config import AlphaLabConfig
from alpha_lab.contracts import EventBar, PolicyEvaluation, PolicyInputSet


def _config() -> AlphaLabConfig:
    return AlphaLabConfig(
        root=Path("/tmp"),
        raw={
            "runtime": {},
            "output": {"max_live_registry_rows": 8},
            "polling": {},
            "data": {"exchange": "position_backend", "symbol": "PRIMARY-USD"},
            "event_bars": {},
            "features": {},
            "policy": {
                "min_events_per_family": 6,
                "min_ready_families": 1,
                "min_ready_events": 6,
                "min_expectancy_bps": 5.0,
                "high_significance_threshold": 0.65,
                "medium_significance_threshold": 0.4,
                "max_registry_distance_bps": 150.0,
                "wake_distance_bps": 35.0,
                "trigger_zone_bps": 8.0,
            },
            "evaluation": {
                "sample_scale": 8.0,
                "recent_weight": 0.55,
                "drift_penalty_ratio": 0.75,
            },
            "experiment": {},
            "predicate_search": {
                "max_numeric_fields": 8,
                "max_pairwise_numeric_fields": 6,
                "max_categorical_fields": 4,
                "max_clause_depth": 3,
                "beam_width": 6,
                "max_expansions_per_depth": 32,
                "max_single_predicates_per_base": 6,
                "max_pairwise_predicates_per_base": 4,
                "max_candidates_per_base": 8,
                "min_events_per_predicate": 3,
                "min_support_ratio": 0.2,
                "min_edge_lift_bps": 2.0,
                "min_pairwise_lift_bps": 3.0,
            },
        },
    )


class CandidateEngineTests(unittest.TestCase):
    def test_candidate_key_is_canonical_across_clause_order(self) -> None:
        predicate_left = {
            "logic": "all",
            "clauses": [
                {"field": "macro_regime_bucket", "op": "lte", "value": 24.06, "label": "calm"},
                {"field": "meta_letter_index", "op": "between", "value": [4, 7], "label": "mid_letters"},
            ],
        }
        predicate_right = {
            "logic": "all",
            "clauses": list(reversed(predicate_left["clauses"])),
        }
        left_key = _candidate_key(family_stream_id="family-1", predicate=predicate_left)
        right_key = _candidate_key(family_stream_id="family-1", predicate=predicate_right)
        self.assertEqual(left_key, right_key)
        self.assertEqual(_predicate_summary(predicate_left), _predicate_summary(predicate_right))

    def test_score_candidate_families_promotes_conditioned_predicate_candidates(self) -> None:
        config = _config()
        evaluations = []
        for idx in range(12):
            high_flow = idx < 6
            evaluations.append(
                PolicyEvaluation(
                    evaluation_key=f"eval-{idx}",
                    event_key=f"event-{idx}",
                    event_timestamp_ms=1_700_000_000_000 + (idx * 60_000),
                    indicator_type="moving_anchor",
                    timeframe="1h",
                    approach_side="from_above",
                    side="long",
                    stop_distance_pct=1.0,
                    holding_hours=6,
                    entry_price=70_000.0,
                    exit_price=70_100.0,
                    exit_timestamp_ms=1_700_000_360_000 + (idx * 60_000),
                    exit_reason="time_barrier",
                    return_bps=18.0 if high_flow else -4.0,
                    mfe_bps=25.0 if high_flow else 6.0,
                    mae_bps=-6.0 if high_flow else -18.0,
                    feature_snapshot={
                        "flow_context_score": 0.95 if high_flow else -0.85,
                        "options_context_score": 0.1,
                        "macro_context_score": 0.05,
                    },
                    event_context={"level_naked": True, "level_age_hours": 4.0},
                )
            )
        summary = score_candidate_families(evaluations, config)
        candidates = list(summary.get("candidate_families") or [])
        self.assertTrue(candidates)
        conditioned = [row for row in candidates if int(row.get("predicate_clause_count") or 0) > 0]
        self.assertTrue(conditioned)
        best = conditioned[0]
        self.assertIn("flow_context_score", str(best.get("predicate_summary") or ""))
        self.assertGreater(float(best.get("edge_lift_bps") or 0.0), 0.0)
        self.assertGreater(float(best.get("expectancy_bps") or 0.0), float(best.get("base_expectancy_bps") or 0.0))
        self.assertGreaterEqual(int((summary.get("search_diagnostics") or {}).get("accepted_predicate_count") or 0), 2)

    def test_score_candidate_families_keeps_multi_clause_beam_candidates(self) -> None:
        config = _config()
        evaluations = []
        for idx in range(16):
            both = idx < 4
            flow_only = 4 <= idx < 8
            evaluations.append(
                PolicyEvaluation(
                    evaluation_key=f"eval-depth-{idx}",
                    event_key=f"event-depth-{idx}",
                    event_timestamp_ms=1_700_100_000_000 + (idx * 60_000),
                    indicator_type="window_anchor",
                    timeframe="4h",
                    approach_side="from_above",
                    side="long",
                    stop_distance_pct=2.0,
                    holding_hours=12,
                    entry_price=70_000.0,
                    exit_price=70_120.0,
                    exit_timestamp_ms=1_700_100_360_000 + (idx * 60_000),
                    exit_reason="time_barrier",
                    return_bps=30.0 if both else (11.0 if flow_only else -7.0),
                    mfe_bps=36.0 if both else (18.0 if flow_only else 5.0),
                    mae_bps=-4.0 if both else (-8.0 if flow_only else -19.0),
                    feature_snapshot={
                        "flow_context_score": 0.95 if (both or flow_only) else -0.8,
                        "macro_context_score": 0.9 if both else (-0.4 if flow_only else -0.7),
                        "options_context_score": 0.1 if both else (0.2 if flow_only else 0.75),
                    },
                    event_context={"level_naked": True, "level_age_hours": 6.0},
                )
            )
        summary = score_candidate_families(evaluations, config)
        conditioned = [
            row
            for row in list(summary.get("candidate_families") or [])
            if int(row.get("predicate_clause_count") or 0) >= 2
        ]
        self.assertTrue(conditioned)
        best = conditioned[0]
        self.assertGreater(float(best.get("edge_lift_bps") or 0.0), 0.0)
        self.assertGreaterEqual(int(best.get("search_depth") or 0), 2)
        self.assertTrue(any(len(list(row.get("predicate_fields") or [])) >= 2 for row in conditioned))
        self.assertEqual(
            len([str(row.get("candidate_key") or "") for row in conditioned]),
            len({str(row.get("candidate_key") or "") for row in conditioned}),
        )

    def test_build_live_registry_prefers_currently_matching_conditioned_candidate(self) -> None:
        config = _config()
        family_summary = {
            "candidate_families": [
                {
                    "candidate_key": "cand-uncond",
                    "family_key": "cand-uncond",
                    "family_stream_id": "family-1",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "stop_distance_pct": 1.0,
                    "holding_hours": 6,
                    "status": "ready",
                    "event_count": 12,
                    "expectancy_bps": 8.0,
                    "recent_expectancy_bps": 7.0,
                    "win_rate": 0.55,
                    "tail_10_bps": -15.0,
                    "significance_score": 0.62,
                    "drift_status": "stable",
                    "predicate": {"clauses": []},
                    "predicate_summary": "unconditional",
                    "predicate_clause_count": 0,
                    "support_ratio": 1.0,
                    "edge_lift_bps": 0.0,
                    "operative_label": "moving_anchor 1h",
                },
                {
                    "candidate_key": "cand-conditioned",
                    "family_key": "cand-conditioned",
                    "family_stream_id": "family-1",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "stop_distance_pct": 1.0,
                    "holding_hours": 6,
                    "status": "ready",
                    "event_count": 6,
                    "expectancy_bps": 18.0,
                    "recent_expectancy_bps": 19.0,
                    "win_rate": 0.66,
                    "tail_10_bps": -9.0,
                    "significance_score": 0.78,
                    "drift_status": "stable",
                    "predicate": {
                        "clauses": [
                            {"field": "flow_context_score", "op": "gte", "value": 0.8, "label": "q75_or_higher"}
                        ]
                    },
                    "predicate_summary": "flow_context_score>=0.8000 (q75_or_higher)",
                    "predicate_clause_count": 1,
                    "support_ratio": 0.5,
                    "edge_lift_bps": 10.0,
                    "operative_label": "moving_anchor 1h | context high",
                },
            ]
        }
        inputs = PolicyInputSet(
            as_of_ms=1_700_000_000_000,
            as_of_utc="2023-11-14T22:13:20Z",
            current_price=70_000.0,
            event_bars=[
                EventBar(
                    bucket_ms=1_700_000_000_000,
                    open_px=70_000.0,
                    high_px=70_005.0,
                    low_px=69_995.0,
                    close_px=70_000.0,
                    trades=10,
                    total_qty=1.0,
                    total_quote_qty=70_000.0,
                    signed_quote_flow=10.0,
                    taker_share=0.5,
                )
            ],
            touched_levels=[],
            active_levels=[
                {
                    "level_id": "lvl-1",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "exchange": "position_backend",
                    "price": 69_950.0,
                    "naked": True,
                    "status": "active",
                    "metadata": {},
                }
            ],
            feature_rows=[],
            current_feature_snapshot={"flow_context_score": 0.92},
            data_quality_snapshot={},
            issues=[],
        )
        live_registry = build_live_registry(inputs=inputs, family_summary=family_summary, config=config)
        self.assertEqual(len(live_registry), 1)
        self.assertEqual(live_registry[0]["candidate_key"], "cand-conditioned")
        self.assertIn("context high", str(live_registry[0].get("operative_label") or ""))

    def test_build_live_registry_matches_between_predicate_program(self) -> None:
        config = _config()
        family_summary = {
            "candidate_families": [
                {
                    "candidate_key": "cand-between",
                    "family_key": "cand-between",
                    "family_stream_id": "family-2",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "stop_distance_pct": 1.0,
                    "holding_hours": 6,
                    "status": "ready",
                    "event_count": 9,
                    "expectancy_bps": 14.0,
                    "recent_expectancy_bps": 13.0,
                    "win_rate": 0.62,
                    "tail_10_bps": -10.0,
                    "significance_score": 0.7,
                    "drift_status": "stable",
                    "predicate": {
                        "logic": "all",
                        "clauses": [
                            {"field": "flow_context_score", "op": "between", "value": [0.2, 0.8], "label": "mid_regime"}
                        ],
                    },
                    "predicate_summary": "flow_context_score in [0.2000, 0.8000] (mid_regime)",
                    "predicate_clause_count": 1,
                    "predicate_fields": ["flow_context_score"],
                    "support_ratio": 0.4,
                    "edge_lift_bps": 5.0,
                    "operative_label": "moving_anchor 1h | context mid",
                }
            ],
            "feature_quantiles": {"flow_context_score": {"q25": 0.2, "q50": 0.5, "q75": 0.8}},
        }
        inputs = PolicyInputSet(
            as_of_ms=1_700_000_000_000,
            as_of_utc="2023-11-14T22:13:20Z",
            current_price=70_000.0,
            event_bars=[
                EventBar(
                    bucket_ms=1_700_000_000_000,
                    open_px=70_000.0,
                    high_px=70_005.0,
                    low_px=69_995.0,
                    close_px=70_000.0,
                    trades=10,
                    total_qty=1.0,
                    total_quote_qty=70_000.0,
                    signed_quote_flow=10.0,
                    taker_share=0.5,
                )
            ],
            touched_levels=[],
            active_levels=[
                {
                    "level_id": "lvl-2",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "exchange": "position_backend",
                    "price": 69_950.0,
                    "naked": True,
                    "status": "active",
                    "metadata": {},
                }
            ],
            feature_rows=[],
            current_feature_snapshot={"flow_context_score": 0.55},
            data_quality_snapshot={},
            issues=[],
        )
        live_registry = build_live_registry(inputs=inputs, family_summary=family_summary, config=config)
        self.assertEqual(len(live_registry), 1)
        self.assertEqual(live_registry[0]["candidate_key"], "cand-between")

    def test_score_candidate_families_uses_history_aware_controller_metadata(self) -> None:
        config = _config()
        controller = {
            "node_stats": {
                "event-family-controller": {
                    "candidate::old": {
                        "node_key": "candidate::old",
                        "visits": 9,
                        "reward_mean": 1.1,
                        "best_reward": 1.6,
                    }
                }
            },
            "judge_prior": {
                "global": {
                    "clauses": {
                        "flow_context_score:gte:q75_or_higher": {
                            "count": 8,
                            "reward_mean": 0.9,
                            "promotion_rate": 0.5,
                            "retirement_rate": 0.0,
                        }
                    },
                    "fields": {
                        "flow_context_score": {
                            "count": 10,
                            "reward_mean": 0.7,
                            "promotion_rate": 0.4,
                            "retirement_rate": 0.0,
                        }
                    },
                    "depths": {
                        "1": {
                            "count": 12,
                            "reward_mean": 0.6,
                            "promotion_rate": 0.35,
                            "retirement_rate": 0.0,
                        }
                    },
                },
                "families": {},
                "summary": {"sample_count": 12},
            },
        }
        evaluations = []
        for idx in range(12):
            high_flow = idx < 6
            evaluations.append(
                PolicyEvaluation(
                    evaluation_key=f"eval-history-{idx}",
                    event_key=f"event-history-{idx}",
                    event_timestamp_ms=1_700_300_000_000 + (idx * 60_000),
                    indicator_type="moving_anchor",
                    timeframe="1h",
                    approach_side="from_above",
                    side="long",
                    stop_distance_pct=1.0,
                    holding_hours=6,
                    entry_price=70_000.0,
                    exit_price=70_100.0,
                    exit_timestamp_ms=1_700_300_360_000 + (idx * 60_000),
                    exit_reason="time_barrier",
                    return_bps=17.0 if high_flow else -3.0,
                    mfe_bps=24.0 if high_flow else 5.0,
                    mae_bps=-7.0 if high_flow else -17.0,
                    feature_snapshot={
                        "flow_context_score": 0.95 if high_flow else -0.75,
                        "options_context_score": 0.15,
                        "macro_context_score": 0.05,
                    },
                    event_context={"level_naked": True, "level_age_hours": 4.0},
                )
            )
        with unittest.mock.patch("alpha_lab.candidate_engine._base_family_stream_id", return_value="event-family-controller"):
            summary = score_candidate_families(evaluations, config, controller=controller)
        candidates = list(summary.get("candidate_families") or [])
        conditioned = [row for row in candidates if int(row.get("predicate_clause_count") or 0) > 0]
        self.assertTrue(conditioned)
        best = conditioned[0]
        self.assertGreater(float(best.get("judge_prior_score") or 0.0), 0.0)
        self.assertGreater(float(best.get("controller_score") or 0.0), 0.0)
        self.assertIn("search_controller", summary.get("search_diagnostics") or {})

    def test_parallel_family_scoring_matches_serial_shape(self) -> None:
        serial_config = _config()
        parallel_config = AlphaLabConfig(
            root=serial_config.root,
            raw={
                **serial_config.raw,
                "evaluation": {
                    **serial_config.raw.get("evaluation", {}),
                    "parallel_family_workers": 2,
                    "parallel_batch_factor": 2,
                    "parallel_min_family_count": 2,
                    "parallel_scoring_timeout_sec": 120,
                },
            },
        )
        evaluations = []
        for family in range(3):
            for idx in range(10):
                high_flow = idx < 5
                evaluations.append(
                    PolicyEvaluation(
                        evaluation_key=f"eval-par-{family}-{idx}",
                        event_key=f"event-par-{family}-{idx}",
                        event_timestamp_ms=1_700_400_000_000 + (family * 1_000_000) + (idx * 60_000),
                        indicator_type=f"session_{family}_event_family",
                        timeframe=f"{family + 1}h",
                        approach_side="from_above",
                        side="long",
                        stop_distance_pct=1.0,
                        holding_hours=6,
                        entry_price=70_000.0,
                        exit_price=70_100.0,
                        exit_timestamp_ms=1_700_400_360_000 + (family * 1_000_000) + (idx * 60_000),
                        exit_reason="time_barrier",
                        return_bps=20.0 if high_flow else -5.0,
                        mfe_bps=28.0 if high_flow else 6.0,
                        mae_bps=-5.0 if high_flow else -18.0,
                        feature_snapshot={
                            "flow_context_score": 0.95 if high_flow else -0.8,
                            "macro_context_score": 0.6 if high_flow else -0.2,
                            "options_context_score": 0.15,
                        },
                        event_context={"level_naked": True, "level_age_hours": 2.0 + family},
                    )
                )
        serial = score_candidate_families(evaluations, serial_config)
        parallel = score_candidate_families(evaluations, parallel_config)
        self.assertEqual(serial["evaluated_event_count"], parallel["evaluated_event_count"])
        self.assertEqual(serial["ready_family_count"], parallel["ready_family_count"])
        self.assertEqual(
            {str(row.get("candidate_key")) for row in serial.get("candidate_families", [])},
            {str(row.get("candidate_key")) for row in parallel.get("candidate_families", [])},
        )
        self.assertTrue(bool(parallel.get("search_diagnostics", {}).get("parallel_enabled")))


if __name__ == "__main__":
    unittest.main()
