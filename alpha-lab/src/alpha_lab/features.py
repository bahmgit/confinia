from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import json
import math
from pathlib import Path
import time
from typing import Any, Dict, Iterable, List, Mapping

import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import dict_row
from psycopg import sql

from .config import AlphaLabConfig, normalize_policy_input_provider
from .contracts import EventBar, PolicyInputSet, HOUR_MS, MINUTE_MS
from .sequence_model import append_sequence_features, load_sequence_model


def connect_read_only(dsn: str, *, statement_timeout_ms: int = 60_000) -> psycopg.Connection:
    last_error: Exception | None = None
    for attempt in range(6):
        try:
            conn = psycopg.connect(dsn, connect_timeout=3, row_factory=dict_row)
            conn.autocommit = True
            conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            conn.execute("SET TIME ZONE 'UTC'")
            conn.execute(f"SET statement_timeout = '{max(1, int(statement_timeout_ms))}ms'")
            conn.execute("SET lock_timeout = '3000ms'")
            return conn
        except psycopg.OperationalError as exc:
            last_error = exc
            message = str(exc).lower()
            transient = (
                "not yet accepting connections" in message
                or "consistent recovery state has not been yet reached" in message
                or "the database system is starting up" in message
            )
            if not transient or attempt == 5:
                raise
            time.sleep(2)
    raise RuntimeError(f"failed to open read-only connection: {last_error}")


def _is_statement_timeout_error(exc: Exception) -> bool:
    return "statement timeout" in str(exc).lower()


def _is_transient_operational_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return (
        "not yet accepting connections" in message
        or "consistent recovery state has not been yet reached" in message
        or "the database system is starting up" in message
        or "server closed the connection unexpectedly" in message
        or "consuming input failed" in message
    )


def _fetchall(conn: psycopg.Connection, sql: Any, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _relation_identifier(name: str) -> sql.Composed:
    parts = [part.strip() for part in str(name).split(".")]
    if not parts or any(not part for part in parts):
        raise ValueError(f"invalid relation name: {name!r}")
    return sql.SQL(".").join(sql.Identifier(part) for part in parts)


def _relation_name(overrides: Mapping[str, Any] | None, key: str, default: str) -> str:
    value = str((overrides or {}).get(key) or default).strip()
    if not value:
        raise ValueError(f"invalid relation name for {key}: {value!r}")
    _relation_identifier(value)
    return value


def _with_relations(query: str, overrides: Mapping[str, Any] | None, mapping: Mapping[str, str]) -> str:
    rendered = query
    for key, default in mapping.items():
        rendered = rendered.replace(default, _relation_name(overrides, key, default))
    return rendered


@contextmanager
def _temporary_statement_timeout(conn: psycopg.Connection, statement_timeout_ms: int | None):
    if statement_timeout_ms is None:
        yield
        return
    timeout_ms = max(1, int(statement_timeout_ms))
    previous_value = "60000ms"
    with conn.cursor() as cur:
        cur.execute("SHOW statement_timeout")
        row = cur.fetchone()
        if isinstance(row, dict):
            previous_value = str(row.get("statement_timeout") or previous_value)
        elif row:
            previous_value = str(row[0] or previous_value)
    conn.execute(f"SET statement_timeout = '{timeout_ms}ms'")
    try:
        yield
    finally:
        conn.execute(f"SET statement_timeout = '{previous_value}'")


def _fetchall_with_timeout(
    conn: psycopg.Connection,
    sql: str,
    params: tuple[Any, ...],
    *,
    statement_timeout_ms: int | None = None,
) -> list[dict[str, Any]]:
    timeout_ms = statement_timeout_ms
    for attempt in range(2):
        try:
            with _temporary_statement_timeout(conn, timeout_ms):
                return _fetchall(conn, sql, params)
        except psycopg.Error as exc:
            if timeout_ms is None or not _is_statement_timeout_error(exc) or attempt == 1:
                raise
            timeout_ms = max(int(timeout_ms) * 2, int(timeout_ms) + 60_000)
            time.sleep(1.0)
    return []


def _fetchone(conn: psycopg.Connection, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    rows = _fetchall(conn, sql, params)
    return rows[0] if rows else None


def _to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["timestamp_ms"])
    frame = pd.DataFrame(rows)
    if "timestamp_ms" not in frame.columns:
        return pd.DataFrame(columns=["timestamp_ms"])
    frame = frame.drop_duplicates(subset=["timestamp_ms"], keep="last").sort_values("timestamp_ms", kind="stable")
    return frame.reset_index(drop=True)


def _merge_frames(frames: Iterable[pd.DataFrame]) -> pd.DataFrame:
    merged = pd.DataFrame(columns=["timestamp_ms"])
    for frame in frames:
        if frame.empty:
            continue
        merged = frame if merged.empty else merged.merge(frame, on="timestamp_ms", how="outer")
    if merged.empty:
        return merged
    merged = merged.sort_values("timestamp_ms", kind="stable").reset_index(drop=True)
    return merged


def _asof_fill(index_ms: list[int], frame: pd.DataFrame) -> pd.DataFrame:
    if not index_ms:
        return pd.DataFrame(columns=["timestamp_ms"])
    base = pd.DataFrame({"timestamp_ms": index_ms})
    if frame.empty:
        return base
    merged = pd.merge_asof(
        base.sort_values("timestamp_ms"),
        frame.sort_values("timestamp_ms"),
        on="timestamp_ms",
        direction="backward",
    )
    return merged.ffill()


def _weighted_macro_impulse(frame: pd.DataFrame, macro_columns: list[str]) -> pd.Series:
    if not macro_columns:
        return pd.Series(0.0, index=frame.index, dtype="float64")
    sign_map = {
        "macro_dgs10": -1.0,
        "macro_t10y2y": 0.5,
        "macro_dtwexbgs": -1.0,
        "macro_vixcls": -1.0,
        "macro_nfci": -1.0,
        "macro_bamlh0a0hym2": -1.0,
    }
    weighted = pd.Series(0.0, index=frame.index, dtype="float64")
    total_weight = 0.0
    for column in macro_columns:
        level = frame[column].astype("float64")
        delta = level - level.shift(24 * 5)
        scale = delta.rolling(24 * 20, min_periods=24 * 5).std().replace(0.0, np.nan)
        zscore = delta.divide(scale).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-4.0, 4.0)
        weighted += float(sign_map.get(column, 0.0)) * zscore
        total_weight += abs(float(sign_map.get(column, 0.5)))
    if total_weight <= 0.0:
        return pd.Series(0.0, index=frame.index, dtype="float64")
    return (weighted / total_weight).clip(-4.0, 4.0)


def _series(frame: pd.DataFrame, column: str) -> pd.Series:
    if column in frame:
        return pd.to_numeric(frame[column], errors="coerce").astype("float64")
    return pd.Series(0.0, index=frame.index, dtype="float64")


def _latest_trade_ms(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    as_of_ms: int | None,
    relation_overrides: Mapping[str, Any] | None = None,
) -> int:
    if as_of_ms is None:
        row = _fetchone(
            conn,
            _with_relations(
                "select max(timestamp_ms) as timestamp_ms from trades where exchange = %s and symbol = %s",
                relation_overrides,
                {"trades": "trades"},
            ),
            (exchange, symbol),
        )
    else:
        row = _fetchone(
            conn,
            _with_relations(
                "select max(timestamp_ms) as timestamp_ms from trades where exchange = %s and symbol = %s and timestamp_ms <= %s",
                relation_overrides,
                {"trades": "trades"},
            ),
            (exchange, symbol, int(as_of_ms)),
        )
    if row is None or row.get("timestamp_ms") is None:
        raise RuntimeError("no trade data available for event-conditioned policy input")
    return int(row["timestamp_ms"])


def _load_trade_bars(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
    bar_ms: int,
    statement_timeout_ms: int | None = None,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[EventBar]:
    rows = _fetchall_with_timeout(
        conn,
        _with_relations(
            """
        with scoped as (
            select ((timestamp_ms / %s)::bigint * %s) as bucket_ms,
                   timestamp_ms,
                   trade_id,
                   price,
                   quantity,
                   quote_quantity,
                   case
                       when lower(side::text) in ('b', 'buy') then quote_quantity
                       when lower(side::text) in ('s', 'sell') then -quote_quantity
                       else 0.0
                   end as signed_quote_flow,
                   case when is_taker then 1.0 else 0.0 end as taker_flag
            from trades
            where exchange = %s
              and symbol = %s
              and timestamp_ms >= %s
              and timestamp_ms <= %s
        ),
        ranked as (
            select *,
                   row_number() over (partition by bucket_ms order by timestamp_ms asc, trade_id asc) as rn_open,
                   row_number() over (partition by bucket_ms order by timestamp_ms desc, trade_id desc) as rn_close
            from scoped
        )
        select bucket_ms,
               max(price) filter (where rn_open = 1) as open_px,
               max(price) filter (where rn_close = 1) as close_px,
               min(price) as low_px,
               max(price) as high_px,
               count(*)::bigint as trades,
               coalesce(sum(quantity), 0.0) as total_qty,
               coalesce(sum(quote_quantity), 0.0) as total_quote_qty,
               coalesce(sum(signed_quote_flow), 0.0) as signed_quote_flow,
               avg(taker_flag) as taker_share
        from ranked
        group by bucket_ms
        order by bucket_ms asc
        """,
            relation_overrides,
            {"trades": "trades"},
        ),
        (int(bar_ms), int(bar_ms), exchange, symbol, int(start_ms), int(end_ms)),
        statement_timeout_ms=statement_timeout_ms,
    )
    out: list[EventBar] = []
    for row in rows:
        if None in (row.get("open_px"), row.get("close_px"), row.get("high_px"), row.get("low_px")):
            continue
        out.append(
            EventBar(
                bucket_ms=int(row["bucket_ms"]),
                open_px=float(row["open_px"]),
                high_px=float(row["high_px"]),
                low_px=float(row["low_px"]),
                close_px=float(row["close_px"]),
                trades=int(row.get("trades") or 0),
                total_qty=float(row.get("total_qty") or 0.0),
                total_quote_qty=float(row.get("total_quote_qty") or 0.0),
                signed_quote_flow=float(row.get("signed_quote_flow") or 0.0),
                taker_share=None if row.get("taker_share") is None else float(row["taker_share"]),
            )
        )
    return out


def _load_touched_levels_live(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return _fetchall(
        conn,
        _with_relations(
            """
        select level_id,
               indicator_type,
               timeframe,
               exchange,
               computed_at_ms as version_timestamp_ms,
               price,
               status,
               naked,
               touched_at_ms,
               metadata
        from indicator_levels
        where symbol = %s
          and exchange = %s
          and touched_at_ms is not null
          and touched_at_ms >= %s
          and touched_at_ms <= %s
        order by touched_at_ms asc, computed_at_ms desc, level_id asc
        """,
            relation_overrides,
            {"indicator_levels": "indicator_levels"},
        ),
        (symbol, exchange, int(start_ms), int(end_ms)),
    )


def _load_touched_levels_history(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return _fetchall(
        conn,
        _with_relations(
            """
        select *
        from (
            select distinct on (level_id)
                   level_id,
                   indicator_type,
                   timeframe,
                   exchange,
                   version_timestamp_ms,
                   price,
                   status,
                   naked,
                   touched_at_ms,
                   metadata
            from indicator_levels_history
            where symbol = %s
              and exchange = %s
              and version_timestamp_ms >= %s
              and version_timestamp_ms <= %s
              and touched_at_ms is not null
            order by level_id asc, version_timestamp_ms desc, version_seq desc, id desc
        ) touched
        where touched_at_ms >= %s
          and touched_at_ms <= %s
        order by touched_at_ms asc, version_timestamp_ms desc, level_id asc
        """,
            relation_overrides,
            {"indicator_levels_history": "indicator_levels_history"},
        ),
        (symbol, exchange, int(start_ms), int(end_ms), int(start_ms), int(end_ms)),
    )


def _load_active_levels_live(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return _fetchall(
        conn,
        _with_relations(
            """
        select level_id,
               indicator_type,
               timeframe,
               exchange,
               computed_at_ms,
               price,
               status,
               naked,
               touched_at_ms,
               metadata
        from indicator_levels
        where symbol = %s
          and exchange = %s
          and naked = true
          and coalesce(status, 'live') = 'live'
        order by timeframe asc, indicator_type asc, price asc
        """,
            relation_overrides,
            {"indicator_levels": "indicator_levels"},
        ),
        (symbol, exchange),
    )


def _load_active_levels_asof(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    as_of_ms: int,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return _fetchall(
        conn,
        _with_relations(
            """
        select *
        from (
            select distinct on (level_id)
                   level_id,
                   indicator_type,
                   timeframe,
                   exchange,
                   version_timestamp_ms as computed_at_ms,
                   price,
                   status,
                   naked,
                   touched_at_ms,
                   metadata
            from indicator_levels_history
            where symbol = %s
              and exchange = %s
              and version_timestamp_ms <= %s
            order by level_id asc, version_timestamp_ms desc, version_seq desc, id desc
        ) latest
        where naked = true
          and coalesce(status, 'live') = 'live'
        order by timeframe asc, indicator_type asc, price asc
        """,
            relation_overrides,
            {"indicator_levels_history": "indicator_levels_history"},
        ),
        (symbol, exchange, int(as_of_ms)),
    )


def _load_touched_levels(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
    as_of_ms: int | None,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if as_of_ms is None:
        return _load_touched_levels_live(
            conn,
            exchange=exchange,
            symbol=symbol,
            start_ms=start_ms,
            end_ms=end_ms,
            relation_overrides=relation_overrides,
        )
    return _load_touched_levels_history(
        conn,
        exchange=exchange,
        symbol=symbol,
        start_ms=start_ms,
        end_ms=end_ms,
        relation_overrides=relation_overrides,
    )


def _load_active_levels(
    conn: psycopg.Connection,
    *,
    exchange: str,
    symbol: str,
    as_of_ms: int | None,
    relation_overrides: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if as_of_ms is None:
        return _load_active_levels_live(
            conn,
            exchange=exchange,
            symbol=symbol,
            relation_overrides=relation_overrides,
        )
    return _load_active_levels_asof(
        conn,
        exchange=exchange,
        symbol=symbol,
        as_of_ms=as_of_ms,
        relation_overrides=relation_overrides,
    )


def _indicator_feature_frame(
    conn: psycopg.Connection,
    *,
    symbol: str,
    start_ms: int,
    end_ms: int,
    bar_ms: int,
    feature_blocks: set[str],
    statement_timeout_ms: int | None = None,
    relation_overrides: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    def fetch_rows(query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        return _fetchall_with_timeout(
            conn,
            query,
            params,
            statement_timeout_ms=statement_timeout_ms,
        )

    def with_relations(query: str) -> str:
        return _with_relations(
            query,
            relation_overrides,
            {
                "micro_state_history": "micro_state_history",
                "realized_vol_state_history": "realized_vol_state_history",
                "return_zscore_state_history": "return_zscore_state_history",
                "spread_stats_state_history": "spread_stats_state_history",
                "ofi_state_history": "ofi_state_history",
                "queue_imbalance_state_history": "queue_imbalance_state_history",
                "depth_imbalance_state_history": "depth_imbalance_state_history",
                "hawkes_state_history": "hawkes_state_history",
                "resilience_state_history": "resilience_state_history",
                "base_imbalance_state_history": "base_imbalance_state_history",
                "trade_impact_state_history": "trade_impact_state_history",
                "depth_shape_state_history": "depth_shape_state_history",
            },
        )

    frames: list[pd.DataFrame] = []
    if "micro" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg(delta_1s) as micro_delta_1s,
                       avg(delta_5s) as micro_delta_5s,
                       avg(imbalance_1s) as micro_imbalance_1s,
                       avg(imbalance_5s) as micro_imbalance_5s
                from micro_state_history
                where symbol = %s
                  and micro_id = 'micro'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "realized_vol" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       max(case when realized_vol_id = 'realized_vol_1000ms' then rv end) as rv_1000ms,
                       max(case when realized_vol_id = 'realized_vol_5000ms' then rv end) as rv_5000ms,
                       max(case when realized_vol_id = 'realized_vol_60000ms' then rv end) as rv_60000ms
                from realized_vol_state_history
                where symbol = %s
                  and realized_vol_id in ('realized_vol_1000ms', 'realized_vol_5000ms', 'realized_vol_60000ms')
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "return_zscore" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       max(case when return_zscore_id = 'return_zscore_5000ms' then zscore end) as return_zscore_5000ms,
                       max(case when return_zscore_id = 'return_zscore_60000ms' then zscore end) as return_zscore_60000ms
                from return_zscore_state_history
                where symbol = %s
                  and return_zscore_id in ('return_zscore_5000ms', 'return_zscore_60000ms')
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "spread_stats" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg(last_spread_bps) as spread_last_bps,
                       avg(ema_spread_bps) as spread_ema_bps
                from spread_stats_state_history
                where symbol = %s
                  and spread_stats_id = 'spread_stats'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "ofi" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       max(case when ofi_id = 'ofi_100ms' then ofi_scaled end) as ofi_scaled_100ms,
                       max(case when ofi_id = 'ofi_500ms' then ofi_scaled end) as ofi_scaled_500ms,
                       max(case when ofi_id = 'ofi_1000ms' then ofi_scaled end) as ofi_scaled_1000ms,
                       max(case when ofi_id = 'ofi_1000ms' then zscore end) as ofi_zscore_1000ms
                from ofi_state_history
                where symbol = %s
                  and ofi_id in ('ofi_100ms', 'ofi_500ms', 'ofi_1000ms')
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "queue_imbalance" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg(qi_raw) as queue_imbalance_raw,
                       avg(qi_ewma) as queue_imbalance_ewma
                from queue_imbalance_state_history
                where symbol = %s
                  and queue_imbalance_id = 'queue_imbalance'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "depth_imbalance" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg((values ->> 'full')::double precision) as depth_imbalance_full,
                       avg((values -> 'levels' ->> '1')::double precision) as depth_imbalance_l1,
                       avg((values -> 'levels' ->> '5')::double precision) as depth_imbalance_l5,
                       avg((values -> 'levels' ->> '10')::double precision) as depth_imbalance_l10
                from depth_imbalance_state_history
                where symbol = %s
                  and depth_imbalance_id = 'depth_imbalance'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "hawkes" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       max(case when hawkes_id = 'hawkes_trades' then eta end) as hawkes_trades_eta,
                       max(case when hawkes_id = 'hawkes_quotes' then eta end) as hawkes_quotes_eta
                from hawkes_state_history
                where symbol = %s
                  and hawkes_id in ('hawkes_trades', 'hawkes_quotes')
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "resilience" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg((metrics -> 'market_recovery' ->> 'avg_recovery_ms')::double precision) as market_recovery_ms,
                       avg((metrics -> 'cancel_recovery' ->> 'avg_recovery_ms')::double precision) as cancel_recovery_ms,
                       avg((metrics ->> 'spread_widen_bps')::double precision) as resilience_spread_widen_bps
                from resilience_state_history
                where symbol = %s
                  and resilience_id = 'resilience'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "base_imbalance" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg(value) as base_imbalance_value
                from base_imbalance_state_history
                where symbol = %s
                  and base_imbalance_id = 'base_imbalance'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "trade_impact" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg((metrics -> 'impact_100000_h500' ->> 'avg_mid_change_bps')::double precision) as impact_100k_h500_bps,
                       avg((metrics -> 'impact_100000_h1000' ->> 'avg_mid_change_bps')::double precision) as impact_100k_h1000_bps
                from trade_impact_state_history
                where symbol = %s
                  and trade_impact_id = 'trade_impact'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    if "depth_shape" in feature_blocks:
        frames.append(_to_frame(fetch_rows(with_relations("""
                select ((snapshot_ms / %s)::bigint * %s) as timestamp_ms,
                       avg(slope_skew) as slope_skew,
                       avg(curvature_skew) as curvature_skew
                from depth_shape_state_history
                where symbol = %s
                  and depth_shape_id = 'depth_shape'
                  and snapshot_ms >= %s
                  and snapshot_ms <= %s
                group by 1
                order by 1 asc
                """), (int(bar_ms), int(bar_ms), symbol, int(start_ms), int(end_ms)))))
    return _merge_frames(frames)


def _options_feature_frame(
    conn: psycopg.Connection,
    *,
    start_ms: int,
    end_ms: int,
    relation_name: str = "options_surface_metrics",
) -> pd.DataFrame:
    relation = _relation_identifier(relation_name)
    rows = _fetchall(
        conn,
        sql.SQL(
            """
            select snapshot_ms,
                   tenor_days,
                   atm_iv,
                   risk_reversal_25d,
                   butterfly_25d,
                   forward_price,
                   spot_index_price
            from {}
            where snapshot_ms >= %s
              and snapshot_ms <= %s
            order by snapshot_ms asc, tenor_days asc
            """
        ).format(relation),
        (int(start_ms), int(end_ms)),
    )
    if not rows:
        return pd.DataFrame(columns=["timestamp_ms"])
    frame = pd.DataFrame(rows)
    reduced_rows: List[Dict[str, float | int | None]] = []
    for snapshot_ms, group in frame.groupby("snapshot_ms", sort=True):
        group = group.sort_values("tenor_days", kind="stable")
        near = group.iloc[0]
        target_7d = group.iloc[(group["tenor_days"] - 7.0).abs().argsort().iloc[0]]
        near_spot = near.get("spot_index_price")
        near_forward = near.get("forward_price")
        forward_basis = None
        if near_spot not in (None, 0) and near_forward is not None:
            forward_basis = ((float(near_forward) / float(near_spot)) - 1.0) * 10_000.0
        term_slope = None
        if pd.notna(near.get("atm_iv")) and pd.notna(target_7d.get("atm_iv")):
            term_slope = float(target_7d["atm_iv"]) - float(near["atm_iv"])
        reduced_rows.append(
            {
                "timestamp_ms": int(snapshot_ms),
                "near_atm_iv": None if pd.isna(near.get("atm_iv")) else float(near["atm_iv"]),
                "near_rr_25d": None if pd.isna(near.get("risk_reversal_25d")) else float(near["risk_reversal_25d"]),
                "near_bfly_25d": None if pd.isna(near.get("butterfly_25d")) else float(near["butterfly_25d"]),
                "near_forward_basis_bps": forward_basis,
                "term_slope_1d_7d": term_slope,
            }
        )
    return _to_frame(reduced_rows)


def _macro_feature_frame(
    conn: psycopg.Connection,
    *,
    source: str,
    start_ms: int,
    end_ms: int,
    series_ids: list[str],
    relation_overrides: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    start_date = datetime.fromtimestamp(start_ms / 1000.0, tz=timezone.utc).date().isoformat()
    end_date = datetime.fromtimestamp(end_ms / 1000.0, tz=timezone.utc).date().isoformat()
    frame = pd.DataFrame(columns=["timestamp_ms"])
    for series_id in series_ids:
        rows = _fetchall(
            conn,
            _with_relations(
                """
            select observation_date, realtime_start, value
            from macro_observations
            where source = %s
              and series_id = %s
              and observation_date >= %s::date
              and observation_date <= %s::date
              and realtime_start <= %s::date
            order by observation_date asc, realtime_start asc
            """,
                relation_overrides,
                {"macro_observations": "macro_observations"},
            ),
            (source, series_id, start_date, end_date, end_date),
        )
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["observation_date"], keep="last")
        df["timestamp_ms"] = (
            pd.to_datetime(df["observation_date"], utc=True).astype("int64") // 1_000_000
        ).astype("int64")
        df[f"macro_{series_id.lower()}"] = pd.to_numeric(df["value"], errors="coerce")
        df = df[["timestamp_ms", f"macro_{series_id.lower()}"]]
        frame = df if frame.empty else frame.merge(df, on="timestamp_ms", how="outer")
    return _to_frame(frame.to_dict("records")) if not frame.empty else frame


def _macro_feature_frame_resilient(
    conn: psycopg.Connection,
    *,
    dsn: str,
    statement_timeout_ms: int,
    source: str,
    start_ms: int,
    end_ms: int,
    series_ids: list[str],
    relation_overrides: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    try:
        return _macro_feature_frame(
            conn,
            source=source,
            start_ms=start_ms,
            end_ms=end_ms,
            series_ids=series_ids,
            relation_overrides=relation_overrides,
        )
    except psycopg.OperationalError as exc:
        if not _is_transient_operational_error(exc):
            raise
        retry_conn = connect_read_only(dsn, statement_timeout_ms=statement_timeout_ms)
        try:
            return _macro_feature_frame(
                retry_conn,
                source=source,
                start_ms=start_ms,
                end_ms=end_ms,
                series_ids=series_ids,
                relation_overrides=relation_overrides,
            )
        finally:
            retry_conn.close()


def _derive_feature_scores(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    raw_covariates = [column for column in frame.columns if column not in {"timestamp_ms"}]
    missing_fraction = frame[raw_covariates].isna().mean(axis=1).fillna(1.0) if raw_covariates else pd.Series(0.0, index=frame.index)
    for column in raw_covariates:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.sort_values("timestamp_ms", kind="stable").ffill()
    for column in raw_covariates:
        frame[column] = frame[column].fillna(0.0)
    flow_signal = (
        _series(frame, "ofi_scaled_1000ms")
        + _series(frame, "queue_imbalance_ewma")
        + _series(frame, "depth_imbalance_full")
        + (_series(frame, "signed_quote_flow") / _series(frame, "total_quote_qty").replace(0.0, np.nan).fillna(1.0))
    ) / 4.0
    frame["flow_context_score"] = np.tanh(flow_signal.clip(-6.0, 6.0))
    vol_signal = (
        _series(frame, "rv_60000ms") * 100.0
        + (_series(frame, "spread_ema_bps") / 10.0)
        + _series(frame, "return_zscore_60000ms").abs()
    ) / 3.0
    frame["vol_stress_score"] = np.tanh(vol_signal.clip(-6.0, 6.0))
    options_signal = (
        (_series(frame, "near_atm_iv") * 2.0)
        + (_series(frame, "near_forward_basis_bps") / 100.0)
        + (-_series(frame, "near_rr_25d") * 8.0)
    ) / 3.0
    frame["options_context_score"] = np.tanh(options_signal.clip(-6.0, 6.0))
    macro_columns = [column for column in frame.columns if column.startswith("macro_")]
    frame["macro_context_score"] = np.tanh(_weighted_macro_impulse(frame, macro_columns))
    frame["data_confidence_score"] = (1.0 - missing_fraction).clip(0.0, 1.0)
    return frame


@lru_cache(maxsize=4)
def _load_sequence_model_cached(model_path: str, modified_ns: int):
    del modified_ns
    return load_sequence_model(Path(model_path))


def _policy_input_from_payload(payload: dict[str, Any], *, requested_as_of_ms: int | None = None) -> PolicyInputSet:
    if requested_as_of_ms is not None and int(payload.get("as_of_ms") or 0) != int(requested_as_of_ms):
        raise RuntimeError(
            f"file policy input as_of_ms mismatch: requested={int(requested_as_of_ms)} payload={int(payload.get('as_of_ms') or 0)}"
        )
    try:
        event_bars = [EventBar(**dict(item)) for item in list(payload.get("event_bars") or [])]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"invalid file policy input event bars: {exc}") from exc
    return PolicyInputSet(
        as_of_ms=int(payload["as_of_ms"]),
        as_of_utc=str(payload["as_of_utc"]),
        current_price=None if payload.get("current_price") is None else float(payload.get("current_price")),
        event_bars=event_bars,
        touched_levels=[dict(item) for item in list(payload.get("touched_levels") or [])],
        active_levels=[dict(item) for item in list(payload.get("active_levels") or [])],
        feature_rows=[dict(item) for item in list(payload.get("feature_rows") or [])],
        current_feature_snapshot=dict(payload.get("current_feature_snapshot") or {}),
        data_quality_snapshot=dict(payload.get("data_quality_snapshot") or {}),
        issues=[str(item) for item in list(payload.get("issues") or [])],
    )


def _build_policy_input_set_file(
    *,
    config: AlphaLabConfig,
    as_of_ms: int | None = None,
) -> PolicyInputSet:
    path = config.resolve_path(str(config.data["policy_input_json_path"]))
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"file policy input payload must be an object: {path}")
    return _policy_input_from_payload(payload, requested_as_of_ms=as_of_ms)


def _build_policy_input_set_postgres(
    *,
    config: AlphaLabConfig,
    as_of_ms: int | None = None,
) -> PolicyInputSet:
    relation_overrides = dict(config.data.get("relation_overrides") or {})
    db_statement_timeout_ms = int(config.runtime.get("db_statement_timeout_ms", 60_000))
    trade_bar_statement_timeout_ms = int(
        config.runtime.get("trade_bar_statement_timeout_ms", max(db_statement_timeout_ms, 240_000))
    )
    market_conn = connect_read_only(str(config.data["market_core_dsn"]), statement_timeout_ms=db_statement_timeout_ms)
    indicator_conn = connect_read_only(str(config.data["market_indicator_dsn"]), statement_timeout_ms=db_statement_timeout_ms)
    macro_conn = connect_read_only(str(config.data["macro_dsn"]), statement_timeout_ms=db_statement_timeout_ms)
    options_conn = connect_read_only(str(config.data["options_dsn"]), statement_timeout_ms=db_statement_timeout_ms)
    issues: list[str] = []
    try:
        exchange = str(config.data.get("exchange", "position_backend"))
        symbol = str(config.data.get("symbol", "PRIMARY-USD"))
        effective_as_of_ms = _latest_trade_ms(
            market_conn,
            exchange=exchange,
            symbol=symbol,
            as_of_ms=as_of_ms,
            relation_overrides=relation_overrides,
        )
        lookback_hours = int(config.event_bars.get("lookback_hours", 720))
        bar_ms = int(config.event_bars.get("bar_ms", MINUTE_MS))
        history_as_of_ms = (
            None
            if as_of_ms is None or abs(int(effective_as_of_ms) - int(as_of_ms)) <= max(int(bar_ms), 5 * MINUTE_MS)
            else int(as_of_ms)
        )
        context_feature_blocks = {
            str(item).strip()
            for item in config.features.get(
                "context_feature_blocks",
                [
                    "micro",
                    "realized_vol",
                    "return_zscore",
                    "spread_stats",
                    "ofi",
                    "queue_imbalance",
                    "base_imbalance",
                ],
            )
            if str(item).strip()
        }
        start_ms = effective_as_of_ms - (lookback_hours * HOUR_MS) - (4 * HOUR_MS)
        bars = _load_trade_bars(
            market_conn,
            exchange=exchange,
            symbol=symbol,
            start_ms=start_ms,
            end_ms=effective_as_of_ms,
            bar_ms=bar_ms,
            statement_timeout_ms=trade_bar_statement_timeout_ms,
            relation_overrides=relation_overrides,
        )
        if not bars:
            raise RuntimeError("no trade bars available for policy input")
        touched_levels = _load_touched_levels(
            indicator_conn,
            exchange=exchange,
            symbol=symbol,
            start_ms=start_ms,
            end_ms=effective_as_of_ms,
            as_of_ms=history_as_of_ms,
            relation_overrides=relation_overrides,
        )
        active_levels = _load_active_levels(
            indicator_conn,
            exchange=exchange,
            symbol=symbol,
            as_of_ms=history_as_of_ms,
            relation_overrides=relation_overrides,
        )
        if not touched_levels:
            issues.append("no_touched_levels_in_lookback")
        if not active_levels:
            issues.append("no_active_naked_levels")
        bar_index = [row.bucket_ms for row in bars]
        base_frame = pd.DataFrame(
            {
                "timestamp_ms": bar_index,
                "signed_quote_flow": [row.signed_quote_flow for row in bars],
                "total_quote_qty": [row.total_quote_qty for row in bars],
                "taker_share": [row.taker_share for row in bars],
                "close_px": [row.close_px for row in bars],
            }
        )
        indicator_features = _indicator_feature_frame(
            indicator_conn,
            symbol=symbol,
            start_ms=start_ms,
            end_ms=effective_as_of_ms,
            bar_ms=bar_ms,
            feature_blocks=context_feature_blocks,
            statement_timeout_ms=db_statement_timeout_ms,
            relation_overrides=relation_overrides,
        )
        options_features = _options_feature_frame(
            options_conn,
            start_ms=start_ms,
            end_ms=effective_as_of_ms,
            relation_name=_relation_name(
                relation_overrides,
                "options_surface_metrics",
                str(config.data.get("options_surface_metrics_relation") or "options_surface_metrics"),
            ),
        )
        macro_features = _macro_feature_frame_resilient(
            macro_conn,
            dsn=str(config.data["macro_dsn"]),
            statement_timeout_ms=db_statement_timeout_ms,
            source=str(config.data.get("macro_series_source", "fred")),
            start_ms=start_ms,
            end_ms=effective_as_of_ms,
            series_ids=[str(item) for item in config.features.get("macro_series_ids", [])],
            relation_overrides=relation_overrides,
        )
        feature_frame = _merge_frames([base_frame, indicator_features, options_features, macro_features])
        feature_frame = _asof_fill(bar_index, feature_frame)
        feature_frame = _derive_feature_scores(feature_frame)
        sequence_metadata: Dict[str, float | int | str | None] = {}
        sequence_cfg = dict(config.sequence_model)
        if bool(sequence_cfg.get("enabled", False)):
            model_path = config.resolve_path(str(sequence_cfg["model_path"]))
            if not model_path.exists():
                raise RuntimeError(f"sequence model enabled but missing model artifact: {model_path}")
            model_artifact = _load_sequence_model_cached(str(model_path), model_path.stat().st_mtime_ns)
            feature_frame, sequence_metadata = append_sequence_features(feature_frame, model_artifact, sequence_cfg)
        current_feature_snapshot: Dict[str, float | str | None] = {}
        if not feature_frame.empty:
            latest = feature_frame.iloc[-1].to_dict()
            for key, value in latest.items():
                if key == "timestamp_ms":
                    continue
                if value is None or (isinstance(value, float) and math.isnan(value)):
                    current_feature_snapshot[key] = None
                elif isinstance(value, (float, int, np.floating, np.integer)):
                    current_feature_snapshot[key] = float(value)
                else:
                    current_feature_snapshot[key] = str(value)
        data_quality_snapshot = {
            "bar_count": len(bars),
            "touched_level_count": len(touched_levels),
            "active_level_count": len(active_levels),
            "current_price": float(bars[-1].close_px),
            "feature_row_count": int(len(feature_frame)),
            "data_confidence_score": current_feature_snapshot.get("data_confidence_score"),
            **sequence_metadata,
        }
        return PolicyInputSet(
            as_of_ms=effective_as_of_ms,
            as_of_utc=datetime.fromtimestamp(effective_as_of_ms / 1000.0, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
            current_price=float(bars[-1].close_px),
            event_bars=bars,
            touched_levels=touched_levels,
            active_levels=active_levels,
            feature_rows=feature_frame.to_dict("records"),
            current_feature_snapshot=current_feature_snapshot,
            data_quality_snapshot=data_quality_snapshot,
            issues=issues,
        )
    finally:
        options_conn.close()
        macro_conn.close()
        indicator_conn.close()
        market_conn.close()


def build_policy_input_set(
    *,
    config: AlphaLabConfig,
    as_of_ms: int | None = None,
) -> PolicyInputSet:
    provider = normalize_policy_input_provider(dict(config.data))
    if provider == "file_policy_input":
        return _build_policy_input_set_file(config=config, as_of_ms=as_of_ms)
    return _build_policy_input_set_postgres(config=config, as_of_ms=as_of_ms)
