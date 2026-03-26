import json
import unittest

from confinia.util import clip_text, compact_json_text


class UtilPromptRenderingTests(unittest.TestCase):
    def test_clip_text_preserves_tail_context(self) -> None:
        text = "head-" + ("x" * 80) + "-tail"
        clipped = clip_text(text, 72, "sample")
        self.assertIn("sample", clipped)
        self.assertIn("head-", clipped)
        self.assertIn("-tail", clipped)

    def test_compact_json_text_returns_valid_json_with_omission_note(self) -> None:
        payload = {"items": [{"idx": idx, "value": f"v{idx}"} for idx in range(20)]}
        rendered = compact_json_text(payload, 240, "payload")
        parsed = json.loads(rendered)
        self.assertIn("items", parsed)
        self.assertTrue(any(isinstance(item, dict) and "_prompt_note" in item for item in parsed["items"]))

    def test_compact_json_text_falls_back_to_excerpt_when_budget_is_tiny(self) -> None:
        payload = {"blob": "x" * 2000}
        rendered = compact_json_text(payload, 180, "payload")
        parsed = json.loads(rendered)
        self.assertTrue(parsed.get("_prompt_compacted"))
        self.assertEqual(parsed.get("_label"), "payload")


if __name__ == "__main__":
    unittest.main()
