import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from alpha_lab.sequence_model import append_sequence_features, load_sequence_model, save_sequence_model, train_sequence_model_from_frame


def _frame(rows: int = 320) -> pd.DataFrame:
    index = np.arange(rows, dtype=np.float64)
    flow = np.tanh(np.sin(index / 11.0) + (0.15 * np.cos(index / 5.0)))
    vol = np.tanh(0.4 + (0.35 * np.sin(index / 17.0)))
    options = np.tanh(0.3 * np.cos(index / 23.0))
    macro = np.tanh(0.2 * np.sin(index / 41.0))
    return pd.DataFrame(
        {
            "timestamp_ms": (1_700_000_000_000 + (index * 60_000)).astype(np.int64),
            "signed_quote_flow": flow * 1000.0,
            "total_quote_qty": np.full(rows, 10_000.0),
            "taker_share": 0.45 + (0.10 * np.sin(index / 7.0)),
            "return_zscore_5000ms": flow,
            "spread_ema_bps": 3.0 + (3.0 * vol),
            "near_rr_25d": -0.05 + (0.04 * options),
            "near_forward_basis_bps": 5.0 + (20.0 * macro),
            "near_atm_iv": 0.55 + (0.10 * vol),
            "flow_context_score": flow,
            "vol_stress_score": vol,
            "options_context_score": options,
            "macro_context_score": macro,
            "close_px": 70_000.0 * np.exp(np.cumsum(flow * 0.0001)),
            "data_confidence_score": np.full(rows, 0.98),
        }
    )


def _cfg() -> dict:
    return {
        "enabled": True,
        "context_bars": 32,
        "hidden_size": 12,
        "max_training_samples": 256,
        "sample_step_bars": 2,
        "epochs": 20,
        "learning_rate": 0.03,
        "weight_decay": 0.0001,
        "batch_size": 32,
        "validation_fraction": 0.2,
        "gradient_clip_norm": 5.0,
        "seed": 7,
        "excluded_input_columns": ["close_px"],
        "targets": {
            "seq_future_flow_context_score_horizon_bars": 12,
            "seq_future_vol_stress_score_horizon_bars": 20,
            "seq_future_options_context_score_horizon_bars": 24,
            "seq_future_macro_context_score_horizon_bars": 30,
            "seq_future_range_context_score_horizon_bars": 16,
            "seq_future_range_context_score_scale_bps": 25.0,
        },
        "inference": {"confidence_soft_cap": 3.0},
    }


class SequenceModelTests(unittest.TestCase):
    def test_train_and_apply_sequence_model(self) -> None:
        frame = _frame()
        artifact = train_sequence_model_from_frame(frame, _cfg(), as_of_ms=1_700_000_000_000)
        self.assertEqual(artifact["artifact_type"], "alpha_lab.sequence_state_model.v1")
        self.assertTrue(artifact["model_signature"])
        self.assertGreaterEqual(float((artifact.get("training") or {}).get("sample_count") or 0), 128)
        sequence_frame, metadata = append_sequence_features(frame, load_sequence_model_payload(artifact), _cfg())
        self.assertIn("seq_future_flow_context_score", sequence_frame.columns)
        self.assertIn("seq_future_range_context_score", sequence_frame.columns)
        self.assertIn("seq_model_confidence_score", sequence_frame.columns)
        self.assertTrue(metadata["sequence_model_signature"])
        self.assertGreaterEqual(float(metadata["sequence_model_confidence_score"]), 0.0)

    def test_save_and_load_sequence_model(self) -> None:
        frame = _frame()
        artifact = train_sequence_model_from_frame(frame, _cfg(), as_of_ms=1_700_000_000_000)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sequence_state_model.json"
            save_sequence_model(path, artifact)
            loaded = load_sequence_model(path)
            self.assertEqual(loaded.model_signature, artifact["model_signature"])
            self.assertEqual(loaded.input_columns, artifact["input_columns"])


def load_sequence_model_payload(payload: dict):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "model.json"
        save_sequence_model(path, payload)
        return load_sequence_model(path)


if __name__ == "__main__":
    unittest.main()
