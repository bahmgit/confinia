from __future__ import annotations

import json
import re
from typing import Any, Dict, Sequence


_BACKFILL_WINDOW_PATTERN = re.compile(r"^\s*(\d+)\s*(h|d|w|m)\s*$", re.IGNORECASE)
_BACKFILL_DAY_MULTIPLIER = {
    "h": 1 / 24,
    "d": 1,
    "w": 7,
    "m": 30,
}
_DEFAULT_VALIDATION_CHECKS = [
    "replay_consistency",
    "backfill_sanity",
    "distribution_sanity",
]


def _json_load(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def parse_backfill_window_days(value: str | None) -> int | None:
    if value is None:
        return None
    compact = str(value).strip().lower()
    if not compact:
        return None
    match = _BACKFILL_WINDOW_PATTERN.match(compact)
    if not match:
        raise RuntimeError(f"unsupported backfill window: {value}")
    magnitude = int(match.group(1))
    unit = match.group(2).lower()
    return max(1, int(round(magnitude * _BACKFILL_DAY_MULTIPLIER[unit])))


def default_validation_contract(program) -> list[str]:
    configured = program.quant_engineering.get("default_validation_checks") or _DEFAULT_VALIDATION_CHECKS
    return [str(item) for item in configured if str(item).strip()]


def _namespace_roots(program) -> list[str]:
    configured = program.quant_engineering.get("allowed_namespace_roots")
    if configured:
        return [str(item).strip().rstrip(".") for item in configured if str(item).strip()]
    root = str(program.quant_engineering.get("default_label_namespace", "agent")).strip().rstrip(".")
    return [root or "agent"]


def _allowed_target_repos(program) -> list[str]:
    configured = program.quant_engineering.get("allowed_target_repos")
    if configured:
        return [str(item).strip() for item in configured if str(item).strip()]
    default_target = str(program.quant_engineering.get("default_target_repo", "")).strip()
    return [default_target] if default_target else []


def _matching_namespace_root(label_namespace: str, allowed_roots: Sequence[str]) -> str | None:
    for root in allowed_roots:
        if label_namespace == root or label_namespace.startswith(f"{root}."):
            return root
    return None


def normalize_indicator_request_payload(*, request: Dict[str, Any], requester_role: str, program) -> Dict[str, Any]:
    label_namespace = str(request.get("label_namespace", "")).strip()
    if not label_namespace:
        raise RuntimeError("indicator request missing label_namespace")
    allowed_roots = _namespace_roots(program)
    namespace_root = _matching_namespace_root(label_namespace, allowed_roots)
    require_owned_namespace = bool(program.quant_engineering.get("require_owned_namespace", True))
    if require_owned_namespace and namespace_root is None:
        raise RuntimeError(
            f"indicator request namespace '{label_namespace}' is outside allowed roots: {', '.join(allowed_roots)}"
        )

    target_repo = str(request.get("target_repo") or program.quant_engineering.get("default_target_repo") or "").strip()
    if not target_repo:
        raise RuntimeError("indicator request missing target_repo")
    allowed_target_repos = _allowed_target_repos(program)
    if allowed_target_repos and target_repo not in allowed_target_repos:
        raise RuntimeError(
            f"indicator request target_repo '{target_repo}' is outside allowed targets: {', '.join(allowed_target_repos)}"
        )

    data_sources = [str(item) for item in request.get("data_sources", []) if str(item).strip()]
    if not data_sources:
        raise RuntimeError("indicator request must name at least one data source")
    data_sources = list(dict.fromkeys(data_sources))

    backfill_window = request.get("backfill_window")
    backfill_days = parse_backfill_window_days(backfill_window)
    max_backfill_days = int(program.quant_engineering.get("max_backfill_days", 30))
    if backfill_days is not None and backfill_days > max_backfill_days:
        raise RuntimeError(
            f"indicator request backfill window '{backfill_window}' exceeds configured max_backfill_days={max_backfill_days}"
        )

    validation_contract = [
        str(item)
        for item in (request.get("validation_contract") or default_validation_contract(program))
        if str(item).strip()
    ]
    validation_contract = list(dict.fromkeys(validation_contract))
    owner_role = str(program.quant_engineering.get("owner_role", "quant_engineer")).strip() or "quant_engineer"
    ownership_mode = str(program.quant_engineering.get("ownership_mode", "agent_owned")).strip() or "agent_owned"
    request_contract = {
        "owner_role": owner_role,
        "ownership_mode": ownership_mode,
        "requester_role": requester_role,
        "label_namespace": label_namespace,
        "namespace_root": namespace_root or label_namespace.split(".", 1)[0],
        "target_repo": target_repo,
        "data_sources": data_sources,
        "backfill_window": backfill_window,
        "backfill_days": backfill_days,
        "validation_contract": validation_contract,
        "approval_required": bool(program.quant_engineering.get("approval_required", True)),
    }
    normalized = dict(request)
    normalized["label_namespace"] = label_namespace
    normalized["target_repo"] = target_repo
    normalized["data_sources"] = data_sources
    normalized["owner_role"] = owner_role
    normalized["ownership_mode"] = ownership_mode
    normalized["request_contract"] = request_contract
    normalized["validation_contract"] = validation_contract
    return normalized


def normalize_indicator_approval_scope(*, request_row: Dict[str, Any], approval_scope: Dict[str, Any], program) -> Dict[str, Any]:
    request_contract = _json_load(request_row.get("request_contract_json") or request_row.get("request_contract"), {})
    request_validation = _json_load(
        request_row.get("validation_contract_json") or request_row.get("validation_contract"),
        default_validation_contract(program),
    )
    scope = dict(approval_scope)
    scope.setdefault("owner_role", request_row.get("owner_role") or request_contract.get("owner_role") or "quant_engineer")
    scope.setdefault("ownership_mode", request_row.get("ownership_mode") or request_contract.get("ownership_mode") or "agent_owned")
    scope.setdefault("label_namespace_prefix", request_contract.get("namespace_root") or str(request_row.get("label_namespace", "")).split(".", 1)[0])
    scope.setdefault("target_repo", request_row.get("target_repo"))
    scope.setdefault("max_backfill_days", int(program.quant_engineering.get("max_backfill_days", 30)))
    scope.setdefault("allowed_data_sources", _json_load(request_row.get("data_sources_json") or request_row.get("data_sources"), []))
    scope.setdefault("required_validation_checks", request_validation)
    scope["allowed_data_sources"] = [str(item) for item in scope.get("allowed_data_sources", []) if str(item).strip()]
    scope["required_validation_checks"] = [
        str(item) for item in scope.get("required_validation_checks", []) if str(item).strip()
    ]
    return scope


def validate_indicator_approval(*, request_row: Dict[str, Any], approval_scope: Dict[str, Any], program) -> Dict[str, Any]:
    scope = normalize_indicator_approval_scope(request_row=request_row, approval_scope=approval_scope, program=program)
    label_namespace = str(request_row.get("label_namespace", "")).strip()
    prefix = str(scope.get("label_namespace_prefix", "")).strip().rstrip(".")
    if prefix and not (label_namespace == prefix or label_namespace.startswith(f"{prefix}.")):
        raise RuntimeError(
            f"indicator request namespace '{label_namespace}' is outside approved prefix '{prefix}'"
        )
    owner_role = str(request_row.get("owner_role") or "").strip()
    if owner_role and scope.get("owner_role") and str(scope["owner_role"]).strip() != owner_role:
        raise RuntimeError(
            f"indicator request owner_role '{owner_role}' does not match approval owner_role '{scope['owner_role']}'"
        )
    ownership_mode = str(request_row.get("ownership_mode") or "").strip()
    if ownership_mode and scope.get("ownership_mode") and str(scope["ownership_mode"]).strip() != ownership_mode:
        raise RuntimeError(
            "indicator request ownership_mode "
            f"'{ownership_mode}' does not match approval ownership_mode '{scope['ownership_mode']}'"
        )
    target_repo = str(request_row.get("target_repo") or "").strip()
    approved_target = str(scope.get("target_repo") or "").strip()
    if approved_target and target_repo != approved_target:
        raise RuntimeError(
            f"indicator request target_repo '{target_repo}' does not match approved target_repo '{approved_target}'"
        )
    backfill_days = parse_backfill_window_days(request_row.get("backfill_window"))
    max_backfill_days = int(scope.get("max_backfill_days", 0) or 0)
    if backfill_days is not None and max_backfill_days and backfill_days > max_backfill_days:
        raise RuntimeError(
            f"indicator request backfill window '{request_row.get('backfill_window')}' exceeds approved max_backfill_days={max_backfill_days}"
        )
    request_sources = set(_json_load(request_row.get("data_sources_json") or request_row.get("data_sources"), []))
    allowed_sources = set(scope.get("allowed_data_sources", []))
    if allowed_sources and not request_sources.issubset(allowed_sources):
        raise RuntimeError(
            f"indicator request data sources {sorted(request_sources)} exceed approved sources {sorted(allowed_sources)}"
        )
    return scope


def validate_engineering_plan(*, engineer_output: Dict[str, Any], request_row: Dict[str, Any], program) -> Dict[str, Any]:
    if engineer_output.get("decision") != "plan":
        return {}
    request_key = str(request_row.get("request_key") or "").strip()
    plan_request_key = str(engineer_output.get("request_key") or "").strip()
    if request_key and plan_request_key != request_key:
        raise RuntimeError(
            f"quant engineer plan request_key '{plan_request_key}' does not match request '{request_key}'"
        )
    scope = validate_indicator_approval(
        request_row=request_row,
        approval_scope=_json_load(request_row.get("approval_scope_json") or request_row.get("approval_scope"), {}),
        program=program,
    )
    indicator_spec = engineer_output.get("indicator_spec") or {}
    plan_namespace = str(indicator_spec.get("label_namespace", "")).strip()
    request_namespace = str(request_row.get("label_namespace", "")).strip()
    if plan_namespace != request_namespace:
        raise RuntimeError(
            f"quant engineer plan namespace '{plan_namespace}' does not match approved request namespace '{request_namespace}'"
        )
    plan_owner_role = str(indicator_spec.get("owner_role", "")).strip()
    request_owner_role = str(request_row.get("owner_role") or "").strip()
    if request_owner_role and plan_owner_role != request_owner_role:
        raise RuntimeError(
            f"quant engineer plan owner_role '{plan_owner_role}' does not match request owner_role '{request_owner_role}'"
        )
    plan_ownership_mode = str(indicator_spec.get("ownership_mode", "")).strip()
    request_ownership_mode = str(request_row.get("ownership_mode") or "").strip()
    if request_ownership_mode and plan_ownership_mode != request_ownership_mode:
        raise RuntimeError(
            "quant engineer plan ownership_mode "
            f"'{plan_ownership_mode}' does not match request ownership_mode '{request_ownership_mode}'"
        )
    plan_target_repo = str(indicator_spec.get("target_repo", "")).strip()
    request_target_repo = str(request_row.get("target_repo") or "").strip()
    if request_target_repo and plan_target_repo != request_target_repo:
        raise RuntimeError(
            f"quant engineer plan target_repo '{plan_target_repo}' does not match request target_repo '{request_target_repo}'"
        )
    plan_backfill_days = parse_backfill_window_days(indicator_spec.get("backfill_window"))
    approved_backfill_days = int(scope.get("max_backfill_days", 0) or 0)
    if plan_backfill_days is not None and approved_backfill_days and plan_backfill_days > approved_backfill_days:
        raise RuntimeError(
            f"quant engineer plan backfill window '{indicator_spec.get('backfill_window')}' exceeds approved max_backfill_days={approved_backfill_days}"
        )
    plan_sources = set(indicator_spec.get("data_sources", []))
    approved_sources = set(scope.get("allowed_data_sources", []))
    if approved_sources and not plan_sources.issubset(approved_sources):
        raise RuntimeError(
            f"quant engineer plan data sources {sorted(plan_sources)} exceed approved sources {sorted(approved_sources)}"
        )
    plan_validation_contract = [
        str(item) for item in engineer_output.get("validation_contract", []) if str(item).strip()
    ]
    required_validation_checks = set(scope.get("required_validation_checks", []))
    if required_validation_checks and not required_validation_checks.issubset(set(plan_validation_contract)):
        raise RuntimeError(
            "quant engineer plan validation_contract is missing required checks: "
            + ", ".join(sorted(required_validation_checks.difference(plan_validation_contract)))
        )
    return {
        "approval_scope": scope,
        "validation_contract": plan_validation_contract,
    }
