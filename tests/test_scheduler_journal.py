from pathlib import Path
import tempfile
import unittest
from typing import List, Optional

from confinia.packet import evaluate_triggers
from confinia.scheduler_journal import capture_scheduler_events
from confinia.storage import Storage


def _packet(*, price: float, focus: Optional[List[dict]] = None, alpha_as_of_ms: int = 1000) -> dict:
    return {
        "market_regime_pack": {"latest_trade": {"price": price, "timestamp_ms": 1000}},
        "flow_microstructure_pack": {"latest_orderbook": {"spread_bps": 1.0, "bid_depth_5": 100.0, "ask_depth_5": 90.0, "timestamp_ms": 1000}},
        "options_surface_pack": {"snapshot_ms": 1000, "expiries": [{"atm_iv_avg": 45.0, "put_minus_call_iv": 2.0}]},
        "macro_pack": {"macro_db": {"snapshot_ms": 1000, "regime_status": "neutral", "regime_score": 0.1}},
        "position_awareness_pack": {"aggregate": {"position_state_hash": "pos-1", "completeness_state": "decision_safe", "decision_safe": True}},
        "indicator_pack": {"state": [{"component": "engine", "stream": "primary", "last_timestamp_ms": 1000}], "levels": [{"level_id": "lvl-1", "price": price}]},
        "alpha_lab_pack": {"as_of_ms": alpha_as_of_ms, "focus": focus or []},
        "freshness_and_lineage": {"packet_timestamp_ms": 1000},
    }


class SchedulerJournalTests(unittest.TestCase):
    def test_capture_scheduler_events_emits_material_and_review_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            supervisor_cfg = {
                "wake_price_change_bps": 35.0,
                "wake_atm_iv_change": 1.0,
                "wake_skew_change": 0.5,
                "wake_spread_change_bps": 0.75,
                "review_sleep_sec": 900,
                "active_sleep_sec": 1800,
            }
            first = capture_scheduler_events(
                storage=storage,
                packet=_packet(price=70000.0),
                due_hypotheses=0,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_000,
            )
            self.assertEqual(first, [])
            second = capture_scheduler_events(
                storage=storage,
                packet=_packet(price=70400.0),
                due_hypotheses=2,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_000,
            )
            event_types = {row["event_type"] for row in second}
            self.assertIn("price_move", event_types)
            self.assertIn("hypothesis_review_due", event_types)
            decision = evaluate_triggers(
                journal_events=second,
                active_hypotheses=1,
                supervisor_cfg=supervisor_cfg,
            )
            self.assertTrue(decision.run_full_cycle)
            self.assertEqual(decision.classification, "wake")
            storage.close()

    def test_capture_scheduler_events_rearms_event_focus_without_registry_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            supervisor_cfg = {
                "wake_price_change_bps": 35.0,
                "wake_atm_iv_change": 1.0,
                "wake_skew_change": 0.5,
                "wake_spread_change_bps": 0.75,
                "wake_event_rearm_sec": 900,
                "review_sleep_sec": 900,
                "active_sleep_sec": 1800,
            }
            focus = [
                {
                    "attention_key": "event-1",
                    "candidate_id": "cand-1",
                    "level_id": "lvl-1",
                    "trigger_state": "trigger",
                    "significance_band": "monitor",
                }
            ]
            first = capture_scheduler_events(
                storage=storage,
                packet=_packet(price=70000.0, focus=focus, alpha_as_of_ms=1_000),
                due_hypotheses=0,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_000,
            )
            self.assertEqual(first, [])
            second = capture_scheduler_events(
                storage=storage,
                packet=_packet(price=70000.0, focus=focus, alpha_as_of_ms=901_000),
                due_hypotheses=0,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_001,
            )
            event_types = [row["event_type"] for row in second]
            self.assertIn("event_trigger", event_types)
            storage.close()

    def test_capture_scheduler_events_ignores_macro_timestamp_only_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            supervisor_cfg = {
                "wake_price_change_bps": 35.0,
                "wake_atm_iv_change": 1.0,
                "wake_skew_change": 0.5,
                "wake_spread_change_bps": 0.75,
                "review_sleep_sec": 900,
                "active_sleep_sec": 1800,
            }
            first_packet = _packet(price=70000.0)
            second_packet = _packet(price=70000.0)
            second_packet["macro_pack"]["macro_db"]["snapshot_ms"] = 2000
            first = capture_scheduler_events(
                storage=storage,
                packet=first_packet,
                due_hypotheses=0,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_000,
            )
            self.assertEqual(first, [])
            second = capture_scheduler_events(
                storage=storage,
                packet=second_packet,
                due_hypotheses=0,
                due_docket_items=0,
                due_cases=0,
                supervisor_cfg=supervisor_cfg,
                now_epoch_sec=1_001,
            )
            event_types = {row["event_type"] for row in second}
            self.assertNotIn("macro_update", event_types)
            storage.close()


if __name__ == "__main__":
    unittest.main()
