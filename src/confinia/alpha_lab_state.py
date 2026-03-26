from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any, Sequence


CURRENT_SLEEVE_STATES = ("promoted", "challenger", "shadow", "research", "retired")
DEFAULT_REVIEW_STATES = ("promoted", "challenger")


def alpha_lab_runtime_root(program) -> Path | None:
    raw = str((program.research_jobs or {}).get("alpha_lab_runtime_root") or "").strip()
    if not raw:
        return None
    return Path(raw).resolve()


def alpha_lab_state_db(program) -> Path | None:
    runtime_root = alpha_lab_runtime_root(program)
    if runtime_root is None:
        return None
    return runtime_root / "state" / "alpha_lab.sqlite"


def alpha_lab_latest_research_path(program) -> Path | None:
    runtime_root = alpha_lab_runtime_root(program)
    if runtime_root is None:
        return None
    return runtime_root / "published" / "latest_research.json"


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _latest_batch_candidate_ids(program) -> set[str]:
    path = alpha_lab_latest_research_path(program)
    if path is None or not path.exists():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return {
        str(row.get("candidate_key") or row.get("candidate_id") or "").strip()
        for row in list(payload.get("promotions") or [])
        if str(row.get("candidate_key") or row.get("candidate_id") or "").strip()
    }


def _normalized_states(states: Sequence[str] | None, *, default: Sequence[str]) -> list[str]:
    values = [str(item).strip() for item in list(states or []) if str(item).strip()]
    return values or list(default)


def current_alpha_lab_counts(program, *, promotion_states: Sequence[str] | None = None) -> dict[str, int]:
    db_path = alpha_lab_state_db(program)
    if db_path is None or not db_path.exists():
        return {"total": 0}
    states = _normalized_states(promotion_states, default=CURRENT_SLEEVE_STATES)
    placeholders = ",".join("?" for _ in states)
    out: dict[str, int] = {"total": 0}
    with _connect_readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            select promotion_state, count(*) as row_count
            from current_sleeve_states
            where promotion_state in ({placeholders})
            group by promotion_state
            """,
            states,
        ).fetchall()
    for row in rows:
        state = str(row["promotion_state"] or "").strip()
        count = int(row["row_count"] or 0)
        out[state] = count
        out["total"] += count
    return out


def _load_current_sleeve_payload_rows(db_path: Path, *, states: Sequence[str]) -> list[sqlite3.Row]:
    placeholders = ",".join("?" for _ in states)
    query = f"""
        select s.summary_json, c.summary_json as candidate_summary_json, css.updated_at_utc as current_state_updated_at
        from current_sleeve_states css
        join sleeves s
          on s.candidate_id = css.candidate_id
         and s.promotion_state = css.promotion_state
         and s.updated_at_utc = css.updated_at_utc
        left join candidates c
          on c.run_key = s.run_key
         and c.candidate_id = s.candidate_id
        where css.promotion_state in ({placeholders})
    """
    with _connect_readonly(db_path) as conn:
        return list(conn.execute(query, states).fetchall())


def _review_row_from_summary(row: sqlite3.Row, *, latest_batch_ids: set[str]) -> dict[str, Any]:
    payload = json.loads(str(row["summary_json"] or "{}"))
    candidate_payload = json.loads(str(row["candidate_summary_json"] or "{}"))
    candidate_id = str(payload.get("candidate_id") or "").strip()
    expr = dict(payload.get("active_expression") or {})
    monitoring = dict(payload.get("monitoring_contract") or {})
    risk = dict(payload.get("risk_envelope") or {})
    def _metric(*keys: str) -> Any:
        for key in keys:
            value = monitoring.get(key)
            if value not in (None, ""):
                return value
            value = risk.get(key)
            if value not in (None, ""):
                return value
            value = candidate_payload.get(key)
            if value not in (None, ""):
                return value
            value = payload.get(key)
            if value not in (None, ""):
                return value
        return None

    return {
        "sleeve_id": str(payload.get("sleeve_id") or "").strip(),
        "candidate_id": candidate_id,
        "promotion_state": str(payload.get("promotion_state") or "").strip(),
        "latest_batch": candidate_id in latest_batch_ids,
        "indicator_type": expr.get("indicator_type"),
        "timeframe": expr.get("timeframe"),
        "approach_side": expr.get("approach_side"),
        "predicate_summary": expr.get("predicate_summary"),
        "holding_hours": expr.get("holding_hours"),
        "stop_distance_pct": expr.get("stop_distance_pct"),
        "event_count": _metric("event_count"),
        "expectancy_bps": _metric("expectancy_bps"),
        "recent_expectancy_bps": _metric("recent_expectancy_bps"),
        "significance_score": _metric("significance_score"),
        "tail_10_bps": _metric("tail_10_bps"),
        "win_rate": _metric("win_rate", "recent_win_rate"),
        "edge_lift_bps": _metric("edge_lift_bps"),
        "controller_score": _metric("controller_score"),
        "support_ratio": _metric("support_ratio"),
        "current_state_updated_at": row["current_state_updated_at"],
    }


def load_current_alpha_lab_review_rows(
    program,
    *,
    promotion_states: Sequence[str] | None = None,
    latest_batch_only: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    db_path = alpha_lab_state_db(program)
    if db_path is None or not db_path.exists():
        return {
            "summary": {
                "alpha_lab_state_db": None if db_path is None else str(db_path),
                "current_counts": {"total": 0},
                "filtered_counts": {"total": 0},
                "latest_batch_promotions": 0,
                "rows_returned": 0,
            },
            "rows": [],
        }

    states = _normalized_states(promotion_states, default=DEFAULT_REVIEW_STATES)
    latest_batch_ids = _latest_batch_candidate_ids(program)
    counts = current_alpha_lab_counts(program, promotion_states=CURRENT_SLEEVE_STATES)
    filtered_counts = current_alpha_lab_counts(program, promotion_states=states)
    rows: list[dict[str, Any]] = []
    for row in _load_current_sleeve_payload_rows(db_path, states=states):
        review_row = _review_row_from_summary(row, latest_batch_ids=latest_batch_ids)
        if latest_batch_only and not review_row["latest_batch"]:
            continue
        rows.append(review_row)

    rows.sort(
        key=lambda item: (
            0 if item.get("latest_batch") else 1,
            {"promoted": 0, "challenger": 1}.get(str(item.get("promotion_state") or ""), 2),
            -float(item.get("significance_score") or 0.0),
            -float(item.get("recent_expectancy_bps") or 0.0),
            -float(item.get("expectancy_bps") or 0.0),
            -int(item.get("event_count") or 0),
        )
    )
    limited_rows = rows if int(limit) <= 0 else rows[: max(1, int(limit))]
    return {
        "summary": {
            "alpha_lab_state_db": str(db_path),
            "current_counts": counts,
            "filtered_counts": filtered_counts,
            "promotion_states": list(states),
            "latest_batch_promotions": len(latest_batch_ids),
            "rows_returned": len(limited_rows),
            "rows_available": len(rows),
        },
        "rows": limited_rows,
    }


def resolve_current_alpha_lab_sleeve(program, *, candidate_id: str) -> dict[str, Any] | None:
    candidate_key = str(candidate_id or "").strip()
    if not candidate_key:
        return None
    db_path = alpha_lab_state_db(program)
    if db_path is None or not db_path.exists():
        return None
    for row in _load_current_sleeve_payload_rows(db_path, states=CURRENT_SLEEVE_STATES):
        parsed = _review_row_from_summary(row, latest_batch_ids=set())
        if str(parsed.get("candidate_id") or "").strip() == candidate_key:
            return parsed
    return None
