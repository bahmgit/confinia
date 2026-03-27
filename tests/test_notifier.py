import json
import unittest
from unittest.mock import patch

from confinia.notifier import DEFAULT_EVENT_TYPES, _discover_chat_id, _enabled_event_types, _format_event_message


class _FakeResponse:
    def __init__(self, payload: dict, *, status: int = 200) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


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

    def test_discover_chat_id_uses_latest_message_chat(self) -> None:
        payload = {
            "ok": True,
            "result": [
                {"update_id": 1, "message": {"chat": {"id": 101}}},
                {"update_id": 2, "edited_message": {"chat": {"id": 202}}},
            ],
        }
        with patch("urllib.request.urlopen", return_value=_FakeResponse(payload)):
            chat_id, error = _discover_chat_id("token", 10.0)
        self.assertEqual(chat_id, "202")
        self.assertEqual(error, "")


if __name__ == "__main__":
    unittest.main()
