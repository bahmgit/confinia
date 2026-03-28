import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from alpha_lab.features import _fetchall_with_timeout, _load_trade_bars, _macro_feature_frame_resilient, build_policy_input_set


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._show = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append(("cursor.execute", sql, params))
        self._show = str(sql).strip().lower().startswith("show statement_timeout")

    def fetchone(self):
        if self._show:
            return {"statement_timeout": self.conn.current_timeout}
        return None

    def fetchall(self):
        return self.conn.fetchall_rows


class _Conn:
    def __init__(self):
        self.calls = []
        self.current_timeout = "60000ms"
        self.fetchall_rows = []

    def cursor(self):
        return _Cursor(self)

    def execute(self, sql):
        self.calls.append(("conn.execute", sql))
        if "SET statement_timeout" in sql:
            value = str(sql).split("'")[1]
            self.current_timeout = value

    def close(self):
        self.calls.append(("conn.close",))


class _Config:
    def __init__(self):
        self.runtime = {
            "db_statement_timeout_ms": 60_000,
            "trade_bar_statement_timeout_ms": 240_000,
        }
        self.data = {
            "market_core_dsn": "postgresql://market",
            "market_indicator_dsn": "postgresql://indicator",
            "macro_dsn": "postgresql://macro",
            "options_dsn": "postgresql://options",
            "exchange": "position_backend",
            "symbol": "PRIMARY-USD",
            "macro_series_source": "fred",
        }
        self.event_bars = {"lookback_hours": 1, "bar_ms": 60_000}
        self.features = {"indicator_feature_blocks": [], "macro_series_ids": []}
        self.sequence_model = {"enabled": False}


class _Closable:
    def close(self):
        return None


class FeatureTimeoutTests(unittest.TestCase):
    def test_fetchall_with_timeout_retries_statement_timeout_once(self) -> None:
        conn = _Conn()

        class FakePsycopgError(Exception):
            pass

        calls = {"count": 0}

        def flaky_fetchall(_conn, _sql, _params):
            calls["count"] += 1
            if calls["count"] == 1:
                raise FakePsycopgError("canceling statement due to statement timeout")
            return [{"ok": True}]

        with patch("alpha_lab.features.psycopg.Error", FakePsycopgError), patch(
            "alpha_lab.features._fetchall",
            side_effect=flaky_fetchall,
        ), patch("alpha_lab.features.time.sleep"):
            rows = _fetchall_with_timeout(conn, "select 1", (), statement_timeout_ms=240_000)
        self.assertEqual(rows, [{"ok": True}])
        self.assertEqual(calls["count"], 2)
        self.assertIn(("conn.execute", "SET statement_timeout = '240000ms'"), conn.calls)
        self.assertIn(("conn.execute", "SET statement_timeout = '480000ms'"), conn.calls)

    def test_load_trade_bars_uses_temporary_statement_timeout(self) -> None:
        conn = _Conn()
        _load_trade_bars(
            conn,
            exchange="position_backend",
            symbol="PRIMARY-USD",
            start_ms=1,
            end_ms=2,
            bar_ms=60_000,
            statement_timeout_ms=240_000,
        )
        self.assertIn(("conn.execute", "SET statement_timeout = '240000ms'"), conn.calls)
        self.assertIn(("conn.execute", "SET statement_timeout = '60000ms'"), conn.calls)
        self.assertEqual(conn.current_timeout, "60000ms")

    def test_build_policy_input_set_passes_trade_bar_timeout(self) -> None:
        config = _Config()
        with (
            patch("alpha_lab.features.connect_read_only", side_effect=[_Closable(), _Closable(), _Closable(), _Closable()]),
            patch("alpha_lab.features._latest_trade_ms", return_value=1_700_000_000_000),
            patch("alpha_lab.features._load_trade_bars", return_value=[]) as load_trade_bars,
            patch("alpha_lab.features._load_touched_levels", return_value=[]),
            patch("alpha_lab.features._load_active_levels", return_value=[]),
            patch("alpha_lab.features._indicator_feature_frame", return_value=pd.DataFrame(columns=["timestamp_ms"])),
            patch("alpha_lab.features._options_feature_frame", return_value=pd.DataFrame(columns=["timestamp_ms"])),
            patch("alpha_lab.features._macro_feature_frame", return_value=pd.DataFrame(columns=["timestamp_ms"])),
        ):
            with self.assertRaisesRegex(RuntimeError, "no trade bars available"):
                build_policy_input_set(config=config, as_of_ms=None)
        self.assertEqual(load_trade_bars.call_args.kwargs["statement_timeout_ms"], 240_000)

    def test_macro_feature_frame_resilient_reconnects_on_transient_operational_error(self) -> None:
        class FakeOperationalError(Exception):
            pass

        first_conn = _Closable()
        retry_conn = _Conn()
        calls = {"count": 0}

        def flaky_macro_frame(conn, **_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise FakeOperationalError("consuming input failed: server closed the connection unexpectedly")
            self.assertIs(conn, retry_conn)
            return pd.DataFrame(columns=["timestamp_ms"])

        with patch("alpha_lab.features.psycopg.OperationalError", FakeOperationalError), patch(
            "alpha_lab.features._macro_feature_frame",
            side_effect=flaky_macro_frame,
        ), patch("alpha_lab.features.connect_read_only", return_value=retry_conn) as connect_read_only:
            frame = _macro_feature_frame_resilient(
                first_conn,
                dsn="postgresql://macro",
                statement_timeout_ms=60_000,
                source="fred",
                start_ms=0,
                end_ms=1,
                series_ids=["DGS10"],
            )
        self.assertTrue(frame.empty)
        connect_read_only.assert_called_once_with("postgresql://macro", statement_timeout_ms=60_000)

    def test_build_policy_input_set_supports_file_provider(self) -> None:
        class _FileConfig:
            def __init__(self, path: Path) -> None:
                self.data = {"provider": "file_policy_input", "policy_input_json_path": str(path)}

            def resolve_path(self, raw: str) -> Path:
                return Path(raw)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy_input.json"
            path.write_text(
                json.dumps(
                    {
                        "as_of_ms": 10,
                        "as_of_utc": "1970-01-01T00:00:00Z",
                        "current_price": 100.0,
                        "event_bars": [
                            {
                                "bucket_ms": 10,
                                "open_px": 100.0,
                                "high_px": 101.0,
                                "low_px": 99.0,
                                "close_px": 100.5,
                                "trades": 4,
                                "total_qty": 2.0,
                                "total_quote_qty": 200.0,
                                "signed_quote_flow": 50.0,
                                "taker_share": 0.5,
                            }
                        ],
                        "touched_levels": [],
                        "active_levels": [],
                        "feature_rows": [],
                        "current_feature_snapshot": {},
                        "data_quality_snapshot": {},
                        "issues": [],
                    }
                ),
                encoding="utf-8",
            )
            inputs = build_policy_input_set(config=_FileConfig(path), as_of_ms=10)
        self.assertEqual(inputs.as_of_ms, 10)
        self.assertEqual(len(inputs.event_bars), 1)
        self.assertEqual(inputs.current_price, 100.0)


if __name__ == "__main__":
    unittest.main()
