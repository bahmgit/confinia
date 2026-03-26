from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confinia.config import load_program
from confinia.control_plane import build_control_payload, open_control_plane, publish_control_plane, render_control_plane_html
from confinia.storage import Storage


class ControlPlaneTests(unittest.TestCase):
    def test_build_and_publish_control_plane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            run_dir = root / "var" / "confinia" / "runs" / "run_1"
            run_dir.mkdir(parents=True)
            storage.record_run_start("run_1", run_dir, "packet", {"classification": "wake"})
            storage.record_run_complete("run_1", "completed", "monitor", 900, "summary")
            storage.upsert_case(
                run_id="run_1",
                case_key="domain::packet_freshness",
                case_kind="packet_freshness",
                title="Packet Freshness",
                summary="Packet needs review.",
                scope={},
                source_event_types=["packet"],
                linked_hypotheses=[],
                priority=5,
                status="watch",
                confidence=0.7,
                novelty=0.2,
                urgency=0.8,
                owner_role="chief_strategist",
                case_thesis="Freshness not yet confirmed.",
                next_wake_at_utc="2026-03-24T12:00:00Z",
                last_decision="monitor",
            )
            storage.record_operator_review_required(
                run_id="run_1",
                title="Operator review",
                body_markdown="Please review the sleeve.",
                review_kind="alpha_lab_promotion_review",
                payload={"sleeve_id": "sleeve-1"},
                case_key="domain::packet_freshness",
            )
            repo_root = Path(__file__).resolve().parents[1]
            program_path = repo_root / "ops" / "confinia" / "config" / "program.example.toml"
            program = load_program(program_path)
            with patch("confinia.control_plane.runtime_health", return_value={"ok": True, "profiles": [{"profile_name": "openai_auth", "ok": True}]}):
                payload = build_control_payload(
                    storage=storage,
                    program=program,
                    runtime_program_path=program_path,
                    services_snapshot={
                        "services": [{"name": "confinia", "status": "running", "ok": True}],
                        "research_worker": {"queue": {"active": []}, "status": "idle"},
                    },
                    doctor_snapshot={"ok": True, "issues": []},
                    policy={
                        "default_model": "gpt-5.4",
                        "default_reasoning_effort": "high",
                        "web_search_enabled": True,
                        "web_search_roles": "chief_strategist",
                        "role_overrides": {},
                    },
                )
            self.assertEqual(payload["summary"]["active_case_count"], 1)
            self.assertEqual(len(payload["review_queue"]), 1)
            self.assertGreaterEqual(len(payload["graphs"]["runtime"]["nodes"]), 2)
            self.assertGreaterEqual(len(payload["graphs"]["institution"]["nodes"]), 1)
            html = render_control_plane_html(payload)
            self.assertIn("Review Queue", html)
            self.assertIn("Runtime And Sources", html)
            links = publish_control_plane(site_root=root / "site", payload=payload)
            self.assertTrue((root / "site" / links["control_index"]).exists())
            self.assertTrue((root / "site" / links["control_manifest"]).exists())
            self.assertTrue((root / "site" / links["runtime_graph"]).exists())
            self.assertTrue((root / "site" / links["institution_graph"]).exists())

    @patch("confinia.control_plane.webbrowser.open")
    def test_open_control_plane_uses_browser(self, open_mock) -> None:
        open_control_plane(Path("/tmp/control/index.html"))
        open_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
