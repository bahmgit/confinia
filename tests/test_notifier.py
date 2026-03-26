import unittest

from confinia.notifier import DEFAULT_EVENT_TYPES, _enabled_event_types, _format_event_message


class NotifierTests(unittest.TestCase):
    def test_default_event_types_cover_operator_review_paths(self) -> None:
        self.assertIn("operator_review_required", DEFAULT_EVENT_TYPES)
        self.assertIn("operator_ping", DEFAULT_EVENT_TYPES)
        self.assertIn("action_proposed", DEFAULT_EVENT_TYPES)
        self.assertIn("cycle_failed", DEFAULT_EVENT_TYPES)

    def test_enabled_event_types_uses_configured_allowlist(self) -> None:
        enabled = _enabled_event_types({"event_types": ["operator_review_required", "action_proposed"]})
        self.assertEqual(enabled, {"operator_review_required", "action_proposed"})

    def test_format_operator_review_required_message(self) -> None:
        text = _format_event_message(
            {
                "event_type": "operator_review_required",
                "title": "Alpha Lab Promotions Need Review | Continuous alpha lab research",
                "run_id": "run-1",
                "created_at_utc": "2026-03-24T12:00:00Z",
                "body_markdown": "Promotion count: 2\n\nTop promotions:\n- moving_anchor 1h from_above",
                "payload": {
                    "operator_review_kind": "alpha_lab_promotion_review",
                    "research_key": "research-1",
                    "promotion_count": 2,
                },
            }
        )
        self.assertIn("Confinia [REVIEW]", text)
        self.assertIn("kind=alpha_lab_promotion_review", text)
        self.assertIn("research=research-1", text)
        self.assertIn("promotions=2", text)


if __name__ == "__main__":
    unittest.main()
