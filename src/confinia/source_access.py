from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping

from .db import (
    connect_read_only,
    fetch_indicator_state,
    fetch_macro_state,
    fetch_market_snapshot,
    fetch_options_surface_state,
    fetch_trade_bars,
)
from .providers import normalize_data_provider


def _resolve_path(root: Path, raw_path: str) -> Path:
    path = Path(str(raw_path).strip()).expanduser()
    if path.is_absolute():
        return path
    return (root / path).resolve()


def _load_json(root: Path, raw_path: str) -> Dict[str, Any]:
    payload = json.loads(_resolve_path(root, raw_path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"file-backed provider payload must be an object: {raw_path}")
    return payload


def source_connection(kind: str, section: Mapping[str, Any] | None):
    provider = normalize_data_provider(kind, section)
    if provider.startswith("postgres_"):
        return connect_read_only(dict(section or {}))
    return None


def _relation_overrides(*sections: Mapping[str, Any] | None) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for section in sections:
        overrides = (section or {}).get("relation_overrides") or {}
        if isinstance(overrides, Mapping):
            for key, value in overrides.items():
                if str(key).strip() and str(value).strip():
                    merged[str(key)] = str(value)
    return merged


def load_market_state(
    *,
    data_sources,
    market_conn,
    indicator_conn,
    symbol: str,
    now_ms: int,
    chart_start_ms: int | None = None,
    chart_bucket_ms: int | None = None,
) -> Dict[str, Any]:
    provider = normalize_data_provider("market_core", data_sources.market_core)
    if provider == "file_market":
        return _load_json(data_sources.root, str(data_sources.market_core.get("snapshot_json_path") or ""))
    relations = _relation_overrides(data_sources.market_core, data_sources.market_indicator)
    return fetch_market_snapshot(
        market_conn,
        indicator_conn,
        symbol,
        now_ms,
        chart_start_ms=chart_start_ms,
        chart_bucket_ms=chart_bucket_ms,
        relations=relations,
    )


def load_trade_bars(
    *,
    data_sources,
    indicator_conn,
    symbol: str,
    exchange: str | None,
    start_ms: int,
    bucket_ms: int,
    end_ms: int | None = None,
) -> list[Dict[str, Any]]:
    provider = normalize_data_provider("market_core", data_sources.market_core)
    if provider == "file_market":
        snapshot = _load_json(data_sources.root, str(data_sources.market_core.get("snapshot_json_path") or ""))
        rows = snapshot.get("trade_bars")
        return list(rows or [])
    relations = _relation_overrides(data_sources.market_core, data_sources.market_indicator)
    return fetch_trade_bars(
        indicator_conn,
        symbol,
        exchange,
        start_ms,
        bucket_ms,
        end_ms,
        relations=relations,
    )


def load_indicator_snapshot(
    *,
    data_sources,
    indicator_conn,
    symbol: str,
    exchange: str | None,
) -> Dict[str, Any]:
    provider = normalize_data_provider("market_indicator", data_sources.market_indicator)
    if provider == "file_indicator":
        return _load_json(data_sources.root, str(data_sources.market_indicator.get("snapshot_json_path") or ""))
    return fetch_indicator_state(
        indicator_conn,
        symbol,
        exchange,
        relations=_relation_overrides(data_sources.market_indicator),
    )


def load_macro_snapshot(
    *,
    data_sources,
    macro_conn,
    now_ms: int,
) -> Dict[str, Any]:
    provider = normalize_data_provider("macro", data_sources.macro)
    if provider == "file_macro":
        return _load_json(data_sources.root, str(data_sources.macro.get("snapshot_json_path") or ""))
    return fetch_macro_state(
        macro_conn,
        now_ms=now_ms,
        max_snapshot_age_ms=int(data_sources.macro.get("max_snapshot_age_ms", 0)),
        relations=_relation_overrides(data_sources.macro),
    )


def load_options_snapshot(
    *,
    data_sources,
    options_conn,
    now_ms: int,
) -> Dict[str, Any]:
    provider = normalize_data_provider("options", data_sources.options)
    if provider == "file_options":
        return _load_json(data_sources.root, str(data_sources.options.get("snapshot_json_path") or ""))
    relation_name = str(
        (data_sources.options.get("relation_overrides") or {}).get("options_surface_metrics")
        or data_sources.options.get("surface_context_relation")
        or "options_latest_surface_context"
    )
    return fetch_options_surface_state(
        options_conn,
        now_ms=now_ms,
        max_expiries=int(data_sources.options.get("max_expiries", 5)),
        max_snapshot_age_ms=int(data_sources.options.get("max_snapshot_age_ms", 300_000)),
        relation_name=relation_name,
    )

