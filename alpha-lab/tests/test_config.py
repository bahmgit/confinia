from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from alpha_lab.config import load_config


class ConfigTests(unittest.TestCase):
    def test_load_config_expands_env_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / "config"
            config_dir.mkdir(parents=True)
            path = config_dir / "alpha_lab.toml"
            path.write_text(
                """
[runtime]
runtime_root = "${TEST_RUNTIME_ROOT}"

[output]
health_path = "var/health/test.json"
horizons_hours = [4]

[polling]
poll_sec = 60

[data]
market_core_dsn = "${TEST_DSN}"
market_indicator_dsn = "${TEST_DSN}"
macro_dsn = "${TEST_DSN}"
options_dsn = "${TEST_DSN}"
target_source = "coinbase"
target_market = "spot"
target_symbol = "PRIMARY-USD"
target_interval = "1h"
indicator_symbol = "PRIMARY-USD"

[model]
repo_id = "x"
revision = "main"
context_hours = 24
max_context_hours = 32
max_horizon_hours = 4
xreg_mode = "xreg + timesfm"
xreg_ridge = 0.1
torch_compile = false

[features]
macro_series_ids = []

[evaluation]
metrics_window_runs = 32
                """.strip(),
                encoding="utf-8",
            )
            os.environ["TEST_RUNTIME_ROOT"] = "/tmp/test-alpha-lab"
            os.environ["TEST_DSN"] = "postgresql://example"
            config = load_config(path)
            self.assertEqual(config.runtime["runtime_root"], "/tmp/test-alpha-lab")
            self.assertEqual(config.data["market_core_dsn"], "postgresql://example")
            self.assertEqual(config.evaluation["search_budget_trial_threshold"], 250)
            self.assertEqual(config.predicate_search["max_single_predicates_per_base"], 16)


if __name__ == "__main__":
    unittest.main()
