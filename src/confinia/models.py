from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass(frozen=True)
class TriggerDecision:
    run_full_cycle: bool
    reasons: List[str]
    classification: str
    recommended_sleep_seconds: int
    material_wake: bool
    price_change_bps: float | None
    options_iv_change: float | None
    macro_changed: bool
    position_changed: bool
    active_hypothesis_pressure: bool
    indicator_state_changed: bool
    options_surface_changed: bool
    flow_regime_changed: bool
    due_hypotheses: int
    due_docket_items: int
    event_types: List[str]
    material_event_types: List[str]
    review_event_types: List[str]
    severity: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "run_full_cycle": self.run_full_cycle,
            "reasons": self.reasons,
            "classification": self.classification,
            "recommended_sleep_seconds": self.recommended_sleep_seconds,
            "material_wake": self.material_wake,
            "price_change_bps": self.price_change_bps,
            "options_iv_change": self.options_iv_change,
            "macro_changed": self.macro_changed,
            "position_changed": self.position_changed,
            "active_hypothesis_pressure": self.active_hypothesis_pressure,
            "indicator_state_changed": self.indicator_state_changed,
            "options_surface_changed": self.options_surface_changed,
            "flow_regime_changed": self.flow_regime_changed,
            "due_hypotheses": self.due_hypotheses,
            "due_docket_items": self.due_docket_items,
            "event_types": self.event_types,
            "material_event_types": self.material_event_types,
            "review_event_types": self.review_event_types,
            "severity": self.severity,
        }
