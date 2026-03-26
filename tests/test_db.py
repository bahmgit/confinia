import unittest
from unittest.mock import patch

from confinia.db import (
    _aggregate_trade_bars,
    _summarize_trade_buckets,
    _trade_window_coverage,
    connect_read_only,
    fetch_macro_state,
    fetch_market_snapshot,
)


class TradeBucketAggregationTests(unittest.TestCase):
    def test_summarize_trade_buckets_preserves_price_and_volume_shape(self) -> None:
        rows = [
            {"bucket_ms": 1_000, "price_volume": 200.0, "total_qty": 2.0, "trades": 3, "vwap": 100.0},
            {"bucket_ms": 2_000, "price_volume": 505.0, "total_qty": 5.0, "trades": 4, "vwap": 101.0},
            {"bucket_ms": 3_000, "price_volume": 816.0, "total_qty": 8.0, "trades": 5, "vwap": 102.0},
        ]
        summary = _summarize_trade_buckets(rows, 1_500)
        self.assertEqual(summary["trades"], 9)
        self.assertEqual(summary["total_qty"], 13.0)
        self.assertEqual(summary["first_price"], 101.0)
        self.assertEqual(summary["last_price"], 102.0)
        self.assertEqual(summary["low_px"], 101.0)
        self.assertEqual(summary["high_px"], 102.0)
        self.assertAlmostEqual(summary["vwap"], (505.0 + 816.0) / 13.0)
        self.assertAlmostEqual(summary["return_bps"], ((102.0 / 101.0) - 1.0) * 10_000.0)
        self.assertIsNone(summary["buy_qty"])
        self.assertIsNone(summary["sell_qty"])

    def test_aggregate_trade_bars_rolls_minute_buckets_into_chart_buckets(self) -> None:
        rows = [
            {"bucket_ms": 60_000, "price_volume": 200.0, "total_qty": 2.0, "trades": 2, "vwap": 100.0},
            {"bucket_ms": 120_000, "price_volume": 505.0, "total_qty": 5.0, "trades": 5, "vwap": 101.0},
            {"bucket_ms": 1_020_000, "price_volume": 918.0, "total_qty": 9.0, "trades": 6, "vwap": 102.0},
        ]
        bars = _aggregate_trade_bars(rows, 900_000)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["bucket_ms"], 0)
        self.assertEqual(bars[0]["open_px"], 100.0)
        self.assertEqual(bars[0]["close_px"], 101.0)
        self.assertEqual(bars[0]["low_px"], 100.0)
        self.assertEqual(bars[0]["high_px"], 101.0)
        self.assertEqual(bars[0]["total_qty"], 7.0)
        self.assertEqual(bars[0]["trades"], 7)
        self.assertAlmostEqual(bars[0]["vwap"], (200.0 + 505.0) / 7.0)
        self.assertEqual(bars[1]["bucket_ms"], 900_000)
        self.assertEqual(bars[1]["open_px"], 102.0)
        self.assertEqual(bars[1]["close_px"], 102.0)

    def test_trade_window_coverage_requires_end_alignment(self) -> None:
        coverage = _trade_window_coverage(
            {
                "timeframe": "7d",
                "timeframe_window_ms": 7 * 86_400_000,
                "first_bucket_ms": 1_000,
                "last_bucket_ms": 4_000,
                "bucket_count": 10,
            },
            2_000,
            70_000,
        )
        self.assertTrue(coverage["start_complete"])
        self.assertFalse(coverage["end_complete"])
        self.assertFalse(coverage["history_complete"])
        self.assertEqual(coverage["end_lag_ms"], 6_000)
        self.assertLess(coverage["coverage_ratio"], 1.0)

    def test_fetch_market_snapshot_prefers_shortest_complete_retention_source(self) -> None:
        latest_trade = {
            "timestamp_ms": 200_000_000,
            "exchange": "position_backend",
            "symbol": "PRIMARY-USD",
            "price": 101.0,
            "quantity": 1.0,
            "side": "B",
            "is_taker": True,
            "received_timestamp": 200_000_001,
        }
        grouped_sources = [
            {
                "timeframe": "7d",
                "first_bucket_ms": 113_600_000,
                "last_bucket_ms": 199_980_000,
                "bucket_count": 8,
            },
            {
                "timeframe": "30d",
                "first_bucket_ms": 100_000_000,
                "last_bucket_ms": 199_920_000,
                "bucket_count": 32,
            },
        ]
        trade_rows_by_timeframe = {
            "7d": [
                {"bucket_ms": 199_680_000, "price_volume": 99.0, "total_qty": 1.0, "trades": 1, "updated_at_ms": 199_680_500},
                {"bucket_ms": 199_740_000, "price_volume": 200.0, "total_qty": 2.0, "trades": 2, "updated_at_ms": 199_740_500},
                {"bucket_ms": 199_800_000, "price_volume": 100.0, "total_qty": 1.0, "trades": 1, "updated_at_ms": 199_800_500},
                {"bucket_ms": 199_860_000, "price_volume": 202.0, "total_qty": 2.0, "trades": 2, "updated_at_ms": 199_860_500},
                {"bucket_ms": 199_920_000, "price_volume": 306.0, "total_qty": 3.0, "trades": 3, "updated_at_ms": 199_920_500},
                {"bucket_ms": 199_980_000, "price_volume": 412.0, "total_qty": 4.0, "trades": 4, "updated_at_ms": 199_980_500},
            ],
            "30d": [
                {"bucket_ms": 199_680_000, "price_volume": 98.0, "total_qty": 1.0, "trades": 1, "updated_at_ms": 199_680_500},
                {"bucket_ms": 199_740_000, "price_volume": 198.0, "total_qty": 2.0, "trades": 2, "updated_at_ms": 199_740_500},
                {"bucket_ms": 199_800_000, "price_volume": 99.0, "total_qty": 1.0, "trades": 1, "updated_at_ms": 199_800_500},
            ],
        }

        def fake_fetchone(_conn, sql, _params):
            normalized = " ".join(sql.split())
            if "from trades" in normalized:
                return latest_trade
            if "from orderbook_snapshots" in normalized:
                return {"timestamp_ms": 199_999_000, "spread_bps": 1.5}
            raise AssertionError(normalized)

        def fake_fetchall(_conn, sql, _params):
            normalized = " ".join(sql.split())
            if "from trade_buckets" in normalized and "group by timeframe" in normalized:
                return grouped_sources
            if "from trade_buckets" in normalized:
                timeframe = _params[2]
                return trade_rows_by_timeframe[timeframe]
            if "from spread_stats_state_history" in normalized:
                return []
            raise AssertionError(normalized)

        with patch("confinia.db._fetchone", side_effect=fake_fetchone), patch("confinia.db._fetchall", side_effect=fake_fetchall):
            snapshot = fetch_market_snapshot(object(), object(), "PRIMARY-USD", 200_000_000)

        self.assertEqual(snapshot["trade_bucket_source"]["timeframe"], "7d")
        five_minute_window = snapshot["windows"][0]
        self.assertEqual(five_minute_window["label"], "5m")
        self.assertEqual(five_minute_window["trade_stats"]["trades"], 12)
        self.assertTrue(five_minute_window["trade_coverage"]["end_complete"])
        self.assertTrue(five_minute_window["trade_coverage"]["history_complete"])
        one_day_window = snapshot["windows"][-1]
        self.assertEqual(one_day_window["label"], "24h")
        self.assertEqual(one_day_window["trade_stats"]["trades"], 13)
        self.assertTrue(one_day_window["trade_coverage"]["history_complete"])
        self.assertEqual(one_day_window["trade_coverage"]["available_start_ms"], 113_600_000)
        self.assertIn("microstructure_stats", five_minute_window)
        self.assertEqual(snapshot["microstructure_bar_source"], "indicator_spread_stats")


class MacroStateTests(unittest.TestCase):
    def test_connect_read_only_retries_transient_recovery_errors(self) -> None:
        class FakeOperationalError(Exception):
            pass

        calls = {"count": 0}

        class FakeConnection:
            autocommit = False

            def __init__(self) -> None:
                self.commands = []

            def execute(self, sql):
                self.commands.append(sql)

        def flaky_connect(*_args, **_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise FakeOperationalError(
                    "connection failed: connection to server at \"127.0.0.1\" failed: FATAL: the database system is not yet accepting connections"
                )
            return FakeConnection()

        with patch("confinia.db.resolve_env", return_value="postgresql://example"), patch(
            "confinia.db.psycopg.OperationalError",
            FakeOperationalError,
        ), patch("confinia.db.psycopg.connect", side_effect=flaky_connect), patch("confinia.db.time.sleep"):
            conn = connect_read_only("TEST_DSN")
        self.assertEqual(calls["count"], 2)
        self.assertTrue(conn.autocommit)
        self.assertIn("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY", conn.commands)

    def test_fetch_macro_state_treats_transient_series_errors_as_warnings_when_snapshot_is_fresh(self) -> None:
        rows = [
            {
                "source": "fred",
                "series_id": "CPIAUCSL",
                "observation_date": "2026-03-01",
                "realtime_start": "2026-03-01",
                "realtime_end": "2026-03-01",
                "value": 320.1,
                "value_text": "320.1",
                "last_seen_ms": 1_000_000,
                "last_success_poll_ms": 1_050_000,
                "last_change_seen_ms": 1_000_000,
                "last_error": "fred retryable http status=500",
                "consecutive_failures": 2,
            }
        ]
        with patch("confinia.db._fetchall", return_value=rows):
            state = fetch_macro_state(object(), now_ms=1_060_000, max_snapshot_age_ms=300_000)
        self.assertEqual(state["regime_status"], "observations")
        self.assertEqual(state["issues"], [])
        self.assertEqual(len(state["warnings"]), 1)
        self.assertIn("macro_series_error: fred:CPIAUCSL", state["warnings"][0])
        self.assertEqual(state["insights"][0]["status"], "warning")

    def test_fetch_macro_state_marks_stale_snapshot_as_issue(self) -> None:
        rows = [
            {
                "source": "fred",
                "series_id": "CPIAUCSL",
                "observation_date": "2026-03-01",
                "realtime_start": "2026-03-01",
                "realtime_end": "2026-03-01",
                "value": 320.1,
                "value_text": "320.1",
                "last_seen_ms": 1_000_000,
                "last_success_poll_ms": 1_050_000,
                "last_change_seen_ms": 1_000_000,
                "last_error": None,
                "consecutive_failures": 0,
            }
        ]
        with patch("confinia.db._fetchall", return_value=rows):
            state = fetch_macro_state(object(), now_ms=1_500_001, max_snapshot_age_ms=300_000)
        self.assertEqual(state["regime_status"], "degraded")
        self.assertEqual(
            state["issues"],
            ["macro_data_stale: snapshot_age_ms=450001 exceeds max_snapshot_age_ms=300000"],
        )

    def test_fetch_macro_state_retries_transient_lock_timeout(self) -> None:
        rows = [
            {
                "source": "fred",
                "series_id": "CPIAUCSL",
                "observation_date": "2026-03-01",
                "realtime_start": "2026-03-01",
                "realtime_end": "2026-03-01",
                "value": 320.1,
                "value_text": "320.1",
                "last_seen_ms": 1_000_000,
                "last_success_poll_ms": 1_050_000,
                "last_change_seen_ms": 1_000_000,
                "last_error": None,
                "consecutive_failures": 0,
            }
        ]

        class FakePsycopgError(Exception):
            pass

        calls = {"count": 0}

        def flaky_fetchall(_conn, _sql, _params):
            calls["count"] += 1
            if calls["count"] == 1:
                raise FakePsycopgError("canceling statement due to lock timeout")
            return rows

        with patch("confinia.db.psycopg.Error", FakePsycopgError), patch(
            "confinia.db._fetchall",
            side_effect=flaky_fetchall,
        ):
            state = fetch_macro_state(object(), now_ms=1_060_000, max_snapshot_age_ms=300_000)
        self.assertEqual(calls["count"], 2)
        self.assertEqual(state["issues"], [])


if __name__ == "__main__":
    unittest.main()
