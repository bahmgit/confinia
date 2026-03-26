from __future__ import annotations

from typing import Any, Dict, List, Mapping


RULE_KINDS = {
    "proposal_outcome",
    "proposal_presence",
    "research_job",
    "event_log",
    "price_threshold",
}

SUBJECT_SCOPES = {"run", "case", "hypothesis"}

COUNT_OPERATORS = {"count_gte", "count_lte"}
PRESENCE_OPERATORS = COUNT_OPERATORS | {"hit_is_true", "hit_is_false"}
PROPOSAL_OUTCOME_OPERATORS = {
    "signed_return_gte",
    "signed_return_lte",
    "hit_is_true",
    "hit_is_false",
}
PRICE_THRESHOLD_OPERATORS = {"close_gte", "close_lte", "high_gte", "low_lte"}
RESEARCH_JOB_METRICS = {"completed", "failed", "cancelled", "running", "queued", "total"}


def _optional_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _required_text(value: Any, *, field: str) -> str:
    text = _optional_text(value)
    if text is None:
        raise ValueError(f"settlement rule requires {field}")
    return text


def _optional_int(value: Any, *, field: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"settlement rule field {field} must be an integer") from exc
    if parsed < 0:
        raise ValueError(f"settlement rule field {field} must be non-negative")
    return parsed


def _optional_float(value: Any, *, field: str) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"settlement rule field {field} must be numeric") from exc


def normalize_settlement_rule(rule: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(rule, Mapping):
        raise ValueError("settlement rules must be objects")
    rule_kind = _required_text(rule.get("rule_kind"), field="rule_kind")
    if rule_kind not in RULE_KINDS:
        raise ValueError(f"unsupported settlement rule_kind: {rule_kind}")
    subject_scope = _required_text(rule.get("subject_scope"), field="subject_scope")
    if subject_scope not in SUBJECT_SCOPES:
        raise ValueError(f"unsupported settlement subject_scope: {subject_scope}")
    operator = _required_text(rule.get("operator"), field="operator")
    subject_ref = _optional_text(rule.get("subject_ref"))
    threshold = _optional_float(rule.get("threshold"), field="threshold")
    min_confidence = _optional_float(rule.get("min_confidence"), field="min_confidence")
    if min_confidence is not None and not 0.0 <= min_confidence <= 1.0:
        raise ValueError("settlement rule min_confidence must be between 0 and 1")
    horizon_hours = _optional_int(rule.get("horizon_hours"), field="horizon_hours")
    deadline_utc = _optional_text(rule.get("deadline_utc"))
    metric = _optional_text(rule.get("metric"))
    job_kind = _optional_text(rule.get("job_kind"))
    event_type = _optional_text(rule.get("event_type"))
    severity = _optional_text(rule.get("severity"))
    source = _optional_text(rule.get("source"))
    market = _optional_text(rule.get("market"))
    symbol = _optional_text(rule.get("symbol"))
    interval = _optional_text(rule.get("interval"))

    if rule_kind == "proposal_outcome":
        if operator not in PROPOSAL_OUTCOME_OPERATORS:
            raise ValueError(f"unsupported proposal_outcome operator: {operator}")
        if operator.startswith("signed_return_") and threshold is None:
            raise ValueError("proposal_outcome signed_return operators require threshold")
    elif rule_kind == "proposal_presence":
        if operator not in PRESENCE_OPERATORS:
            raise ValueError(f"unsupported proposal_presence operator: {operator}")
        if operator in COUNT_OPERATORS and threshold is None:
            raise ValueError("proposal_presence requires threshold")
        if operator in {"hit_is_true", "hit_is_false"}:
            threshold = None
    elif rule_kind == "research_job":
        if operator not in COUNT_OPERATORS:
            raise ValueError(f"unsupported research_job operator: {operator}")
        if threshold is None:
            raise ValueError("research_job requires threshold")
        if metric not in RESEARCH_JOB_METRICS:
            raise ValueError("research_job requires a supported metric")
    elif rule_kind == "event_log":
        if operator not in COUNT_OPERATORS:
            raise ValueError(f"unsupported event_log operator: {operator}")
        if threshold is None:
            raise ValueError("event_log requires threshold")
        if not event_type:
            raise ValueError("event_log requires event_type")
    elif rule_kind == "price_threshold":
        if operator not in PRICE_THRESHOLD_OPERATORS:
            raise ValueError(f"unsupported price_threshold operator: {operator}")
        if threshold is None:
            raise ValueError("price_threshold requires threshold")
        if not source or not market or not symbol or not interval:
            raise ValueError("price_threshold requires source, market, symbol, and interval")
        if horizon_hours is None and deadline_utc is None:
            raise ValueError("price_threshold requires horizon_hours or deadline_utc")

    return {
        "rule_kind": rule_kind,
        "subject_scope": subject_scope,
        "subject_ref": subject_ref,
        "operator": operator,
        "threshold": threshold,
        "min_confidence": min_confidence,
        "horizon_hours": horizon_hours,
        "deadline_utc": deadline_utc,
        "metric": metric,
        "job_kind": job_kind,
        "event_type": event_type,
        "severity": severity,
        "source": source,
        "market": market,
        "symbol": symbol,
        "interval": interval,
    }


def normalize_settlement_rules(rules: Any) -> List[Dict[str, Any]]:
    if rules in (None, ""):
        return []
    if not isinstance(rules, list):
        raise ValueError("settlement_rules must be a list")
    normalized: List[Dict[str, Any]] = []
    for rule in rules:
        payload = normalize_settlement_rule(rule)
        if payload not in normalized:
            normalized.append(payload)
    return normalized


def normalize_forecast_contract(contract: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(contract, Mapping):
        raise ValueError("forecast contract must be an object")
    normalized = dict(contract)
    linked_criteria = [str(item).strip() for item in list(contract.get("linked_criteria") or []) if str(item).strip()]
    settlement_rules = normalize_settlement_rules(contract.get("settlement_rules") or [])
    if not settlement_rules:
        raise ValueError("forecast contract must include at least one settlement_rule")
    normalized["linked_criteria"] = linked_criteria
    normalized["settlement_rules"] = settlement_rules
    normalized["settlement_deadline_utc"] = _optional_text(contract.get("settlement_deadline_utc"))
    normalized["hypothesis_key"] = _optional_text(contract.get("hypothesis_key"))
    normalized["owner_role"] = _required_text(contract.get("owner_role"), field="owner_role")
    normalized["contract_kind"] = _required_text(contract.get("contract_kind"), field="contract_kind")
    normalized["question"] = _required_text(contract.get("question"), field="question")
    normalized["prediction"] = _required_text(contract.get("prediction"), field="prediction")
    normalized["settlement_basis"] = _required_text(contract.get("settlement_basis"), field="settlement_basis")
    normalized["confidence"] = _optional_float(contract.get("confidence"), field="confidence") or 0.0
    if not 0.0 <= normalized["confidence"] <= 1.0:
        raise ValueError("forecast contract confidence must be between 0 and 1")
    return normalized


def settlement_rule_summary(rule: Mapping[str, Any]) -> str:
    kind = str(rule.get("rule_kind") or "")
    scope = str(rule.get("subject_scope") or "")
    ref = str(rule.get("subject_ref") or "current")
    operator = str(rule.get("operator") or "")
    threshold = rule.get("threshold")
    if kind == "proposal_outcome":
        horizon = rule.get("horizon_hours")
        suffix = f" h={horizon}" if horizon else ""
        if threshold is None:
            return f"{kind}:{scope}:{ref}:{operator}{suffix}"
        return f"{kind}:{scope}:{ref}:{operator}:{threshold}{suffix}"
    if kind in {"proposal_presence", "event_log", "research_job"}:
        metric = f":{rule.get('metric')}" if rule.get("metric") else ""
        source = f":{rule.get('event_type') or rule.get('job_kind')}" if rule.get("event_type") or rule.get("job_kind") else ""
        if threshold is None:
            return f"{kind}:{scope}:{ref}{metric}{source}:{operator}"
        return f"{kind}:{scope}:{ref}{metric}{source}:{operator}:{threshold}"
    if kind == "price_threshold":
        return (
            f"{kind}:{rule.get('source')}:{rule.get('market')}:{rule.get('symbol')}:{rule.get('interval')}:"
            f"{operator}:{threshold}"
        )
    return f"{kind}:{scope}:{ref}:{operator}"
