from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alpha_lab.lab_research import run_lab_research
from alpha_lab.config import AlphaLabConfig
from alpha_lab.store import AlphaLabStore


def _config(root: Path) -> AlphaLabConfig:
    return AlphaLabConfig(
        root=root,
        raw={
            "runtime": {"runtime_root": str(root / "runtime")},
            "output": {},
            "polling": {},
            "data": {"exchange": "position_backend", "symbol": "PRIMARY-USD"},
            "policy": {
                "min_events_per_family": 12,
                "medium_significance_threshold": 0.4,
            },
            "evaluation": {},
            "experiment": {
                "default_indicator_limit": 16,
                "default_stop_grid": [0.5, 1.0, 2.0, 3.0],
                "default_holding_hours": [2, 6, 12, 24],
            },
            "features": {},
            "event_bars": {},
        },
    )


class AlphaLabResearchTests(unittest.TestCase):
    def test_run_lab_research_records_promotions_and_retirements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = AlphaLabStore(root / "state.sqlite")
            config = _config(root)
            store.record_research_run(
                research_key="prev-exp",
                request_key="prev-request",
                source_job_key=None,
                summary="old summary",
                request_payload={"request_key": "prev-request"},
                scoreboard={},
                latest_json_path=str(root / "prev.json"),
                candidates=[
                    {
                        "candidate_key": "family-old",
                        "indicator_type": "moving_anchor",
                        "timeframe": "1h",
                        "approach_side": "from_above",
                        "stop_distance_pct": 1.0,
                        "holding_hours": 6,
                        "status": "ready",
                        "event_count": 20,
                        "expectancy_bps": 12.0,
                        "recent_expectancy_bps": 10.0,
                        "win_rate": 0.6,
                        "tail_10_bps": -20.0,
                        "significance_score": 0.8,
                        "drift_status": "stable",
                        "slice_scorecards": [],
                        "promoted": True,
                        "retired": False,
                    }
                ],
            )
            family_rows = [
                {
                    "family_key": "family-new",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "stop_distance_pct": 1.0,
                    "holding_hours": 6,
                    "status": "ready",
                    "event_count": 24,
                    "expectancy_bps": 18.0,
                    "recent_expectancy_bps": 19.0,
                    "win_rate": 0.66,
                    "tail_10_bps": -16.0,
                    "significance_score": 0.9,
                    "drift_status": "stable",
                    "slice_scorecards": [],
                }
            ]
            with (
                patch(
                    "alpha_lab.lab_research.build_policy_input_set",
                    return_value=SimpleNamespace(as_of_ms=1_700_000_000_000, as_of_utc="2023-11-14T22:13:20Z"),
                ),
                patch("alpha_lab.lab_research.derive_event_observations", return_value=[]),
                patch("alpha_lab.lab_research.simulate_policies", return_value=[]),
                patch(
                    "alpha_lab.lab_research.score_candidate_families",
                    return_value={
                        "validation_state": "candidate_ready",
                        "evaluated_event_count": 24,
                        "evaluation_count": 96,
                        "family_count": 1,
                        "ready_family_count": 1,
                        "candidate_families": family_rows,
                        "rejected_candidates": [{
                            "candidate_key": "family-rejected",
                            "indicator_type": "moving_anchor",
                            "timeframe": "1h",
                            "approach_side": "from_above",
                            "stop_distance_pct": 2.0,
                            "holding_hours": 12,
                            "predicate_summary": "macro_context_score<=-0.7000 (q25_or_lower)",
                            "reason": "recent_expectancy_non_positive",
                        }],
                        "search_diagnostics": {
                            "evaluated_predicate_count": 18,
                            "accepted_predicate_count": 4,
                        },
                    },
                ),
                patch("alpha_lab.lab_research.build_live_registry", return_value=[]),
            ):
                result = run_lab_research(
                    config=config,
                    store=store,
                    request_payload={
                        "title": "Event sweep",
                        "objective": "Promote live event-conditioned families.",
                        "experiment_spec": {"indicator_types": ["moving_anchor"], "timeframes": ["1h"]},
                    },
                )
            self.assertEqual(len(result["promotions"]), 1)
            self.assertEqual(result["promotions"][0]["candidate_key"], "family-new")
            self.assertEqual(len(result["retirement_updates"]), 1)
            self.assertEqual(result["retirement_updates"][0]["candidate_key"], "family-old")
            self.assertEqual(len(result["rejected_candidates"]), 1)
            self.assertEqual(result["scoreboard"]["rejected_candidate_count"], 1)
            self.assertEqual(result["scoreboard"]["search_diagnostics"]["evaluated_predicate_count"], 18)
            self.assertIn("research_charter", result)
            self.assertIn("loop_discipline", result)
            self.assertGreaterEqual(int(result["loop_discipline"]["discard_candidate_count"]), 1)
            self.assertEqual(result["scoreboard"]["research_charter"]["truth_arbiter"], "deterministic_replay")
            latest = store.latest_research_run()
            self.assertEqual(latest["request"]["title"], "Event sweep")
            self.assertTrue(Path(result["artifact_path"]).exists())
            store.close()


if __name__ == "__main__":
    unittest.main()
