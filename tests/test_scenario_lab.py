from pathlib import Path
import tempfile
import unittest

from confinia.scenario_lab import build_market_world, render_scenario_report


class ScenarioLabTests(unittest.TestCase):
    def test_build_market_world_includes_intervention_and_tension_surfaces(self) -> None:
        packet_view = {
            "alpha_lab_pack": {
                "summary": {"ready_candidate_count": 4, "promoted_sleeve_count": 1, "challenger_sleeve_count": 2},
            },
            "deployment_preview_pack": {
                "deployment_mode": "inventory_management_only",
                "active_sleeves": [
                    {
                        "sleeve_id": "sleeve-1",
                        "candidate_id": "cand-1",
                        "recommended_side": "long",
                        "weight": 0.55,
                        "predicate_summary": "context high and macro stable",
                        "operative_label": "moving_anchor 1h | context high",
                        "hedge_overlay": "protective_put_or_put_spread",
                        "judge_prior_score": 0.4,
                        "historical_reward_mean": 0.6,
                        "controller_score": 0.8,
                    }
                ],
                "inventory_targets": {
                    "management_only": True,
                    "fresh_add_allowed": False,
                },
                "portfolio_blueprint": {"active_sleeve_count": 1},
                "execution_posture": {"hedge_friendly": True, "macro_caution": True},
            },
            "position_awareness_pack": {
                "aggregate": {"decision_safe": True, "gross_delta": 3.0, "net_delta": 2.5},
                "position_backend": {"positions": [{"asset": "PRIMARY", "size": 3.0}]},
            },
            "options_surface_pack": {
                "expiries": [{"expiry": "2026-03-27"}],
                "issues": ["skew_snapshot_sparse"],
            },
            "macro_pack": {"macro_db": {"regime_status": "fragile"}},
            "freshness_and_lineage": {
                "primary_decision_gate": {
                    "fresh_directional_sponsorship_allowed": False,
                    "inventory_management_allowed": True,
                }
            },
        }
        world = build_market_world(
            request={
                "title": "Scenario test",
                "objective": "Test the world contract",
                "scenario_spec": {"watch_variables": ["primary_acceptance", "skew_repair"]},
            },
            packet_view=packet_view,
            case_payload={"case_key": "case-1", "title": "Event Review", "summary": "Test case", "linked_hypotheses": ["hyp-1"]},
            context_spine={"summary": {"node_count": 8}},
        )
        self.assertTrue(world["decision_lenses"])
        self.assertTrue(world["intervention_menu"])
        self.assertTrue(world["world_tensions"])
        self.assertTrue(world["active_sleeves"])
        self.assertIn("primary_acceptance", world["unknowns"])
        self.assertIn("options_issue:skew_snapshot_sparse", world["unknowns"])

    def test_render_scenario_report_renders_new_world_sections(self) -> None:
        scenario_world = {
            "scenario_key": "scenario-1",
            "actors": [{"label": "ETF allocator"}],
            "horizon_label": "6h",
            "perturbations": ["macro shock"],
            "decision_lenses": [{"lens": "alpha_lab", "summary": "1 promoted sleeve"}],
            "intervention_menu": [{"action": "trim_inventory", "summary": "Reduce inventory"}],
            "world_tensions": [{"label": "macro_caution_vs_local_edge", "summary": "Macro caution is active"}],
            "active_sleeves": [{"operative_label": "moving_anchor 1h", "recommended_side": "long", "weight": 0.5, "hedge_overlay": "put_spread"}],
            "unknowns": ["primary_acceptance"],
        }
        report = {
            "request_key": "req-1",
            "request_title": "Scenario title",
            "status": "completed",
            "summary": "Scenario summary",
            "context_key": "ctx-1",
            "scenario_path_tree": [{"title": "bounce", "summary": "Bounce path", "signals": ["flow repair"]}],
            "scenario_triggers": [{"label": "break", "description": "Break trigger"}],
            "scenario_missing_observables": [],
        }
        rendered = render_scenario_report(report, scenario_world=scenario_world, events=[])
        self.assertIn("## Decision Lenses", rendered)
        self.assertIn("## Intervention Menu", rendered)
        self.assertIn("## Tensions", rendered)
        self.assertIn("## Active Sleeves", rendered)
        self.assertIn("## Unknowns", rendered)


if __name__ == "__main__":
    unittest.main()
