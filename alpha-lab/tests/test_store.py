from pathlib import Path
import tempfile
import unittest

from alpha_lab.store import AlphaLabStore


class AlphaLabStoreTests(unittest.TestCase):
    def test_applies_sqlite_runtime_pragmas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AlphaLabStore(
                Path(tmp) / "state.sqlite",
                busy_timeout_ms=8_000,
                journal_mode="wal",
                synchronous="normal",
            )
            try:
                busy_timeout = store.conn.execute("PRAGMA busy_timeout").fetchone()[0]
                journal_mode = store.conn.execute("PRAGMA journal_mode").fetchone()[0]
                synchronous = store.conn.execute("PRAGMA synchronous").fetchone()[0]
            finally:
                store.close()

            self.assertEqual(busy_timeout, 8_000)
            self.assertEqual(str(journal_mode).lower(), "wal")
            self.assertIn(str(synchronous).lower(), {"1", "normal"})

    def test_records_lab_runs_and_research_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AlphaLabStore(Path(tmp) / "state.sqlite")
            store.record_lab_run(
                run_key="run-1",
                mode="live",
                lab_payload={
                    "as_of_ms": 1_000,
                    "as_of_utc": "1970-01-01T00:00:01Z",
                    "validation_state": "calibrating",
                    "summary": {"family_count": 1},
                    "issues": ["sample"],
                    "manifest": {"manifest_id": "manifest-1"},
                    "candidates": [
                        {
                            "candidate_id": "candidate-1",
                            "family_id": "family-1",
                            "generator": "event_family",
                            "mechanism": "mean_reversion",
                        }
                    ],
                    "trials": [
                        {
                            "trial_id": "trial-1",
                            "candidate_id": "candidate-1",
                            "manifest_id": "manifest-1",
                            "evaluation_plan_id": "plan-1",
                            "execution_semantics_version": "v1",
                        }
                    ],
                    "sleeves": [
                        {
                            "sleeve_id": "sleeve-1",
                            "candidate_id": "candidate-1",
                            "promotion_state": "challenger",
                        }
                    ],
                    "attention": [
                        {
                            "attention_key": "attention-1",
                            "sleeve_id": "sleeve-1",
                            "candidate_id": "candidate-1",
                            "trigger_state": "setup",
                            "significance_band": "medium",
                        }
                    ],
                },
                latest_json_path="/tmp/latest_lab.json",
            )
            latest_run = store.latest_lab_run()
            self.assertEqual(latest_run["run_key"], "run-1")
            self.assertEqual(latest_run["summary"]["family_count"], 1)
            self.assertEqual(latest_run["candidates"][0]["family_id"], "family-1")
            self.assertEqual(latest_run["sleeves"][0]["promotion_state"], "challenger")
            controller = store.load_search_controller(max_candidate_rows=32)
            self.assertIn("family-1", controller["node_stats"])
            self.assertEqual((controller.get("family_budget") or {}).get("family-1", {}).get("status"), "normal")
            self.assertEqual((controller.get("family_budget") or {}).get("family-1", {}).get("trial_count"), 1)
            self.assertGreaterEqual(controller["judge_prior"]["summary"]["sample_count"], 1)

            store.record_research_run(
                research_key="research-1",
                request_key="request-1",
                source_job_key="job-1",
                summary="summary",
                request_payload={"request_key": "request-1"},
                scoreboard={"ready_family_count": 1},
                latest_json_path="/tmp/latest_research.json",
                candidates=[
                    {
                        "candidate_key": "family-1",
                        "indicator_type": "moving_anchor",
                        "timeframe": "1h",
                        "approach_side": "from_above",
                        "stop_distance_pct": 1.0,
                        "holding_hours": 6,
                        "promoted": True,
                        "retired": False,
                    }
                ],
            )
            latest_research = store.latest_research_run()
            self.assertEqual(latest_research["research_key"], "research-1")
            self.assertEqual(latest_research["scoreboard"]["ready_family_count"], 1)
            self.assertEqual(latest_research["candidates"][0]["candidate_key"], "family-1")
            store.close()

    def test_prune_history_keeps_recent_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AlphaLabStore(Path(tmp) / "state.sqlite")
            try:
                for idx in range(3):
                    run_key = f"run-{idx}"
                    manifest_id = f"manifest-{idx}"
                    store.record_lab_run(
                        run_key=run_key,
                        mode="live",
                        lab_payload={
                            "as_of_ms": 1_000 + idx,
                            "as_of_utc": f"1970-01-01T00:00:0{idx}Z",
                            "validation_state": "calibrating",
                            "summary": {"family_count": idx},
                            "issues": [],
                            "manifest": {"manifest_id": manifest_id},
                            "candidates": [
                                {
                                    "candidate_id": f"candidate-{idx}",
                                    "family_id": f"family-{idx}",
                                    "generator": "event_family",
                                    "mechanism": "mean_reversion",
                                }
                            ],
                            "trials": [
                                {
                                    "trial_id": f"trial-{idx}",
                                    "candidate_id": f"candidate-{idx}",
                                    "manifest_id": manifest_id,
                                    "evaluation_plan_id": "plan-1",
                                    "execution_semantics_version": "v1",
                                }
                            ],
                            "sleeves": [
                                {
                                    "sleeve_id": f"sleeve-{idx}",
                                    "candidate_id": f"candidate-{idx}",
                                    "promotion_state": "challenger",
                                }
                            ],
                            "attention": [],
                        },
                        latest_json_path=None,
                    )
                    store.record_research_run(
                        research_key=f"research-{idx}",
                        request_key=f"request-{idx}",
                        source_job_key=None,
                        summary=f"summary-{idx}",
                        request_payload={"request_key": f"request-{idx}"},
                        scoreboard={"ready_family_count": idx},
                        latest_json_path=None,
                        candidates=[
                            {
                                "candidate_key": f"family-{idx}",
                                "indicator_type": "moving_anchor",
                                "timeframe": "1h",
                                "approach_side": "from_above",
                                "stop_distance_pct": 1.0,
                                "holding_hours": 6,
                                "promoted": True,
                                "retired": False,
                            }
                        ],
                    )
                stale_lab = store._select_stale_lab_run_keys(keep_lab_runs=1)
                stale_research = store._select_stale_research_keys(keep_research_runs=1)
                self.assertEqual(stale_lab, ["run-1", "run-0"])
                self.assertEqual(stale_research, ["research-1", "research-0"])
                summary = store.prune_history(retain_lab_runs=1, retain_research_runs=1)
                latest_run = store.latest_lab_run()
                latest_research = store.latest_research_run()
                self.assertEqual(latest_run["run_key"], "run-2")
                self.assertEqual(latest_research["research_key"], "research-2")
                self.assertEqual(summary["stale_lab_runs_pruned"], 2)
                self.assertEqual(summary["stale_research_runs_pruned"], 2)
                self.assertEqual(
                    store.conn.execute("select count(*) from lab_runs").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    store.conn.execute("select count(*) from research_runs").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    store.conn.execute("select count(*) from candidates").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    store.conn.execute("select count(*) from research_candidates").fetchone()[0],
                    1,
                )
            finally:
                store.close()

    def test_compacts_hot_state_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AlphaLabStore(Path(tmp) / "state.sqlite")
            try:
                store.record_lab_run(
                    run_key="run-compact",
                    mode="live",
                    lab_payload={
                        "as_of_ms": 2_000,
                        "as_of_utc": "1970-01-01T00:00:02Z",
                        "validation_state": "candidate_ready",
                        "summary": {"family_count": 1},
                        "issues": [],
                        "manifest": {"manifest_id": "manifest-compact"},
                        "candidates": [
                            {
                                "candidate_id": "candidate-compact",
                                "candidate_key": "candidate-compact",
                                "family_id": "family-compact",
                                "generator": "event_family",
                                "mechanism": "mean_reversion",
                                "indicator_type": "moving_anchor",
                                "timeframe": "1h",
                                "approach_side": "from_above",
                                "stop_distance_pct": 1.0,
                                "holding_hours": 6,
                                "status": "ready",
                                "predicate_summary": "macro ok",
                                "predicate": {"logic": "and", "clauses": [{"field": "macro_regime_bucket", "op": "<=", "value": 20.0}]},
                                "predicate_fields": ["macro_regime_bucket"],
                                "search_context": {
                                    "search_depth": 2,
                                    "controller_score": 0.7,
                                    "judge_prior_score": 0.6,
                                    "raw_large_blob": {"nested": list(range(100))},
                                },
                                "expression": {"irrelevant_large_blob": list(range(200))},
                                "instrument_expression": {
                                    "primary_instrument": "primary_perp",
                                    "expression_style": "directional_mean_reversion",
                                    "hedge_overlay": "none",
                                    "raw_large_blob": {"nested": list(range(100))},
                                },
                            }
                        ],
                        "trials": [
                            {
                                "trial_id": "trial-compact",
                                "candidate_id": "candidate-compact",
                                "manifest_id": "manifest-compact",
                                "evaluation_plan_id": "plan-1",
                                "execution_semantics_version": "v1",
                                "score_summary": {"score": 1.2, "raw_large_blob": list(range(100))},
                            }
                        ],
                        "sleeves": [
                            {
                                "sleeve_id": "sleeve-compact",
                                "candidate_id": "candidate-compact",
                                "promotion_state": "challenger",
                                "mechanism": "mean_reversion",
                                "active_expression": {"operative_label": "compact", "raw_large_blob": list(range(100))},
                                "instrument_expression": {"primary_instrument": "primary_perp", "raw_large_blob": list(range(100))},
                                "risk_envelope": {"max_drawdown_bps": 120.0, "raw_large_blob": list(range(100))},
                                "monitoring_contract": {"review": "needed", "raw_large_blob": list(range(100))},
                            }
                        ],
                        "attention": [
                            {
                                "attention_key": "attention-compact",
                                "candidate_id": "candidate-compact",
                                "trigger_state": "setup",
                                "significance_band": "medium",
                                "predicate_summary": "macro ok",
                                "raw_large_blob": list(range(100)),
                            }
                        ],
                    },
                    latest_json_path=None,
                )
                candidate_summary = store.conn.execute(
                    "select summary_json from candidates where run_key = 'run-compact'"
                ).fetchone()[0]
                sleeve_summary = store.conn.execute(
                    "select summary_json from sleeves where run_key = 'run-compact'"
                ).fetchone()[0]
                self.assertNotIn("raw_large_blob", candidate_summary)
                self.assertNotIn("raw_large_blob", sleeve_summary)
                latest_run = store.latest_lab_run()
                self.assertEqual(latest_run["candidates"][0]["predicate_summary"], "macro ok")
                self.assertEqual(latest_run["sleeves"][0]["promotion_state"], "challenger")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
