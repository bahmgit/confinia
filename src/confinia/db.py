from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import statistics
import time
from typing import Any, Dict, List, Mapping

import psycopg
from psycopg.rows import dict_row
from psycopg import sql

from .secret_store import resolve_secret_ref
from .util import resolve_env


_TIMEFRAME_PATTERN = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$", re.IGNORECASE)
_TIMEFRAME_UNIT_MS = {
    "s": 1_000,
    "m": 60_000,
    "h": 3_600_000,
    "d": 86_400_000,
    "w": 7 * 86_400_000,
}

_MAX_MICROSTRUCTURE_SUMMARY_WINDOW_MS = 14_400_000
_MAX_SPREAD_BAR_LOOKBACK_MS = 86_400_000
_RELATION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")


def resolve_dsn(source: str | Dict[str, Any]) -> str:
    if isinstance(source, dict):
        secret_ref = str(source.get("dsn_secret_ref") or "").strip()
        if secret_ref:
            value = resolve_secret_ref(secret_ref, required=True)
            if value:
                return value
        env_name = str(source.get("dsn_env") or "").strip()
        return str(resolve_env(env_name, required=True) or "")
    return str(resolve_env(source, required=True) or "")


def connect_read_only(source: str | Dict[str, Any]) -> psycopg.Connection:
    dsn = resolve_dsn(source)
    last_error: Exception | None = None
    for attempt in range(6):
        try:
            conn = psycopg.connect(dsn, connect_timeout=3, row_factory=dict_row)
            conn.autocommit = True
            conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            conn.execute("SET TIME ZONE 'UTC'")
            conn.execute("SET statement_timeout = '5000ms'")
            conn.execute("SET lock_timeout = '2000ms'")
            conn.execute("SET idle_in_transaction_session_timeout = '3s'")
            return conn
        except psycopg.OperationalError as exc:
            last_error = exc
            message = str(exc).lower()
            transient = (
                "not yet accepting connections" in message
                or "consistent recovery state has not been yet reached" in message
                or "the database system is starting up" in message
                or "server closed the connection unexpectedly" in message
            )
            if not transient or attempt == 5:
                raise
            time.sleep(2)
    raise RuntimeError(f"failed to open read-only connection: {last_error}")


def _fetchone(conn: psycopg.Connection, sql: Any, params: tuple[Any, ...]) -> Dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return row


def _fetchall(conn: psycopg.Connection, sql: Any, params: tuple[Any, ...]) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _fetchall_with_statement_timeout(
    conn: psycopg.Connection,
    sql: Any,
    params: tuple[Any, ...],
    *,
    statement_timeout_ms: int | None = None,
) -> List[Dict[str, Any]]:
    timeout_ms = int(statement_timeout_ms or 0)
    if timeout_ms <= 0 or not hasattr(conn, "transaction"):
        return _fetchall(conn, sql, params)
    with conn.transaction():
        conn.execute(f"SET LOCAL statement_timeout = '{timeout_ms}ms'")
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def _fetchall_retry_lock_timeout(
    conn: psycopg.Connection,
    sql: str,
    params: tuple[Any, ...],
    *,
    attempts: int = 3,
    backoff_seconds: float = 0.15,
) -> List[Dict[str, Any]]:
    last_error: Exception | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            return _fetchall(conn, sql, params)
        except psycopg.Error as exc:
            last_error = exc
            if "lock timeout" not in str(exc).lower() or attempt + 1 >= max(1, int(attempts)):
                raise
            time.sleep(backoff_seconds * (attempt + 1))
    if last_error is not None:
        raise last_error
    return []


def _trade_where(exchange: str | None) -> str:
    return "where exchange = %s and symbol = %s" if exchange else "where symbol = %s"


def _trade_params(exchange: str | None, symbol: str) -> tuple[Any, ...]:
    return (exchange, symbol) if exchange else (symbol,)


def _return_summary(prices: List[float]) -> Dict[str, Any]:
    if len(prices) < 2:
        return {
            "return_bps_mean": None,
            "return_bps_stddev": None,
            "latest_return_bps": None,
            "latest_return_zscore": None,
            "realized_vol_bps": None,
            "sample_count": 0,
        }
    returns_bps = [((current / previous) - 1.0) * 10_000.0 for previous, current in zip(prices, prices[1:]) if previous]
    if not returns_bps:
        return {
            "return_bps_mean": None,
            "return_bps_stddev": None,
            "latest_return_bps": None,
            "latest_return_zscore": None,
            "realized_vol_bps": None,
            "sample_count": 0,
        }
    mean_value = statistics.mean(returns_bps)
    stddev_value = statistics.pstdev(returns_bps) if len(returns_bps) > 1 else 0.0
    latest_return = returns_bps[-1]
    latest_zscore = None if stddev_value == 0.0 else (latest_return - mean_value) / stddev_value
    return {
        "return_bps_mean": mean_value,
        "return_bps_stddev": stddev_value,
        "latest_return_bps": latest_return,
        "latest_return_zscore": latest_zscore,
        "realized_vol_bps": stddev_value,
        "sample_count": len(returns_bps),
    }


def _empty_microstructure_summary() -> Dict[str, Any]:
    return {
        "snapshots": 0,
        "avg_spread_bps": 0.0,
        "max_spread_bps": None,
        "min_spread_bps": None,
    }


def _summarize_microstructure_bars(rows: List[Dict[str, Any]], start_ms: int) -> Dict[str, Any]:
    relevant = [row for row in rows if int(row.get("bucket_ms") or 0) >= int(start_ms)]
    if not relevant:
        return _empty_microstructure_summary()
    total_samples = sum(int(row.get("samples") or 0) for row in relevant)
    if total_samples <= 0:
        return _empty_microstructure_summary()
    weighted = lambda key: sum(float(row.get(key) or 0.0) * int(row.get("samples") or 0) for row in relevant) / total_samples
    max_candidates = [float(row["max_spread_bps"]) for row in relevant if row.get("max_spread_bps") is not None]
    min_candidates = [float(row["min_spread_bps"]) for row in relevant if row.get("min_spread_bps") is not None]
    return {
        "snapshots": total_samples,
        "avg_spread_bps": weighted("avg_spread_bps"),
        "max_spread_bps": max(max_candidates) if max_candidates else None,
        "min_spread_bps": min(min_candidates) if min_candidates else None,
    }


def _timeframe_duration_ms(raw: str | None) -> int | None:
    if not raw:
        return None
    match = _TIMEFRAME_PATTERN.fullmatch(str(raw).strip())
    if not match:
        return None
    return int(match.group(1)) * _TIMEFRAME_UNIT_MS[match.group(2).lower()]


def _fetch_trade_bucket_sources(
    conn: psycopg.Connection,
    symbol: str,
    exchange: str,
    *,
    relation_name: str = "trade_buckets",
) -> List[Dict[str, Any]]:
    rows = _fetchall(
        conn,
        f"""
        select timeframe,
               min(minute_start_ms) as first_bucket_ms,
               max(minute_start_ms) as last_bucket_ms,
               count(*)::bigint as bucket_count
        from {relation_name}
        where symbol = %s
          and exchange = %s
        group by timeframe
        order by timeframe asc
        """,
        (symbol, exchange),
    )
    out: List[Dict[str, Any]] = []
    for row in rows:
        timeframe = row.get("timeframe")
        if not timeframe:
            continue
        first_bucket_ms = row.get("first_bucket_ms")
        last_bucket_ms = row.get("last_bucket_ms")
        out.append(
            {
                "timeframe": str(timeframe),
                "timeframe_window_ms": _timeframe_duration_ms(str(timeframe)),
                "first_bucket_ms": int(first_bucket_ms) if first_bucket_ms is not None else None,
                "last_bucket_ms": int(last_bucket_ms) if last_bucket_ms is not None else None,
                "bucket_count": int(row.get("bucket_count") or 0),
            }
        )
    out.sort(
        key=lambda item: (
            item.get("timeframe_window_ms") is None,
            item.get("timeframe_window_ms") or (10**18),
            -(int(item.get("last_bucket_ms") or 0)),
            -(int(item.get("bucket_count") or 0)),
            str(item.get("timeframe") or ""),
        )
    )
    return out


def _source_end_ms(source: Dict[str, Any] | None) -> int | None:
    if source is None or source.get("last_bucket_ms") is None:
        return None
    return int(source["last_bucket_ms"]) + 60_000


def _select_trade_bucket_source_from_sources(
    sources: List[Dict[str, Any]],
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> Dict[str, Any] | None:
    if not sources:
        return None
    if start_ms is None:
        return dict(sources[0])
    target_end_ms = int(end_ms if end_ms is not None else start_ms)

    def start_complete(source: Dict[str, Any]) -> bool:
        first_bucket_ms = source.get("first_bucket_ms")
        return first_bucket_ms is not None and int(first_bucket_ms) <= int(start_ms)

    def end_complete(source: Dict[str, Any]) -> bool:
        source_end_ms = _source_end_ms(source)
        return source_end_ms is not None and int(source_end_ms) >= target_end_ms

    complete = [source for source in sources if start_complete(source) and end_complete(source)]
    if complete:
        return dict(complete[0])
    start_aligned = [source for source in sources if start_complete(source)]
    if start_aligned:
        start_aligned.sort(
            key=lambda source: (
                max(0, target_end_ms - int(_source_end_ms(source) or 0)),
                source.get("timeframe_window_ms") is None,
                source.get("timeframe_window_ms") or (10**18),
                -(int(source.get("last_bucket_ms") or 0)),
            )
        )
        return dict(start_aligned[0])
    return dict(sources[0])


def _select_trade_bucket_source(
    conn: psycopg.Connection,
    symbol: str,
    exchange: str,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    relation_name: str = "trade_buckets",
) -> Dict[str, Any] | None:
    return _select_trade_bucket_source_from_sources(
        _fetch_trade_bucket_sources(conn, symbol, exchange, relation_name=relation_name),
        start_ms=start_ms,
        end_ms=end_ms,
    )


def _fetch_trade_bucket_rows(
    conn: psycopg.Connection,
    symbol: str,
    exchange: str,
    start_ms: int,
    source: Dict[str, Any] | None = None,
    *,
    relation_name: str = "trade_buckets",
) -> List[Dict[str, Any]]:
    trade_bucket_source = source or _select_trade_bucket_source(conn, symbol, exchange, relation_name=relation_name)
    if trade_bucket_source is None:
        return []
    timeframe = str(trade_bucket_source["timeframe"])
    rows = _fetchall(
        conn,
        f"""
        select minute_start_ms as bucket_ms,
               price_volume::double precision as price_volume,
               volume::double precision as total_qty,
               trade_count::bigint as trades,
               updated_at_ms
        from {relation_name}
        where symbol = %s
          and exchange = %s
          and timeframe = %s
          and minute_start_ms >= %s
        order by minute_start_ms asc
        """,
        (symbol, exchange, timeframe, start_ms),
    )
    out: List[Dict[str, Any]] = []
    for row in rows:
        total_qty = float(row.get("total_qty") or 0.0)
        price_volume = float(row.get("price_volume") or 0.0)
        vwap = None if total_qty <= 0.0 else price_volume / total_qty
        out.append(
            {
                "bucket_ms": int(row["bucket_ms"]),
                "price_volume": price_volume,
                "total_qty": total_qty,
                "trades": int(row.get("trades") or 0),
                "vwap": vwap,
                "updated_at_ms": int(row.get("updated_at_ms") or 0),
                "timeframe": timeframe,
            }
    )
    return out


def _trade_window_coverage(source: Dict[str, Any] | None, start_ms: int, end_ms: int) -> Dict[str, Any]:
    if source is None:
        return {
            "requested_start_ms": start_ms,
            "requested_end_ms": end_ms,
            "available_start_ms": None,
            "available_end_ms": None,
            "available_duration_ms": 0,
            "requested_duration_ms": max(0, int(end_ms) - int(start_ms)),
            "coverage_ratio": 0.0,
            "start_complete": False,
            "end_complete": False,
            "history_complete": False,
            "bucket_timeframe": None,
            "timeframe_window_ms": None,
            "bucket_count": 0,
            "end_lag_ms": max(0, int(end_ms) - int(start_ms)),
        }
    first_bucket_ms = source.get("first_bucket_ms")
    last_bucket_ms = source.get("last_bucket_ms")
    available_end_ms = None
    if last_bucket_ms is not None:
        available_end_ms = min(int(end_ms), int(last_bucket_ms) + 60_000)
    available_start_ms = None
    if first_bucket_ms is not None:
        available_start_ms = max(int(start_ms), int(first_bucket_ms))
    requested_duration_ms = max(0, int(end_ms) - int(start_ms))
    available_duration_ms = 0
    if available_start_ms is not None and available_end_ms is not None:
        available_duration_ms = max(0, int(available_end_ms) - int(available_start_ms))
    start_complete = first_bucket_ms is not None and int(first_bucket_ms) <= int(start_ms)
    end_complete = available_end_ms is not None and int(available_end_ms) >= int(end_ms)
    return {
        "requested_start_ms": start_ms,
        "requested_end_ms": end_ms,
        "available_start_ms": available_start_ms,
        "available_end_ms": available_end_ms,
        "available_duration_ms": available_duration_ms,
        "requested_duration_ms": requested_duration_ms,
        "coverage_ratio": 1.0 if requested_duration_ms <= 0 else min(1.0, available_duration_ms / requested_duration_ms),
        "start_complete": start_complete,
        "end_complete": end_complete,
        "history_complete": start_complete and end_complete,
        "bucket_timeframe": source.get("timeframe"),
        "timeframe_window_ms": source.get("timeframe_window_ms"),
        "bucket_count": int(source.get("bucket_count") or 0),
        "end_lag_ms": max(0, int(end_ms) - int(available_end_ms or start_ms)),
        "source_first_bucket_ms": int(first_bucket_ms) if first_bucket_ms is not None else None,
        "source_last_bucket_ms": int(last_bucket_ms) if last_bucket_ms is not None else None,
    }


def _empty_trade_summary() -> Dict[str, Any]:
    return {
        "trades": 0,
        "total_qty": 0.0,
        "buy_qty": None,
        "sell_qty": None,
        "low_px": None,
        "high_px": None,
        "vwap": None,
        "first_price": None,
        "last_price": None,
        "return_bps": None,
    }


def _summarize_trade_buckets(rows: List[Dict[str, Any]], start_ms: int) -> Dict[str, Any]:
    relevant = [row for row in rows if int(row.get("bucket_ms") or 0) >= int(start_ms)]
    if not relevant:
        return _empty_trade_summary()
    prices = [float(row["vwap"]) for row in relevant if row.get("vwap") is not None]
    total_qty = sum(float(row.get("total_qty") or 0.0) for row in relevant)
    trades = sum(int(row.get("trades") or 0) for row in relevant)
    price_volume = sum(float(row.get("price_volume") or 0.0) for row in relevant)
    first_price = prices[0] if prices else None
    last_price = prices[-1] if prices else None
    return {
        "trades": trades,
        "total_qty": total_qty,
        "buy_qty": None,
        "sell_qty": None,
        "low_px": min(prices) if prices else None,
        "high_px": max(prices) if prices else None,
        "vwap": None if total_qty <= 0.0 else price_volume / total_qty,
        "first_price": first_price,
        "last_price": last_price,
        "return_bps": (((last_price / first_price) - 1.0) * 10_000.0) if first_price and last_price else None,
    }


def _aggregate_trade_bars(rows: List[Dict[str, Any]], bucket_ms: int) -> List[Dict[str, Any]]:
    grouped: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        source_bucket_ms = int(row.get("bucket_ms") or 0)
        if source_bucket_ms <= 0:
            continue
        target_bucket_ms = (source_bucket_ms // bucket_ms) * bucket_ms
        bucket = grouped.setdefault(
            target_bucket_ms,
            {
                "bucket_ms": target_bucket_ms,
                "open_px": None,
                "close_px": None,
                "low_px": None,
                "high_px": None,
                "total_qty": 0.0,
                "buy_qty": None,
                "sell_qty": None,
                "trades": 0,
                "_price_volume": 0.0,
            },
        )
        vwap = row.get("vwap")
        if vwap is not None:
            price = float(vwap)
            if bucket["open_px"] is None:
                bucket["open_px"] = price
            bucket["close_px"] = price
            bucket["low_px"] = price if bucket["low_px"] is None else min(float(bucket["low_px"]), price)
            bucket["high_px"] = price if bucket["high_px"] is None else max(float(bucket["high_px"]), price)
        qty = float(row.get("total_qty") or 0.0)
        bucket["total_qty"] = float(bucket["total_qty"]) + qty
        bucket["trades"] = int(bucket["trades"]) + int(row.get("trades") or 0)
        bucket["_price_volume"] = float(bucket["_price_volume"]) + float(row.get("price_volume") or 0.0)
    out: List[Dict[str, Any]] = []
    for bucket_ms_key in sorted(grouped):
        bucket = grouped[bucket_ms_key]
        total_qty = float(bucket["total_qty"])
        bucket["vwap"] = None if total_qty <= 0.0 else float(bucket["_price_volume"]) / total_qty
        bucket.pop("_price_volume", None)
        out.append(bucket)
    return out


def fetch_market_snapshot(
    core_conn: psycopg.Connection,
    indicator_conn: psycopg.Connection,
    symbol: str,
    now_ms: int,
    *,
    chart_start_ms: int | None = None,
    chart_bucket_ms: int | None = None,
    relations: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    trades_relation = _relation_name(relations, "trades", "trades")
    orderbook_relation = _relation_name(relations, "orderbook_snapshots", "orderbook_snapshots")
    trade_bucket_relation = _relation_name(relations, "trade_buckets", "trade_buckets")
    spread_stats_relation = _relation_name(relations, "spread_stats_state_history", "spread_stats_state_history")
    latest_trade = _fetchone(
        core_conn,
        f"""
        select timestamp_ms, exchange, symbol, price, quantity, side, is_taker, received_timestamp
        from {trades_relation}
        where symbol = %s
        order by timestamp_ms desc
        limit 1
        """,
        (symbol,),
    )
    exchange = latest_trade["exchange"] if latest_trade and latest_trade.get("exchange") else None
    trade_where = _trade_where(exchange)
    trade_prefix_params = _trade_params(exchange, symbol)
    latest_book = _fetchone(
        core_conn,
        f"""
        select timestamp_ms, exchange, symbol, spread_bps, bid_depth_5, ask_depth_5,
               total_bid_volume, total_ask_volume, levels_count, is_full_snapshot
        from {orderbook_relation}
        {trade_where}
        order by timestamp_ms desc
        limit 1
        """,
        trade_prefix_params,
    )
    lookback_start_ms = now_ms - 86_400_000
    trade_bucket_sources = (
        _fetch_trade_bucket_sources(indicator_conn, symbol, str(exchange), relation_name=trade_bucket_relation)
        if exchange
        else []
    )
    trade_bucket_source = (
        _select_trade_bucket_source_from_sources(trade_bucket_sources, start_ms=lookback_start_ms, end_ms=now_ms)
        if exchange
        else None
    )
    rows_by_timeframe: Dict[str, List[Dict[str, Any]]] = {}

    def load_rows_for_source(source: Dict[str, Any] | None) -> List[Dict[str, Any]]:
        if not exchange or source is None:
            return []
        timeframe = str(source.get("timeframe") or "")
        if not timeframe:
            return []
        cached = rows_by_timeframe.get(timeframe)
        if cached is None:
            cached = _fetch_trade_bucket_rows(
                indicator_conn,
                symbol,
                str(exchange),
                lookback_start_ms,
                source,
                relation_name=trade_bucket_relation,
            )
            rows_by_timeframe[timeframe] = cached
        return cached

    trade_bucket_rows = load_rows_for_source(trade_bucket_source)
    microstructure_summary_start_ms = max(lookback_start_ms, now_ms - _MAX_MICROSTRUCTURE_SUMMARY_WINDOW_MS)
    microstructure_window_bars = fetch_spread_bars(
        indicator_conn,
        symbol,
        microstructure_summary_start_ms,
        300_000,
        relation_name=spread_stats_relation,
    )
    spread_bars: List[Dict[str, Any]] = []
    spread_bars_issue: str | None = None
    if chart_start_ms is not None and chart_bucket_ms is not None and int(chart_bucket_ms) > 0:
        spread_chart_start_ms = max(int(chart_start_ms), now_ms - _MAX_SPREAD_BAR_LOOKBACK_MS)
        try:
            spread_bars = fetch_spread_bars(
                indicator_conn,
                symbol,
                spread_chart_start_ms,
                int(chart_bucket_ms),
                statement_timeout_ms=15_000,
                relation_name=spread_stats_relation,
            )
        except psycopg.errors.QueryCanceled as exc:
            spread_bars_issue = str(exc).strip() or "spread_bars_query_canceled"
    windows = []
    for label, window_ms in (("5m", 300_000), ("1h", 3_600_000), ("4h", 14_400_000), ("24h", 86_400_000)):
        start_ms = now_ms - window_ms
        window_source = (
            _select_trade_bucket_source_from_sources(trade_bucket_sources, start_ms=start_ms, end_ms=now_ms)
            if exchange
            else None
        )
        window_rows = load_rows_for_source(window_source)
        agg = _summarize_trade_buckets(window_rows, start_ms)
        prices = [float(row["vwap"]) for row in window_rows if int(row.get("bucket_ms") or 0) >= start_ms and row.get("vwap") is not None][-256:]
        microstructure = (
            _summarize_microstructure_bars(microstructure_window_bars, start_ms)
            if window_ms <= _MAX_MICROSTRUCTURE_SUMMARY_WINDOW_MS
            else _empty_microstructure_summary()
        )
        windows.append(
            {
                "label": label,
                "start_ms": start_ms,
                "end_ms": now_ms,
                "trade_stats": {
                    **agg,
                },
                "trade_coverage": _trade_window_coverage(window_source, start_ms, now_ms),
                "derived_return_state": _return_summary(prices),
                "microstructure_stats": microstructure,
            }
        )
    return {
        "exchange": exchange,
        "latest_trade": latest_trade,
        "latest_orderbook": latest_book,
        "trade_bucket_source": trade_bucket_source,
        "windows": windows,
        "microstructure_bar_source": "indicator_spread_stats",
        "spread_bars": spread_bars,
        "spread_bars_issue": spread_bars_issue,
    }


def fetch_trade_bars(
    conn: psycopg.Connection,
    symbol: str,
    exchange: str | None,
    start_ms: int,
    bucket_ms: int,
    end_ms: int | None = None,
    *,
    relations: Mapping[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    if not exchange:
        return []
    trade_bucket_relation = _relation_name(relations, "trade_buckets", "trade_buckets")
    source = _select_trade_bucket_source(
        conn,
        symbol,
        exchange,
        start_ms=start_ms,
        end_ms=end_ms,
        relation_name=trade_bucket_relation,
    )
    rows = _fetch_trade_bucket_rows(conn, symbol, exchange, start_ms, source, relation_name=trade_bucket_relation)
    return _aggregate_trade_bars(rows, bucket_ms)


def fetch_spread_bars(
    conn: psycopg.Connection,
    symbol: str,
    start_ms: int,
    bucket_ms: int,
    *,
    statement_timeout_ms: int | None = None,
    relation_name: str = "spread_stats_state_history",
) -> List[Dict[str, Any]]:
    return _fetchall_with_statement_timeout(
        conn,
        f"""
        select ((snapshot_ms / %s)::bigint * %s) as bucket_ms,
               avg(last_spread_bps)::double precision as avg_spread_bps,
               max(last_spread_bps)::double precision as max_spread_bps,
               min(last_spread_bps)::double precision as min_spread_bps,
               count(*)::bigint as samples
        from {relation_name}
        where symbol = %s
          and spread_stats_id = 'spread_stats'
          and snapshot_ms >= %s
          and last_spread_bps is not null
        group by bucket_ms
        order by bucket_ms asc
        """,
        (bucket_ms, bucket_ms, symbol, start_ms),
        statement_timeout_ms=statement_timeout_ms,
    )


def fetch_indicator_state(
    conn: psycopg.Connection,
    symbol: str,
    exchange: str | None,
    *,
    relations: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    levels_relation = _relation_name(relations, "indicator_levels", "indicator_levels")
    state_relation = _relation_name(relations, "indicator_state", "indicator_state")
    if exchange:
        levels = _fetchall(
            conn,
            f"""
            select level_id, indicator_type, timeframe, exchange, price, anchor_start_ms, anchor_end_ms,
                   computed_at_ms, status, naked, touched_at_ms, symbol
            from {levels_relation}
            where symbol = %s and exchange = %s
            order by computed_at_ms desc
            limit 64
            """,
            (symbol, exchange),
        )
    else:
        levels = _fetchall(
            conn,
            f"""
            select level_id, indicator_type, timeframe, exchange, price, anchor_start_ms, anchor_end_ms,
                   computed_at_ms, status, naked, touched_at_ms, symbol
            from {levels_relation}
            where symbol = %s
            order by computed_at_ms desc
            limit 64
            """,
            (symbol,),
        )
    state = _fetchall(
        conn,
        f"""
        select component, stream, last_timestamp_ms, metadata, updated_at, symbol
        from {state_relation}
        where symbol = %s
        order by updated_at desc
        limit 16
        """,
        (symbol,),
    )
    normalized_state = []
    for row in state:
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        normalized_state.append({**row, "metadata": metadata})
    return {"levels": levels, "state": normalized_state}


def fetch_macro_state(
    conn: psycopg.Connection,
    *,
    now_ms: int | None = None,
    max_snapshot_age_ms: int = 0,
    relations: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    registry_relation = _relation_name(relations, "macro_series_registry", "macro_series_registry")
    observations_relation = _relation_name(relations, "macro_observations", "macro_observations")
    rows = _fetchall_retry_lock_timeout(
        conn,
        f"""
        select registry.source,
               registry.series_id,
               latest_obs.observation_date,
               latest_obs.realtime_start,
               latest_obs.realtime_end,
               latest_obs.value,
               latest_obs.value_text,
               latest_obs.last_seen_ms,
               registry.last_success_poll_ms,
               registry.last_change_seen_ms,
               registry.last_error,
               registry.consecutive_failures
        from {registry_relation} registry
        left join lateral (
            select observation_date,
                   realtime_start,
                   realtime_end,
                   value,
                   value_text,
                   last_seen_ms
            from {observations_relation} obs
            where obs.source = registry.source
              and obs.series_id = registry.series_id
            order by observation_date desc, realtime_start desc
            limit 1
        ) latest_obs on true
        where registry.enabled = true
        order by registry.source asc, registry.series_id asc
        limit 64
        """,
        (),
    )
    if not rows:
        return {
            "snapshot_ms": None,
            "regime_status": "unavailable",
            "regime_score": None,
            "regime_confidence": None,
            "insights": [],
            "issues": ["macro_db_unavailable: no latest observations available"],
        }
    normalized = []
    issues: List[str] = []
    warnings: List[str] = []
    snapshot_candidates: List[int] = []
    if now_ms is None:
        now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    for row in rows:
        last_success_poll_ms = row.get("last_success_poll_ms")
        last_seen_ms = row.get("last_seen_ms")
        snapshot_ms = max(int(last_success_poll_ms or 0), int(last_seen_ms or 0))
        if snapshot_ms > 0:
            snapshot_candidates.append(snapshot_ms)
        last_error = row.get("last_error")
        missing_observation = row.get("observation_date") is None
        status = "warning" if last_error else "ok"
        if missing_observation:
            status = "error"
        if last_error:
            target = warnings if snapshot_ms > 0 else issues
            target.append(f"macro_series_error: {row['source']}:{row['series_id']}: {last_error}")
        if missing_observation:
            issues.append(f"macro_series_missing_observation: {row['source']}:{row['series_id']}")
        metadata = {
            "source": row.get("source"),
            "series_id": row.get("series_id"),
            "observation_date": row.get("observation_date"),
            "realtime_start": row.get("realtime_start"),
            "realtime_end": row.get("realtime_end"),
            "value_text": row.get("value_text"),
            "last_seen_ms": last_seen_ms,
            "last_success_poll_ms": last_success_poll_ms,
            "last_change_seen_ms": row.get("last_change_seen_ms"),
            "last_error": last_error,
            "consecutive_failures": row.get("consecutive_failures"),
            "component_ids": [f"{row.get('source')}:{row.get('series_id')}"],
        }
        normalized.append(
            {
                "insight_id": f"{row.get('source')}:{row.get('series_id')}",
                "snapshot_ms": snapshot_ms if snapshot_ms > 0 else None,
                "group_name": f"{row.get('source')}:{row.get('series_id')}",
                "score": row.get("value"),
                "status": status,
                "component_count": 1,
                "metadata": metadata,
                "updated_at": datetime.fromtimestamp(snapshot_ms / 1000.0, tz=timezone.utc).isoformat().replace("+00:00", "Z")
                if snapshot_ms > 0
                else None,
            }
        )
    snapshot_ms = max(snapshot_candidates) if snapshot_candidates else None
    if snapshot_ms is None:
        issues.append("macro_db_unavailable: no valid macro snapshot timestamp")
    elif max_snapshot_age_ms > 0:
        age_ms = max(0, int(now_ms) - snapshot_ms)
        if age_ms > int(max_snapshot_age_ms):
            issues.append(
                f"macro_data_stale: snapshot_age_ms={age_ms} exceeds max_snapshot_age_ms={int(max_snapshot_age_ms)}"
            )
    return {
        "snapshot_ms": snapshot_ms,
        "regime_status": "observations" if not issues else "degraded",
        "regime_score": None,
        "regime_confidence": None,
        "insights": normalized,
        "issues": issues,
        "warnings": warnings,
    }


def _utc_date_from_ms(timestamp_ms: int | None) -> str | None:
    if timestamp_ms is None:
        return None
    return datetime.fromtimestamp(int(timestamp_ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def _relation_identifier(name: str) -> sql.Composed:
    parts = [part.strip() for part in str(name).split(".")]
    if not parts or any(not part for part in parts):
        raise ValueError(f"invalid relation name: {name!r}")
    return sql.SQL(".").join(sql.Identifier(part) for part in parts)


def _relation_sql_name(name: str) -> str:
    text = str(name or "").strip()
    if not _RELATION_NAME_RE.fullmatch(text):
        raise ValueError(f"invalid relation name: {name!r}")
    return text


def _relation_name(relations: Mapping[str, Any] | None, key: str, default: str) -> str:
    mapping = relations or {}
    return _relation_sql_name(str(mapping.get(key) or default))


def fetch_options_surface_state(
    conn: psycopg.Connection,
    *,
    now_ms: int,
    max_expiries: int = 5,
    max_snapshot_age_ms: int = 300_000,
    relation_name: str = "options_latest_surface_context",
) -> Dict[str, Any]:
    relation = _relation_identifier(relation_name)
    latest_snapshot = _fetchone(
        conn,
        sql.SQL("select max(snapshot_ms) as snapshot_ms from {}").format(relation),
        (),
    )
    snapshot_ms = int(latest_snapshot["snapshot_ms"]) if latest_snapshot and latest_snapshot.get("snapshot_ms") is not None else None
    if snapshot_ms is None:
        return {
            "source": "options_data",
            "snapshot_ms": None,
            "snapshot_iso": None,
            "issues": [f"options_data_unavailable: {relation_name} returned no rows"],
            "underlying_price": None,
            "expiries": [],
        }

    rows = _fetchall(
        conn,
        sql.SQL(
            """
            select snapshot_ms,
                   expiry_ms,
                   tenor_days,
                   atm_iv,
                   call_25d_iv,
                   put_25d_iv,
                   risk_reversal_25d,
                   butterfly_25d,
                   spot_index_price,
                   instrument_count,
                   metrics_source,
                   forward_price,
                   underlying_instrument_name,
                   forward_instrument_count,
                   forward_source
            from {}
            where snapshot_ms = %s
            order by expiry_ms asc
            limit %s
            """
        ).format(relation),
        (snapshot_ms, max(1, int(max_expiries))),
    )
    issues: List[str] = []
    if not rows:
        issues.append("options_data_unavailable: latest surface snapshot returned no expiry rows")
    if max_snapshot_age_ms > 0:
        age_ms = max(0, int(now_ms) - snapshot_ms)
        if age_ms > int(max_snapshot_age_ms):
            issues.append(
                f"options_data_stale: snapshot_age_ms={age_ms} exceeds max_snapshot_age_ms={int(max_snapshot_age_ms)}"
            )
    underlying_candidates = [row.get("spot_index_price") for row in rows if row.get("spot_index_price") is not None]
    underlying_price = statistics.median(float(value) for value in underlying_candidates) if underlying_candidates else None
    expiries: List[Dict[str, Any]] = []
    for row in rows:
        call_iv = row.get("call_25d_iv")
        put_iv = row.get("put_25d_iv")
        expiries.append(
            {
                "expiry": _utc_date_from_ms(row.get("expiry_ms")),
                "expiry_ms": row.get("expiry_ms"),
                "tenor_days": row.get("tenor_days"),
                "atm_iv_avg": row.get("atm_iv"),
                "call_25d_iv": call_iv,
                "put_25d_iv": put_iv,
                "put_minus_call_iv": (
                    float(put_iv) - float(call_iv)
                    if call_iv is not None and put_iv is not None
                    else None
                ),
                "risk_reversal_25d": row.get("risk_reversal_25d"),
                "butterfly_25d": row.get("butterfly_25d"),
                "forward_price": row.get("forward_price"),
                "spot_index_price": row.get("spot_index_price"),
                "instrument_count": row.get("instrument_count"),
                "underlying_instrument_name": row.get("underlying_instrument_name"),
                "metrics_source": row.get("metrics_source"),
                "forward_source": row.get("forward_source"),
                "forward_instrument_count": row.get("forward_instrument_count"),
            }
        )
    return {
        "source": "options_data",
        "snapshot_ms": snapshot_ms,
        "snapshot_iso": datetime.fromtimestamp(snapshot_ms / 1000.0, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
        "issues": issues,
        "underlying_price": underlying_price,
        "expiries": expiries,
    }


def latest_packet_timestamp(
    market_state: Dict[str, Any],
    indicator_state: Dict[str, Any],
    macro_state: Dict[str, Any],
    options_state: Dict[str, Any] | None = None,
) -> int:
    candidates: List[int] = []
    if market_state.get("latest_trade"):
        candidates.append(int(market_state["latest_trade"]["timestamp_ms"]))
    if market_state.get("latest_orderbook"):
        candidates.append(int(market_state["latest_orderbook"]["timestamp_ms"]))
    if indicator_state.get("state"):
        candidates.extend(int(item["last_timestamp_ms"]) for item in indicator_state["state"] if item.get("last_timestamp_ms"))
    if macro_state.get("snapshot_ms"):
        candidates.append(int(macro_state["snapshot_ms"]))
    if options_state and options_state.get("snapshot_ms"):
        candidates.append(int(options_state["snapshot_ms"]))
    return max(candidates) if candidates else 0
