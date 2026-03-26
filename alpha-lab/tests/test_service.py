import json
import logging
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from alpha_lab.config import AlphaLabConfig
from alpha_lab.contracts import EventBar, PolicyInputSet
from alpha_lab.lab_engine import lab_metrics_snapshot, published_lab_snapshot
from alpha_lab.service import _health_payload, _write_failure_health, backfill_eval, run_once, runtime_paths
from alpha_lab.store import AlphaLabStore


def _config(root: Path) -> AlphaLabConfig:
    return AlphaLabConfig(
        root=root,
        raw={
            "runtime": {"runtime_root": str(root / "runtime")},
            "output": {
                "health_path": "runtime/health.json",
                "max_snapshot_age_ms": 3_600_000,
                "max_live_registry_rows": 8,
            },
            "polling": {"poll_sec": 300},
            "data": {"exchange": "position_backend", "symbol": "PRIMARY-USD"},
            "event_bars": {"bar_ms": 60_000},
            "policy": {
                "stop_distances_pct": [0.5],
                "holding_hours": [2],
                "min_events_per_family": 1,
                "min_ready_families": 1,
                "min_ready_events": 1,
                "min_expectancy_bps": 1.0,
                "high_significance_threshold": 0.65,
                "medium_significance_threshold": 0.4,
            },
            "evaluation": {"sample_scale": 1.0, "recent_weight": 0.55, "drift_penalty_ratio": 0.75},
            "experiment": {},
            "features": {},
        },
    )


def _inputs() -> PolicyInputSet:
    return PolicyInputSet(
        as_of_ms=1_700_000_000_000,
        as_of_utc="2023-11-14T22:13:20Z",
        current_price=70_000.0,
        event_bars=[
            EventBar(
                bucket_ms=1_699_999_940_000,
                open_px=70_010.0,
                high_px=70_015.0,
                low_px=69_995.0,
                close_px=70_005.0,
                trades=10,
                total_qty=1.0,
                total_quote_qty=70_000.0,
                signed_quote_flow=10.0,
                taker_share=0.5,
            ),
            EventBar(
                bucket_ms=1_700_000_000_000,
                open_px=70_000.0,
                high_px=70_020.0,
                low_px=69_990.0,
                close_px=70_010.0,
                trades=12,
                total_qty=1.2,
                total_quote_qty=84_000.0,
                signed_quote_flow=12.0,
                taker_share=0.55,
            ),
        ],
        touched_levels=[],
        active_levels=[],
        feature_rows=[],
        current_feature_snapshot={},
        data_quality_snapshot={"data_confidence_score": 0.9},
        issues=[],
    )


class ServiceTests(unittest.TestCase):
    def test_health_payload_marks_stale_latest_lab_degraded(self) -> None:
        config = _config(Path("/tmp"))
        with patch("alpha_lab.service.datetime") as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(7_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            payload = _health_payload(
                config=config,
                latest_payload={"as_of_ms": 0, "as_of_utc": "1970-01-01T00:00:00Z", "validation_state": "calibrating"},
                metrics={},
                issues=[],
            )
        self.assertEqual(payload["status"], "degraded")
        self.assertIn("lab_stale:7200000>3600000", payload["issues"])

    def test_run_once_publishes_lab_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _config(root)
            with (
                patch("alpha_lab.service.build_policy_input_set", return_value=_inputs()),
                patch("alpha_lab.service.derive_event_observations", return_value=[]),
                patch("alpha_lab.service.simulate_policies", return_value=[]),
                patch(
                    "alpha_lab.service.score_candidate_families",
                    return_value={
                        "evaluated_event_count": 0,
                        "evaluation_count": 0,
                        "family_count": 0,
                        "ready_family_count": 0,
                        "validation_state": "calibrating",
                        "candidate_families": [],
                        "feature_quantiles": {},
                    },
                ),
                patch("alpha_lab.service.build_live_registry", return_value=[]),
            ):
                payload = run_once(config, mode="daemon")
            self.assertEqual(payload["evaluation_contract"]["mechanism"], "event_conditioned_policy")
            self.assertTrue((root / "runtime" / "published" / "latest_lab.json").exists())
            self.assertTrue((root / "runtime" / "published" / "latest_sleeves.json").exists())
            self.assertTrue((root / "runtime" / "published" / "latest_metrics.json").exists())
            published = json.loads((root / "runtime" / "published" / "latest_lab.json").read_text())
            artifact_dir = root / "runtime" / "artifacts" / f"{payload['as_of_ms']}_{payload['lab_run_key']}"
            artifact_payload = json.loads((artifact_dir / "latest_lab.json").read_text())
            study_root = root / "runtime" / "study_archive"
            self.assertTrue((artifact_dir / "latest_lab.json").exists())
            self.assertTrue((artifact_dir / "latest_sleeves.json").exists())
            self.assertTrue((artifact_dir / "latest_metrics.json").exists())
            self.assertTrue((study_root / "lab_runs").exists())
            self.assertTrue((study_root / "research_runs").exists())
            self.assertFalse((artifact_dir / "event_observations.json").exists())
            self.assertFalse((artifact_dir / "policy_evaluations.json").exists())
            self.assertNotIn("trials", published)
            self.assertIn("trials", artifact_payload)
            self.assertEqual((published.get("payload_contract") or {}).get("mode"), "compact_lab_snapshot")
            self.assertTrue((published.get("payload_contract") or {}).get("counts_are_totals"))
            manifest_hashes = ((artifact_payload.get("manifest") or {}).get("hashes") or {})
            self.assertTrue(manifest_hashes.get("event_bars_hash"))
            self.assertTrue(manifest_hashes.get("source_snapshot_hash"))

    def test_run_once_live_persists_raw_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _config(root)
            with (
                patch("alpha_lab.service.build_policy_input_set", return_value=_inputs()),
                patch("alpha_lab.service.derive_event_observations", return_value=[]),
                patch("alpha_lab.service.simulate_policies", return_value=[]),
                patch(
                    "alpha_lab.service.score_candidate_families",
                    return_value={
                        "evaluated_event_count": 0,
                        "evaluation_count": 0,
                        "family_count": 0,
                        "ready_family_count": 0,
                        "validation_state": "calibrating",
                        "candidate_families": [],
                        "feature_quantiles": {},
                    },
                ),
                patch("alpha_lab.service.build_live_registry", return_value=[]),
            ):
                payload = run_once(config, mode="live")
            artifact_dir = root / "runtime" / "artifacts" / f"{payload['as_of_ms']}_{payload['lab_run_key']}"
            self.assertTrue((artifact_dir / "event_observations.json").exists())
            self.assertTrue((artifact_dir / "policy_evaluations.json").exists())

    def test_run_once_persists_finalized_discovery_ledger_to_artifacts_and_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _config(root)
            family_rows = [
                {
                    "family_key": "fam-1",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "side": "long",
                    "stop_distance_pct": 0.5,
                    "holding_hours": 2,
                    "event_count": 12,
                    "expectancy_bps": 11.0,
                    "recent_expectancy_bps": 9.0,
                    "median_return_bps": 8.0,
                    "win_rate": 0.58,
                    "recent_win_rate": 0.55,
                    "tail_10_bps": -12.0,
                    "stability_score": 0.62,
                    "significance_score": 0.81,
                    "drift_status": "stable",
                    "status": "ready",
                    "slice_scorecards": [],
                }
            ]
            with (
                patch("alpha_lab.service.build_policy_input_set", return_value=_inputs()),
                patch("alpha_lab.service.derive_event_observations", return_value=[]),
                patch("alpha_lab.service.simulate_policies", return_value=[]),
                patch(
                    "alpha_lab.service.score_candidate_families",
                    return_value={
                        "evaluated_event_count": 12,
                        "evaluation_count": 12,
                        "family_count": 1,
                        "ready_family_count": 1,
                        "validation_state": "candidate_ready",
                        "candidate_families": family_rows,
                        "feature_quantiles": {},
                    },
                ),
                patch("alpha_lab.service.build_live_registry", return_value=[]),
            ):
                payload = run_once(config, mode="daemon")
            artifact_dir = root / "runtime" / "artifacts" / f"{payload['as_of_ms']}_{payload['lab_run_key']}"
            artifact_payload = json.loads((artifact_dir / "latest_lab.json").read_text())
            study_month = str(artifact_payload.get("generated_at_utc") or "")[:7]
            study_payload = (root / "runtime" / "study_archive" / "lab_runs" / f"{study_month}.jsonl").read_text().strip().splitlines()[-1]
            study_record = json.loads(study_payload)
            self.assertEqual((artifact_payload.get("summary") or {}).get("discovery", {}).get("family_count"), 1)
            self.assertEqual((payload.get("summary") or {}).get("discovery", {}).get("family_count"), 1)
            candidate = (artifact_payload.get("candidates") or [])[0]
            sleeve = (artifact_payload.get("sleeves") or [])[0]
            self.assertEqual(((candidate.get("program_contract") or {}).get("planner_output") or {}).get("program_type"), "event_conditioned_rule_v1")
            self.assertTrue(((candidate.get("program_contract") or {}).get("signatures") or {}).get("bundle"))
            self.assertEqual((sleeve.get("deployment_program") or {}).get("program_type"), "alpha_lab.deployment_program.v1")
            self.assertEqual((sleeve.get("verification_program") or {}).get("program_type"), "candidate_verifier_v1")
            self.assertEqual(study_record["record_type"], "alpha_lab_run_v1")
            self.assertTrue(study_record["manifest"]["hashes"]["event_bars_hash"])
            store = AlphaLabStore(root / "runtime" / "state" / "alpha_lab.sqlite")
            try:
                latest = store.latest_lab_run()
            finally:
                store.close()
            self.assertIsNotNone(latest)
            self.assertEqual((latest.get("summary") or {}).get("discovery", {}).get("family_count"), 1)
            self.assertTrue(latest.get("latest_json_path"))

    def test_backfill_eval_uses_historical_as_of(self) -> None:
        config = _config(Path("/tmp"))
        with patch("alpha_lab.service.run_once", return_value={"ok": True}) as run_once_mock:
            backfill_eval(config, hours=6)
        kwargs = run_once_mock.call_args.kwargs
        self.assertEqual(kwargs["mode"], "backfill_6h")
        self.assertIsInstance(kwargs["as_of_ms"], int)

    def test_write_failure_health_preserves_latest_snapshot_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _config(root)
            paths = runtime_paths(config)
            latest_payload = {
                "as_of_ms": 1_700_000_000_000,
                "as_of_utc": "2023-11-14T22:13:20Z",
                "validation_state": "candidate_ready",
                "actionability": "event_driven_monitoring",
                "lab_run_key": "abc123",
            }
            latest_metrics = {"generated_at_utc": "2023-11-14T22:14:00Z", "summary": {"ready_family_count": 2}}
            paths.latest_lab_json.parent.mkdir(parents=True, exist_ok=True)
            paths.latest_lab_json.write_text(json.dumps(latest_payload))
            paths.latest_metrics_json.write_text(json.dumps(latest_metrics))
            logger = logging.getLogger("alpha_lab_test")
            with patch.object(logger, "exception") as exception_mock:
                _write_failure_health(
                    config=config,
                    paths=paths,
                    error=RuntimeError("temporary upstream failure"),
                    logger=logger,
                )
            exception_mock.assert_called_once()
            health = json.loads(paths.health_json.read_text())
            self.assertEqual(health["status"], "degraded")
            self.assertEqual(health["validation_state"], "candidate_ready")
            self.assertEqual(health["lab_run_key"], "abc123")
            self.assertEqual(health["metrics"], latest_metrics)
            self.assertIn("daemon_iteration_failed:RuntimeError", health["issues"])

    def test_compact_publish_contracts_are_explicit(self) -> None:
        config = _config(Path("/tmp"))
        lab_payload = {
            "generated_at_utc": "2023-11-14T22:13:20Z",
            "lab_run_key": "run-1",
            "as_of_ms": 1_700_000_000_000,
            "as_of_utc": "2023-11-14T22:13:20Z",
            "evidence_mode": "deterministic_alpha_lab",
            "actionability": "validated_sleeve_supervision",
            "validation_state": "deployment_ready",
            "manifest": {"manifest_id": "manifest-1"},
            "evaluation_contract": {},
            "current_price": 70_000.0,
            "issues": [],
            "data_quality_snapshot": {},
            "current_context": {},
            "summary": {
                "candidate_count": 100,
                "rejected_candidate_count": 20,
                "attention_count": 30,
                "focus_count": 10,
                "sleeve_count": 90,
                "promoted_sleeve_count": 25,
                "challenger_sleeve_count": 50,
            },
            "latest_research": {},
            "candidates": [{"candidate_id": f"candidate-{idx}"} for idx in range(80)],
            "rejected_candidates": [{"candidate_id": f"rejected-{idx}"} for idx in range(18)],
            "attention": [{"attention_key": f"attention-{idx}"} for idx in range(24)],
            "focus": [{"focus_key": f"focus-{idx}"} for idx in range(9)],
            "sleeves": [
                {"sleeve_id": f"sleeve-{idx}", "promotion_state": "promoted" if idx < 25 else "challenger"}
                for idx in range(70)
            ],
        }
        published = published_lab_snapshot(lab_payload, config)
        published_contract = published.get("payload_contract") or {}
        self.assertEqual(published_contract.get("mode"), "compact_lab_snapshot")
        self.assertEqual((published_contract.get("total_counts") or {}).get("sleeves"), 90)
        self.assertEqual((published_contract.get("included_counts") or {}).get("sleeves"), len(published.get("sleeves") or []))
        self.assertEqual((published_contract.get("total_counts") or {}).get("promoted_sleeves"), 25)
        metrics = lab_metrics_snapshot(lab_payload)
        metrics_contract = metrics.get("payload_contract") or {}
        self.assertEqual(metrics_contract.get("mode"), "compact_metrics_snapshot")
        self.assertEqual((metrics_contract.get("total_counts") or {}).get("challenger_sleeves"), 50)
        self.assertEqual((metrics_contract.get("included_counts") or {}).get("promoted_sleeves"), len(metrics.get("promoted_sleeves") or []))


if __name__ == "__main__":
    unittest.main()
