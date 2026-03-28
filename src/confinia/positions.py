from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import requests

from .domain_profile import domain_asset_code, domain_position_backend_label, program_domain_pack
from .providers import normalize_data_provider
from .secret_store import resolve_secret_ref
from .util import canonical_json, resolve_env, sha256_text, utc_timestamp


class PositionSourceError(RuntimeError):
    pass

def _headers(section: Dict[str, Any]) -> Dict[str, str]:
    secret_ref = str(section.get("token_secret_ref") or "").strip()
    token = resolve_secret_ref(secret_ref, required=False) if secret_ref else None
    token_env = section.get("token_env", "").strip()
    if not token and token_env:
        token = resolve_env(token_env, required=False)
    if not token:
        return {}
    header_name = section.get("token_header", "Authorization")
    if header_name.lower() == "authorization":
        return {"Authorization": f"Bearer {token}"}
    return {header_name: token}


def _get_json(section: Dict[str, Any], path: str) -> Any:
    base_url = section.get("base_url", "").rstrip("/")
    if not base_url:
        raise PositionSourceError("base_url missing")
    response = requests.get(
        f"{base_url}{path}",
        headers=_headers(section),
        timeout=int(section.get("timeout_s", 3)),
    )
    response.raise_for_status()
    return response.json()


def _required(section: Dict[str, Any]) -> bool:
    return bool(section.get("required", False))


def _load_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _position_size_active(size: Any) -> bool:
    if size in (None, "", False):
        return False
    try:
        return abs(float(size)) > 1e-12
    except (TypeError, ValueError):
        return str(size).strip() not in {"", "0", "0.0", "-0", "-0.0"}


def _active_position_backend_positions(status: Dict[str, Any], position: Dict[str, Any], *, asset_code: str) -> List[Dict[str, Any]]:
    active_rows: List[Dict[str, Any]] = []
    all_positions = status.get("allPositions") or []
    for item in all_positions:
        if _position_size_active(item.get("size")):
            active_rows.append(dict(item))
    if active_rows:
        return active_rows
    fallback_coin = str(position.get("coin") or "").upper()
    if fallback_coin == str(asset_code or "PRIMARY").upper() and _position_size_active(position.get("size")):
        active_rows.append(dict(position))
    return active_rows


def _normalize_position_backend_positions(status: Dict[str, Any], position: Dict[str, Any], *, asset_code: str) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for item in _active_position_backend_positions(status, position, asset_code=asset_code):
        normalized.append(
            {
                "coin": item.get("coin"),
                "size": item.get("size"),
                "entry_price": item.get("entryPrice"),
            }
        )
    if normalized:
        return sorted(normalized, key=lambda item: (str(item.get("coin") or ""), str(item.get("size") or "")))
    return normalized


def _normalize_position_backend_orders(orders: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = orders.get("orders") if isinstance(orders, dict) else orders
    normalized: List[Dict[str, Any]] = []
    for item in rows or []:
        normalized.append(
            {
                "order_id": item.get("orderId") or item.get("oid"),
                "coin": item.get("coin") or item.get("symbol"),
                "side": item.get("side"),
                "size": item.get("size") or item.get("sz"),
                "price": item.get("price") or item.get("limitPx"),
                "reduce_only": bool(item.get("reduceOnly") or item.get("reduce_only")),
                "order_type": item.get("orderType") or item.get("type"),
            }
        )
    return sorted(normalized, key=lambda item: canonical_json(item))


def _primary_inventory_proven_from_position_backend(
    status: Dict[str, Any],
    exposure: Dict[str, Any],
    position: Dict[str, Any],
    *,
    asset_code: str,
) -> bool:
    normalized_asset_code = str(asset_code or "PRIMARY").upper()
    for item in _active_position_backend_positions(status, position, asset_code=normalized_asset_code):
        if str(item.get("coin") or "").strip().upper() == normalized_asset_code:
            return True
    for row in list(exposure.get("instruments") or []):
        if str(row.get("instrumentName") or row.get("coin") or "").strip().upper() != normalized_asset_code:
            continue
        if _position_size_active(row.get("size")) or _position_size_active(row.get("netDelta")):
            return True
    for row in list(exposure.get("currencies") or []):
        if str(row.get("currency") or row.get("coin") or "").strip().upper() != normalized_asset_code:
            continue
        if _position_size_active(row.get("netDelta")) or _position_size_active(row.get("notionalUsd")):
            return True
    return False


def _position_backend_state_signature(
    status: Dict[str, Any],
    position: Dict[str, Any],
    orders: Dict[str, Any],
    health: Dict[str, Any],
    capabilities: Dict[str, Any],
    *,
    asset_code: str,
) -> Dict[str, Any]:
    readiness = health.get("readiness") or {}
    read_only = bool(capabilities.get("readOnly"))
    return {
        "venue": "position_backend",
        "mode": "read_only" if read_only else "full",
        "active_coin": status.get("activeCoin"),
        "observation_ready": True,
        "execution_ready": bool(readiness.get("ready")) and not read_only,
        "readiness_ready": bool(readiness.get("ready")),
        "readiness_reasons": list(readiness.get("reasons") or []),
        "positions": _normalize_position_backend_positions(status, position, asset_code=asset_code),
        "orders": _normalize_position_backend_orders(orders),
    }


def _summary_from_position_backend(
    status: Dict[str, Any],
    exposure: Dict[str, Any],
    position: Dict[str, Any],
    orders: Dict[str, Any],
    health: Dict[str, Any],
    capabilities: Dict[str, Any],
    *,
    asset_code: str,
    venue_label: str,
) -> Dict[str, Any]:
    all_positions = _active_position_backend_positions(status, position, asset_code=asset_code)
    primary_position = None
    for item in all_positions:
        coin = (item.get("coin") or "").upper()
        if coin == str(asset_code or "PRIMARY").upper():
            primary_position = item
            break
    readiness = health.get("readiness") or {}
    read_only = bool(capabilities.get("readOnly"))
    primary_inventory_proven = _primary_inventory_proven_from_position_backend(status, exposure, position, asset_code=asset_code)
    return {
        "venue": "position_backend",
        "venue_label": venue_label,
        "mode": "read_only" if read_only else "full",
        "active_coin": status.get("activeCoin"),
        "account_equity_usd": exposure.get("accountEquityUsd") or status.get("accountValue"),
        "net_delta": exposure.get("netDelta"),
        "positions_count": len(all_positions),
        "orders_count": int(orders.get("count") or 0),
        "primary_position": primary_position,
        "primary_inventory_proven": primary_inventory_proven,
        "metadata": exposure.get("metadata", {}),
        "observation_ready": True,
        "execution_ready": bool(readiness.get("ready")) and not read_only,
        "readiness_reasons": list(readiness.get("reasons") or []),
    }


def fetch_position_backend(
    section: Dict[str, Any],
    *,
    asset_code: str = "PRIMARY",
    venue_label: str = "Position Backend",
    root: Path | None = None,
) -> Dict[str, Any]:
    provider = normalize_data_provider("position_backend", section)
    if provider == "file_position_awareness":
        return _fetch_file_position_awareness(section, root=root)
    return _fetch_http_position_backend(section, asset_code=asset_code, venue_label=venue_label)


def _fetch_http_position_backend(
    section: Dict[str, Any],
    *,
    asset_code: str = "PRIMARY",
    venue_label: str = "Position Backend",
) -> Dict[str, Any]:
    if not section.get("enabled", False):
        return {"enabled": False, "required": _required(section), "available": False, "issues": []}
    try:
        health = _get_json(section, "/v1/health")
        capabilities = _get_json(section, "/v1/capabilities")
        exposure = _get_json(section, "/v1/exposure")
        status = _get_json(section, "/v1/status")
        position = _get_json(section, "/v1/position")
        orders = _get_json(section, "/v1/orders")
    except Exception as exc:  # noqa: BLE001
        return {
            "enabled": True,
            "required": _required(section),
            "available": False,
            "issues": [f"position_backend backend unavailable: {exc}"],
        }
    payload = {
        "enabled": True,
        "required": _required(section),
        "available": True,
        "generated_at_utc": utc_timestamp(),
        "health": health,
        "capabilities": capabilities,
        "exposure": exposure,
        "status": status,
        "position": position,
        "orders": orders,
        "summary": _summary_from_position_backend(
            status,
            exposure,
            position,
            orders,
            health,
            capabilities,
            asset_code=asset_code,
            venue_label=venue_label,
        ),
    }
    payload["state_hash"] = sha256_text(
        canonical_json(
            _position_backend_state_signature(
                status,
                position,
                orders,
                health,
                capabilities,
                asset_code=asset_code,
            )
        )
    )
    return payload


def _resolve_path(root: Path | None, raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if path.is_absolute() or root is None:
        return path.resolve()
    return (root / path).resolve()


def _fetch_file_position_awareness(section: Dict[str, Any], *, root: Path | None = None) -> Dict[str, Any]:
    if not section.get("enabled", False):
        return {"enabled": False, "required": _required(section), "available": False, "issues": []}
    raw_path = str(section.get("awareness_json_path") or "").strip()
    if not raw_path:
        return {
            "enabled": True,
            "required": _required(section),
            "available": False,
            "issues": ["file_position_awareness missing awareness_json_path"],
        }
    path = _resolve_path(root, raw_path)
    try:
        payload = _load_json_file(path)
    except Exception as exc:  # noqa: BLE001
        return {
            "enabled": True,
            "required": _required(section),
            "available": False,
            "issues": [f"file_position_awareness unavailable: {exc}"],
        }
    if not isinstance(payload, dict):
        return {
            "enabled": True,
            "required": _required(section),
            "available": False,
            "issues": ["file_position_awareness payload must be an object"],
        }
    return {
        "enabled": True,
        "required": _required(section),
        "available": bool(payload.get("available", True)),
        **payload,
    }


def _source_rows(position_backend: Dict[str, Any]) -> List[tuple[str, Dict[str, Any]]]:
    return [("position_backend", position_backend)]


def _completeness_state(*, enabled_count: int, available_count: int, observation_ready_count: int) -> str:
    if enabled_count == 0:
        return "complete"
    if observation_ready_count == enabled_count:
        return "complete"
    if available_count > 0 or observation_ready_count > 0:
        return "partial"
    return "dark"


def _unlock_state(*, enabled_count: int, available_count: int, observation_ready_count: int) -> str:
    if enabled_count == 0 or observation_ready_count == enabled_count:
        return "decision_safe"
    if available_count > 0 or observation_ready_count > 0:
        return "observe_only"
    return "blocked"


def fetch_position_awareness(data_sources, program) -> Dict[str, Any]:
    domain_pack = program_domain_pack(program, data_sources=data_sources)
    asset_code = domain_asset_code(domain_pack)
    venue_label = domain_position_backend_label(domain_pack)
    position_backend = fetch_position_backend(
        data_sources.position_backend,
        asset_code=asset_code,
        venue_label=venue_label,
        root=getattr(data_sources, "root", None),
    )
    required = bool(program.positions.get("require_all_enabled_sources", False))
    source_rows = _source_rows(position_backend)
    enabled_sources = [item for _, item in source_rows if item.get("enabled")]
    required_sources = [item for _, item in source_rows if item.get("enabled") and item.get("required")]
    issues: List[str] = []
    degraded_sources: List[str] = []
    available_sources = [item for item in enabled_sources if item.get("available")]
    observation_ready_sources = [item for item in enabled_sources if (item.get("summary") or {}).get("observation_ready")]
    execution_ready_sources = [item for item in enabled_sources if (item.get("summary") or {}).get("execution_ready")]
    reason_codes: List[str] = []
    required_issues: List[str] = []
    for label, payload in source_rows:
        if payload.get("enabled") and not payload.get("available"):
            issues.extend(payload.get("issues", [f"{label} unavailable"]))
            degraded_sources.append(label)
            code = f"{label}_required_unavailable" if payload.get("required") else f"{label}_unavailable"
            reason_codes.append(code)
            if payload.get("required"):
                required_issues.append(code)
            continue
        summary = payload.get("summary") or {}
        if payload.get("enabled") and payload.get("available") and not summary.get("observation_ready", False):
            issues.append(f"{label} observation not ready")
            degraded_sources.append(label)
            code = f"{label}_required_observation_unready" if payload.get("required") else f"{label}_observation_unready"
            reason_codes.append(code)
            if payload.get("required"):
                required_issues.append(code)
    if required:
        ready = bool(enabled_sources) and all(item.get("available") for item in enabled_sources)
        observation_ready = bool(enabled_sources) and all((item.get("summary") or {}).get("observation_ready", False) for item in enabled_sources)
    else:
        ready = bool(available_sources) or not enabled_sources
        observation_ready = bool(observation_ready_sources) or not enabled_sources
    execution_ready = bool(execution_ready_sources)
    completeness_state = _completeness_state(
        enabled_count=len(enabled_sources),
        available_count=len(available_sources),
        observation_ready_count=len(observation_ready_sources),
    )
    unlock_state = _unlock_state(
        enabled_count=len(enabled_sources),
        available_count=len(available_sources),
        observation_ready_count=len(observation_ready_sources),
    )
    required_available = bool(required_sources) and all(item.get("available") for item in required_sources) if required_sources else True
    required_observation_ready = (
        bool(required_sources) and all((item.get("summary") or {}).get("observation_ready", False) for item in required_sources)
        if required_sources
        else True
    )
    decision_safe = completeness_state == "complete"
    aggregate = {
        "ready": ready,
        "observation_ready": observation_ready,
        "execution_ready": execution_ready,
        "decision_safe": decision_safe,
        "degraded": bool(issues),
        "issues": issues,
        "reason_codes": reason_codes,
        "degraded_sources": degraded_sources,
        "known_sources": [item.get("summary", {}).get("venue") for item in enabled_sources if item.get("available")],
        "required_sources": [item.get("summary", {}).get("venue") or label for label, item in source_rows if item.get("enabled") and item.get("required")],
        "required_available": required_available,
        "required_observation_ready": required_observation_ready,
        "required_issues": required_issues,
        "completeness_state": completeness_state,
        "unlock_state": unlock_state,
        "position_state_hash": sha256_text(
            canonical_json(
                {
                    "position_backend": position_backend.get("state_hash"),
                }
            )
        ),
    }
    payload = {
        "position_backend": position_backend,
        "aggregate": aggregate,
    }
    return payload
