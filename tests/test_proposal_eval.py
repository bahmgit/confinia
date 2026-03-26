from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from confinia.proposal_eval import HOUR_MS, reconcile_proposal_ledger
from confinia.storage import Storage


class _DummyConn:
    def close(self) -> None:
        return None


class ProposalEvalTests(unittest.TestCase):
    def test_reconcile_records_and_settles_directional_proposal(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run_eval"
            run_dir.mkdir(parents=True)
            storage = Storage(root / "state.sqlite")
            program = SimpleNamespace(
                proposal_evaluation={
                    "enabled": True,
                    "price_source": "coinbase_spot",
                    "price_market": "spot",
                    "price_symbol": "PRIMARY-USD",
                    "price_interval": "1h",
                    "horizons_hours": [4],
                    "confidence_buckets": [0.35, 0.5, 0.65, 0.8],
                    "max_open_proposals": 32,
                }
            )
            data_sources = SimpleNamespace(macro={"enabled": True, "dsn_env": "MACRO_TEST_DSN"})
            initial_packet = {
                "market_regime_pack": {"latest_trade": {"price": 71_000.0}},
                "freshness_and_lineage": {"packet_timestamp_ms": 100 * HOUR_MS},
            }
            later_packet = {
                "freshness_and_lineage": {"packet_timestamp_ms": 106 * HOUR_MS},
            }
            chief_output = {
                "ranked_proposals": [
                    {
                        "action": "buy",
                        "venue": "primary_options",
                        "expression": "call spread",
                        "thesis": "Acceptance and macro alignment favor upside continuation.",
                        "why_now": "Cross-context alignment improved materially.",
                        "trigger": "Acceptance above the weekly pivot.",
                        "invalidation": "Fail back below the pivot.",
                        "position_interaction": "flat",
                        "max_loss_expression": "defined-risk only",
                        "confidence": 0.74,
                        "novelty_score": 0.61,
                        "numeric_evidence_state": "supported",
                        "numeric_evidence_summary": "Forecast and experiment packs are aligned.",
                        "missing_context_warnings": [],
                        "hypothesis_key": "hypo-1",
                    }
                ]
            }
            candles = [
                {
                    "open_time_ms": (101 + idx) * HOUR_MS - HOUR_MS,
                    "close_time_ms": (101 + idx) * HOUR_MS,
                    "open": 71_000.0 + (idx * 25.0),
                    "high": 71_100.0 + (idx * 40.0),
                    "low": 70_920.0 + (idx * 10.0),
                    "close": 71_080.0 + (idx * 45.0),
                }
                for idx in range(6)
            ]
            with patch("confinia.proposal_eval.connect_read_only", return_value=_DummyConn()), patch(
                "confinia.proposal_eval._fetch_candles",
                return_value=candles,
            ):
                first_manifest = reconcile_proposal_ledger(
                    storage=storage,
                    program=program,
                    data_sources=data_sources,
                    run_id="run_eval",
                    run_dir=run_dir,
                    packet=initial_packet,
                    final_chief_output=chief_output,
                    artifact_manifest={"proposal_artifacts": [{"rank": 1, "report_path": "proposal.json"}]},
                    case_manifests=[{"case_key": "domain::market_regime", "linked_hypotheses": ["hypo-1"], "case_output": {}}],
                )
                self.assertEqual(len(first_manifest["recorded_proposal_keys"]), 1)
                second_manifest = reconcile_proposal_ledger(
                    storage=storage,
                    program=program,
                    data_sources=data_sources,
                    run_id="run_eval",
                    run_dir=run_dir,
                    packet=later_packet,
                    final_chief_output={"ranked_proposals": []},
                    artifact_manifest={"proposal_artifacts": []},
                    case_manifests=[],
                )
            proposal_key = first_manifest["recorded_proposal_keys"][0]
            proposal = storage.load_proposal(proposal_key)
            self.assertIsNotNone(proposal)
            assert proposal is not None
            self.assertEqual(proposal["latest_outcome_status"], "settled")
            outcomes = storage.load_proposal_outcomes(proposal_key)
            self.assertEqual(len(outcomes), 1)
            self.assertEqual(outcomes[0]["status"], "settled")
            self.assertTrue(outcomes[0]["hit"])
            self.assertEqual(second_manifest["scorecard"]["settled_outcome_count"], 1)
            self.assertEqual(second_manifest["scorecard"]["by_horizon"][0]["horizon_hours"], 4)
            storage.close()


if __name__ == "__main__":
    unittest.main()
