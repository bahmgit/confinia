from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from confinia.cli import main
from confinia.process_leases import register_process_lease
from confinia.storage import Storage


class _ProgramStub:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.runtime = {
            "state_db_path": "state.sqlite",
            "process_lease_dir": "leases",
        }

    def resolve_path(self, relative: str) -> Path:
        return (self.root / relative).resolve()


def _record_role_execution(storage: Storage, run_id: str, role_name: str, root: Path, stem: str) -> None:
    prompt = root / f"{stem}_prompt.txt"
    output = root / f"{stem}_output.json"
    jsonl = root / f"{stem}.jsonl"
    stderr = root / f"{stem}.stderr"
    trace_events = root / f"{stem}.trace_events.json"
    for path, body in {
        prompt: "prompt",
        output: '{"ok": true}',
        jsonl: '{"type":"thread.started"}\n',
        stderr: "",
        trace_events: "[]\n",
    }.items():
        path.write_text(body, encoding="utf-8")
    storage.record_role_execution(
        run_id=run_id,
        role_name=role_name,
        case_key="case-1",
        metadata={
            "artifact_stem": stem,
            "model": "gpt-5.4",
            "reasoning_effort": "high",
            "approval_policy": "never",
            "sandbox_mode": "workspace-write",
            "web_search_enabled": True,
            "duration_sec": 12.5,
            "prompt_chars": 100,
            "jsonl_chars": 50,
            "stderr_chars": 0,
            "trace_event_count": 1,
            "command_count": 1,
            "web_search_count": 1,
            "agent_message_count": 0,
            "thread_id": f"thread-{stem}",
            "trace_sha256": f"trace-{stem}",
            "prompt_sha256": f"prompt-{stem}",
            "output_sha256": f"output-{stem}",
            "schema_path": "/tmp/schema.json",
            "runtime_profile": "openai_auth",
            "artifacts": {
                "prompt_path": str(prompt),
                "output_path": str(output),
                "jsonl_path": str(jsonl),
                "stderr_path": str(stderr),
                "trace_events_path": str(trace_events),
                "prompt_sha256": f"prompt-artifact-{stem}",
                "output_sha256": f"output-artifact-{stem}",
                "jsonl_sha256": f"jsonl-artifact-{stem}",
                "stderr_sha256": f"stderr-artifact-{stem}",
                "trace_events_sha256": f"trace-events-artifact-{stem}",
            },
            "trace_events": [
                {
                    "event_index": 1,
                    "event_type": "thread.started",
                    "item_id": None,
                    "item_type": None,
                    "status": None,
                    "command_text": None,
                    "query_text": None,
                    "message_excerpt": None,
                    "exit_code": None,
                    "aggregated_output_excerpt": None,
                    "raw_event": {"type": "thread.started"},
                }
            ],
        },
    )


class RunRolesCliTests(unittest.TestCase):
    def test_run_roles_reports_live_and_executed_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _ProgramStub(root)
            program_path = root / "program.toml"
            program_path.write_text("", encoding="utf-8")
            state_db = root / "state.sqlite"
            run_dir = root / "runs" / "run-1"
            run_dir.mkdir(parents=True, exist_ok=True)
            storage = Storage(state_db)
            try:
                storage.record_run_start("run-1", run_dir, "packet", {"classification": "wake"})
                _record_role_execution(storage, "run-1", "flow_scout", root, "flow__done")
            finally:
                storage.close()
            register_process_lease(
                lease_root=root / "leases",
                owner_kind="run",
                owner_key="run-1",
                role_name="chief_strategist",
                artifact_stem="chief__live",
                pid=1234,
                cmd=["python", "-m", "confinia.cli"],
                run_dir=run_dir,
            )

            json_buf = io.StringIO()
            json_argv = [
                "confinia",
                "run",
                "roles",
                "--runtime",
                str(program_path),
                "--run-id",
                "run-1",
                "--format",
                "json",
            ]
            with patch("confinia.cli.load_program", return_value=program), \
                patch("confinia.mandates.load_program", return_value=program), \
                patch("confinia.cli._maybe_bootstrap_runtime_env", return_value=None), \
                patch("confinia.cli.state_db_path", return_value=state_db), \
                patch("confinia.mandates.state_db_path", return_value=state_db), \
                patch.object(sys, "argv", json_argv), \
                redirect_stdout(json_buf):
                main()

            payload = json.loads(json_buf.getvalue())
            self.assertEqual(payload["run_id"], "run-1")
            self.assertEqual(payload["current_role_name"], "chief_strategist")
            self.assertEqual(payload["live_role_count"], 1)
            self.assertEqual(payload["live_roles"][0]["artifact_stem"], "chief__live")
            self.assertEqual(payload["executed_role_count"], 1)
            self.assertEqual(payload["executed_roles"][0]["role_name"], "flow_scout")
            self.assertEqual(payload["unique_role_names"], ["flow_scout"])

            text_buf = io.StringIO()
            text_argv = [
                "confinia",
                "run",
                "roles",
                "--runtime",
                str(program_path),
                "--run-id",
                "run-1",
            ]
            with patch("confinia.cli.load_program", return_value=program), \
                patch("confinia.mandates.load_program", return_value=program), \
                patch("confinia.cli._maybe_bootstrap_runtime_env", return_value=None), \
                patch("confinia.cli.state_db_path", return_value=state_db), \
                patch("confinia.mandates.state_db_path", return_value=state_db), \
                patch.object(sys, "argv", text_argv), \
                redirect_stdout(text_buf):
                main()

            rendered = text_buf.getvalue()
            self.assertIn("Run Roles | run-1", rendered)
            self.assertIn("Live:", rendered)
            self.assertIn("chief_strategist", rendered)
            self.assertIn("Executed:", rendered)
            self.assertIn("flow_scout", rendered)
