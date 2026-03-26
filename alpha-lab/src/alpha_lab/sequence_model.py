from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, Dict, Iterable

import numpy as np
import pandas as pd

from .util import atomic_write_json, canonical_json, load_json, sha256_text, stable_key, utc_timestamp


_SEQUENCE_HEAD_SPECS = (
    ("seq_future_flow_context_score", "flow_context_score"),
    ("seq_future_vol_stress_score", "vol_stress_score"),
    ("seq_future_options_context_score", "options_context_score"),
    ("seq_future_macro_context_score", "macro_context_score"),
)


@dataclass(frozen=True)
class SequenceModelArtifact:
    payload: Dict[str, Any]

    @property
    def model_signature(self) -> str:
        return str(self.payload.get("model_signature") or "")

    @property
    def input_columns(self) -> list[str]:
        return [str(item) for item in list(self.payload.get("input_columns") or []) if str(item).strip()]

    @property
    def output_columns(self) -> list[str]:
        return [str(item) for item in list(self.payload.get("output_columns") or []) if str(item).strip()]


def _sigmoid(value: np.ndarray) -> np.ndarray:
    clipped = np.clip(value, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _safe_float(value: Any, *, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, *, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _numeric_columns(frame: pd.DataFrame, *, excluded: Iterable[str]) -> list[str]:
    excluded_set = {str(item).strip() for item in excluded if str(item).strip()}
    columns: list[str] = []
    for column in frame.columns:
        if column == "timestamp_ms" or column in excluded_set or str(column).startswith("seq_"):
            continue
        if pd.api.types.is_numeric_dtype(frame[column]):
            columns.append(str(column))
    return columns


def _future_mean(values: np.ndarray, horizon: int) -> np.ndarray:
    out = np.full(len(values), np.nan, dtype=np.float64)
    if horizon <= 0:
        return out
    for idx in range(len(values)):
        end = min(len(values), idx + 1 + horizon)
        if end <= idx + 1:
            continue
        out[idx] = float(np.mean(values[idx + 1 : end]))
    return out


def _future_range_stress(close_px: np.ndarray, horizon: int, *, scale_bps: float) -> np.ndarray:
    out = np.full(len(close_px), np.nan, dtype=np.float64)
    scale = max(1.0, float(scale_bps))
    if horizon <= 0:
        return out
    for idx in range(len(close_px)):
        base = float(close_px[idx])
        end = min(len(close_px), idx + 1 + horizon)
        if base <= 0.0 or end <= idx + 1:
            continue
        future = close_px[idx + 1 : end]
        max_abs_bps = float(np.max(np.abs((future / base) - 1.0)) * 10_000.0)
        out[idx] = math.tanh(max_abs_bps / scale)
    return out


def _target_frame(frame: pd.DataFrame, cfg: Dict[str, Any]) -> pd.DataFrame:
    target_cfg = dict(cfg.get("targets") or {})
    out = pd.DataFrame(index=frame.index)
    for head_name, source_column in _SEQUENCE_HEAD_SPECS:
        horizon = _safe_int(target_cfg.get(f"{head_name}_horizon_bars"), default=60)
        if source_column not in frame:
            out[head_name] = np.nan
            continue
        values = pd.to_numeric(frame[source_column], errors="coerce").fillna(0.0).astype("float64").to_numpy()
        out[head_name] = _future_mean(values, horizon)
    range_horizon = _safe_int(target_cfg.get("seq_future_range_context_score_horizon_bars"), default=60)
    range_scale = _safe_float(target_cfg.get("seq_future_range_context_score_scale_bps"), default=35.0)
    if "close_px" in frame:
        close_px = pd.to_numeric(frame["close_px"], errors="coerce").ffill().bfill().astype("float64").to_numpy()
        out["seq_future_range_context_score"] = _future_range_stress(close_px, range_horizon, scale_bps=range_scale)
    else:
        out["seq_future_range_context_score"] = np.nan
    for column in out.columns:
        out[column] = pd.to_numeric(out[column], errors="coerce").clip(-1.0, 1.0)
    return out


def _sample_indices(start: int, stop: int, *, max_samples: int, min_stride: int) -> np.ndarray:
    if stop <= start:
        return np.array([], dtype=np.int64)
    indices = np.arange(start, stop, max(1, int(min_stride)), dtype=np.int64)
    if len(indices) <= max_samples:
        return indices
    positions = np.linspace(0, len(indices) - 1, max_samples, dtype=np.int64)
    return indices[positions]


def _build_training_windows(frame: pd.DataFrame, cfg: Dict[str, Any]) -> tuple[np.ndarray, np.ndarray, list[str], list[str]]:
    clean = frame.copy()
    clean = clean.sort_values("timestamp_ms", kind="stable").reset_index(drop=True)
    target_frame = _target_frame(clean, cfg)
    excluded = list(cfg.get("excluded_input_columns") or ["close_px"])
    input_columns = _numeric_columns(clean, excluded=excluded)
    output_columns = [str(column) for column in list(target_frame.columns) if str(column).strip()]
    if not input_columns or not output_columns:
        raise RuntimeError("sequence model requires numeric input and output columns")
    context_bars = max(8, _safe_int(cfg.get("context_bars"), default=64))
    max_samples = max(128, _safe_int(cfg.get("max_training_samples"), default=4096))
    min_stride = max(1, _safe_int(cfg.get("sample_step_bars"), default=5))
    target_values = target_frame[output_columns].to_numpy(dtype=np.float64)
    input_values = clean[input_columns].to_numpy(dtype=np.float64)
    valid_limit = len(clean)
    horizon_buffer = 1
    for column in output_columns:
        first_nan = np.where(~np.isfinite(target_frame[column].to_numpy(dtype=np.float64)))[0]
        if len(first_nan):
            valid_limit = min(valid_limit, int(first_nan[0]))
    start = context_bars - 1
    stop = max(start, valid_limit - horizon_buffer)
    sample_indices = _sample_indices(start, stop, max_samples=max_samples, min_stride=min_stride)
    windows: list[np.ndarray] = []
    targets: list[np.ndarray] = []
    for end_idx in sample_indices:
        y = target_values[end_idx]
        if not np.isfinite(y).all():
            continue
        start_idx = end_idx - context_bars + 1
        x = input_values[start_idx : end_idx + 1]
        if x.shape[0] != context_bars or not np.isfinite(x).all():
            continue
        windows.append(x.astype(np.float32))
        targets.append(y.astype(np.float32))
    if len(windows) < 128:
        raise RuntimeError(f"insufficient sequence training samples: {len(windows)}")
    return np.stack(windows), np.stack(targets), input_columns, output_columns


def _normalize_inputs(x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mean = x.mean(axis=(0, 1), keepdims=True)
    std = x.std(axis=(0, 1), keepdims=True)
    std = np.where(std < 1e-6, 1.0, std)
    normalized = (x - mean) / std
    return normalized.astype(np.float32), mean.reshape(-1).astype(np.float32), std.reshape(-1).astype(np.float32)


def _forward(
    x: np.ndarray,
    *,
    logit_decay: np.ndarray,
    w_in: np.ndarray,
    b_in: np.ndarray,
    w_out: np.ndarray,
    b_out: np.ndarray,
) -> tuple[np.ndarray, Dict[str, np.ndarray]]:
    batch, steps, _ = x.shape
    hidden = np.zeros((batch, w_in.shape[0]), dtype=np.float32)
    decay = _sigmoid(logit_decay).astype(np.float32)
    cached_hidden_prev = np.zeros((steps, batch, w_in.shape[0]), dtype=np.float32)
    cached_c = np.zeros((steps, batch, w_in.shape[0]), dtype=np.float32)
    for step in range(steps):
        cached_hidden_prev[step] = hidden
        c = np.tanh((x[:, step, :] @ w_in.T) + b_in)
        cached_c[step] = c
        hidden = (decay * hidden) + ((1.0 - decay) * c)
    logits = (hidden @ w_out.T) + b_out
    y = np.tanh(logits)
    return y, {
        "x": x,
        "hidden": hidden,
        "hidden_prev": cached_hidden_prev,
        "c": cached_c,
        "decay": decay,
        "logits": logits,
    }


def _loss_and_grads(
    y_true: np.ndarray,
    *,
    logit_decay: np.ndarray,
    w_in: np.ndarray,
    b_in: np.ndarray,
    w_out: np.ndarray,
    b_out: np.ndarray,
    cache: Dict[str, np.ndarray],
) -> tuple[float, Dict[str, np.ndarray]]:
    y_pred = np.tanh(cache["logits"])
    error = y_pred - y_true
    loss = float(np.mean(error * error))
    batch = max(1, y_true.shape[0])
    out_dim = max(1, y_true.shape[1])
    d_logits = (2.0 * error * (1.0 - (y_pred * y_pred))) / float(batch * out_dim)
    grad_w_out = d_logits.T @ cache["hidden"]
    grad_b_out = d_logits.sum(axis=0)
    dh = d_logits @ w_out
    grad_w_in = np.zeros_like(w_in)
    grad_b_in = np.zeros_like(b_in)
    grad_logit_decay = np.zeros_like(logit_decay)
    decay = cache["decay"]
    for step in range(cache["x"].shape[1] - 1, -1, -1):
        hidden_prev = cache["hidden_prev"][step]
        c = cache["c"][step]
        grad_logit_decay += (dh * (hidden_prev - c)).sum(axis=0)
        dc = dh * (1.0 - decay)
        dh = dh * decay
        d_pre = dc * (1.0 - (c * c))
        grad_w_in += d_pre.T @ cache["x"][:, step, :]
        grad_b_in += d_pre.sum(axis=0)
    decay_grad_factor = decay * (1.0 - decay)
    grad_logit_decay *= decay_grad_factor
    return loss, {
        "logit_decay": grad_logit_decay.astype(np.float32),
        "w_in": grad_w_in.astype(np.float32),
        "b_in": grad_b_in.astype(np.float32),
        "w_out": grad_w_out.astype(np.float32),
        "b_out": grad_b_out.astype(np.float32),
    }


def _clip_gradients(grads: Dict[str, np.ndarray], *, max_norm: float) -> None:
    total_norm_sq = 0.0
    for value in grads.values():
        total_norm_sq += float(np.sum(value * value))
    total_norm = math.sqrt(max(total_norm_sq, 0.0))
    if total_norm <= 0.0 or total_norm <= max_norm:
        return
    scale = max_norm / total_norm
    for key in list(grads.keys()):
        grads[key] = grads[key] * np.float32(scale)


def _r2_score(y_true: np.ndarray, y_pred: np.ndarray) -> list[float]:
    scores: list[float] = []
    for column in range(y_true.shape[1]):
        true = y_true[:, column]
        pred = y_pred[:, column]
        baseline = true.mean()
        denom = float(np.sum((true - baseline) ** 2))
        if denom <= 1e-8:
            scores.append(0.0)
            continue
        numer = float(np.sum((true - pred) ** 2))
        scores.append(1.0 - (numer / denom))
    return scores


def _adam_update(
    params: Dict[str, np.ndarray],
    grads: Dict[str, np.ndarray],
    moments_1: Dict[str, np.ndarray],
    moments_2: Dict[str, np.ndarray],
    *,
    step: int,
    learning_rate: float,
    weight_decay: float,
) -> None:
    beta1 = 0.9
    beta2 = 0.999
    eps = 1e-8
    for key, param in params.items():
        grad = grads[key]
        if weight_decay > 0.0 and key in {"w_in", "w_out"}:
            grad = grad + (weight_decay * param)
        moments_1[key] = (beta1 * moments_1[key]) + ((1.0 - beta1) * grad)
        moments_2[key] = (beta2 * moments_2[key]) + ((1.0 - beta2) * (grad * grad))
        m_hat = moments_1[key] / (1.0 - (beta1**step))
        v_hat = moments_2[key] / (1.0 - (beta2**step))
        param -= np.float32(learning_rate) * m_hat / (np.sqrt(v_hat) + eps)


def train_sequence_model_from_frame(frame: pd.DataFrame, cfg: Dict[str, Any], *, as_of_ms: int | None = None) -> Dict[str, Any]:
    windows, targets, input_columns, output_columns = _build_training_windows(frame, cfg)
    x_all, input_mean, input_std = _normalize_inputs(windows)
    y_all = targets.astype(np.float32)
    validation_fraction = min(0.4, max(0.1, _safe_float(cfg.get("validation_fraction"), default=0.2)))
    split_index = max(64, int(len(x_all) * (1.0 - validation_fraction)))
    if split_index >= len(x_all):
        split_index = len(x_all) - 32
    x_train = x_all[:split_index]
    y_train = y_all[:split_index]
    x_val = x_all[split_index:]
    y_val = y_all[split_index:]
    input_dim = x_all.shape[2]
    hidden_size = max(4, _safe_int(cfg.get("hidden_size"), default=16))
    rng = np.random.default_rng(_safe_int(cfg.get("seed"), default=7))
    params = {
        "logit_decay": np.full((hidden_size,), np.float32(0.5), dtype=np.float32),
        "w_in": rng.normal(0.0, 0.12, size=(hidden_size, input_dim)).astype(np.float32),
        "b_in": np.zeros((hidden_size,), dtype=np.float32),
        "w_out": rng.normal(0.0, 0.10, size=(y_all.shape[1], hidden_size)).astype(np.float32),
        "b_out": np.zeros((y_all.shape[1],), dtype=np.float32),
    }
    moments_1 = {key: np.zeros_like(value) for key, value in params.items()}
    moments_2 = {key: np.zeros_like(value) for key, value in params.items()}
    epochs = max(8, _safe_int(cfg.get("epochs"), default=36))
    batch_size = max(16, min(len(x_train), _safe_int(cfg.get("batch_size"), default=64)))
    learning_rate = _safe_float(cfg.get("learning_rate"), default=0.03)
    weight_decay = _safe_float(cfg.get("weight_decay"), default=1e-4)
    gradient_clip_norm = _safe_float(cfg.get("gradient_clip_norm"), default=5.0)
    step = 0
    best_state = {key: value.copy() for key, value in params.items()}
    best_val_loss = math.inf
    for epoch in range(epochs):
        permutation = rng.permutation(len(x_train))
        x_train_epoch = x_train[permutation]
        y_train_epoch = y_train[permutation]
        for offset in range(0, len(x_train_epoch), batch_size):
            batch_x = x_train_epoch[offset : offset + batch_size]
            batch_y = y_train_epoch[offset : offset + batch_size]
            step += 1
            y_pred, cache = _forward(batch_x, **params)
            _, grads = _loss_and_grads(batch_y, cache=cache, **params)
            _clip_gradients(grads, max_norm=gradient_clip_norm)
            _adam_update(
                params,
                grads,
                moments_1,
                moments_2,
                step=step,
                learning_rate=learning_rate,
                weight_decay=weight_decay,
            )
        val_pred, val_cache = _forward(x_val, **params)
        val_loss, _ = _loss_and_grads(y_val, cache=val_cache, **params)
        if val_loss < best_val_loss:
            best_val_loss = val_loss
            best_state = {key: value.copy() for key, value in params.items()}
        if epoch >= 8 and val_loss > (best_val_loss * 1.08):
            break
    params = best_state
    train_pred, train_cache = _forward(x_train, **params)
    train_loss, _ = _loss_and_grads(y_train, cache=train_cache, **params)
    val_pred, val_cache = _forward(x_val, **params)
    val_loss, _ = _loss_and_grads(y_val, cache=val_cache, **params)
    train_r2 = _r2_score(y_train, train_pred)
    val_r2 = _r2_score(y_val, val_pred)
    mean_val_r2 = float(np.mean(val_r2)) if val_r2 else 0.0
    artifact_payload = {
        "artifact_type": "alpha_lab.sequence_state_model.v1",
        "generated_at_utc": utc_timestamp(),
        "model_id": stable_key("sequence-state", as_of_ms or "unknown", len(input_columns), len(output_columns)),
        "input_columns": input_columns,
        "output_columns": output_columns,
        "normalization": {
            "input_mean": [float(item) for item in input_mean.tolist()],
            "input_std": [float(item) for item in input_std.tolist()],
        },
        "parameters": {
            "logit_decay": [float(item) for item in params["logit_decay"].tolist()],
            "w_in": [[float(item) for item in row] for row in params["w_in"].tolist()],
            "b_in": [float(item) for item in params["b_in"].tolist()],
            "w_out": [[float(item) for item in row] for row in params["w_out"].tolist()],
            "b_out": [float(item) for item in params["b_out"].tolist()],
        },
        "training": {
            "context_bars": max(8, _safe_int(cfg.get("context_bars"), default=64)),
            "sample_count": int(len(x_all)),
            "train_count": int(len(x_train)),
            "validation_count": int(len(x_val)),
            "epochs_completed": int(epochs),
            "mean_validation_r2": mean_val_r2,
            "train_loss": float(train_loss),
            "validation_loss": float(val_loss),
            "train_r2_by_head": {name: float(score) for name, score in zip(output_columns, train_r2, strict=False)},
            "validation_r2_by_head": {name: float(score) for name, score in zip(output_columns, val_r2, strict=False)},
        },
        "sequence_config": {
            "context_bars": max(8, _safe_int(cfg.get("context_bars"), default=64)),
            "hidden_size": hidden_size,
            "excluded_input_columns": list(cfg.get("excluded_input_columns") or []),
            "targets": dict(cfg.get("targets") or {}),
        },
    }
    artifact_payload["model_signature"] = sha256_text(canonical_json(artifact_payload))
    return artifact_payload


def save_sequence_model(path: Path, payload: Dict[str, Any]) -> None:
    atomic_write_json(path, payload)


def load_sequence_model(path: Path) -> SequenceModelArtifact:
    return SequenceModelArtifact(load_json(path))


def append_sequence_features(frame: pd.DataFrame, artifact: SequenceModelArtifact, cfg: Dict[str, Any]) -> tuple[pd.DataFrame, Dict[str, Any]]:
    if frame.empty:
        return frame, {
            "sequence_model_enabled": True,
            "sequence_model_model_id": artifact.payload.get("model_id"),
            "sequence_model_signature": artifact.model_signature,
            "sequence_model_confidence_score": 0.0,
        }
    output = frame.copy()
    input_columns = artifact.input_columns
    missing_columns = [column for column in input_columns if column not in output.columns]
    for column in missing_columns:
        output[column] = 0.0
    x = output[input_columns].apply(pd.to_numeric, errors="coerce").fillna(0.0).to_numpy(dtype=np.float32)
    mean = np.asarray(list((artifact.payload.get("normalization") or {}).get("input_mean") or []), dtype=np.float32)
    std = np.asarray(list((artifact.payload.get("normalization") or {}).get("input_std") or []), dtype=np.float32)
    if len(mean) != len(input_columns) or len(std) != len(input_columns):
        raise RuntimeError("sequence model normalization does not match live inputs")
    normalized = (x - mean.reshape(1, -1)) / std.reshape(1, -1)
    context_bars = max(8, _safe_int((artifact.payload.get("sequence_config") or {}).get("context_bars"), default=64))
    params = artifact.payload.get("parameters") or {}
    logit_decay = np.asarray(list(params.get("logit_decay") or []), dtype=np.float32)
    w_in = np.asarray(list(params.get("w_in") or []), dtype=np.float32)
    b_in = np.asarray(list(params.get("b_in") or []), dtype=np.float32)
    w_out = np.asarray(list(params.get("w_out") or []), dtype=np.float32)
    b_out = np.asarray(list(params.get("b_out") or []), dtype=np.float32)
    if w_in.ndim != 2 or w_out.ndim != 2 or len(logit_decay) != w_in.shape[0]:
        raise RuntimeError("sequence model parameters are malformed")
    outputs = np.full((len(output), len(artifact.output_columns)), np.nan, dtype=np.float32)
    confidence = np.zeros((len(output),), dtype=np.float32)
    confidence_soft_cap = max(0.5, _safe_float((cfg.get("inference") or {}).get("confidence_soft_cap"), default=3.0))
    validation_r2 = float(((artifact.payload.get("training") or {}).get("mean_validation_r2")) or 0.0)
    base_confidence = max(0.15, min(1.0, 0.5 + (0.5 * max(0.0, validation_r2))))
    decay = _sigmoid(logit_decay).astype(np.float32)
    hidden = np.zeros((w_in.shape[0],), dtype=np.float32)
    warmup_counter = 0
    for idx in range(len(output)):
        current = normalized[idx]
        c = np.tanh((current @ w_in.T) + b_in)
        hidden = (decay * hidden) + ((1.0 - decay) * c)
        outputs[idx] = np.tanh((hidden @ w_out.T) + b_out)
        novelty = float(np.mean(np.abs(current)))
        confidence[idx] = float(base_confidence * math.exp(-max(0.0, novelty) / confidence_soft_cap))
        warmup_counter += 1
        if warmup_counter < context_bars:
            confidence[idx] *= float(warmup_counter / context_bars)
    for column_index, column_name in enumerate(artifact.output_columns):
        output[column_name] = outputs[:, column_index]
    output["seq_model_confidence_score"] = confidence.clip(0.0, 1.0)
    metadata = {
        "sequence_model_enabled": True,
        "sequence_model_model_id": artifact.payload.get("model_id"),
        "sequence_model_signature": artifact.model_signature,
        "sequence_model_confidence_score": float(output["seq_model_confidence_score"].iloc[-1]),
        "sequence_model_mean_validation_r2": float(((artifact.payload.get("training") or {}).get("mean_validation_r2")) or 0.0),
    }
    return output, metadata
