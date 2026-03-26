import io
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import confinia.codex as codex_module
from confinia.codex import _exec_codex_command, _normalize_trace_events, _trace_metrics, run_codex_role


class CodexRoleArtifactsTest(unittest.TestCase):
    def setUp(self) -> None:
        codex_module._MODEL_USAGE_BACKOFF_UNTIL.clear()

    def test_exec_codex_command_kills_process_group_on_timeout(self) -> None:
        class FakeProc:
            pid = 4321
            returncode = -9

            def communicate(self, input=None, timeout=None):
                if timeout is not None:
                    raise __import__('subprocess').TimeoutExpired(cmd='codex', timeout=timeout)
                return b'', b''

        with patch('subprocess.Popen', return_value=FakeProc()) as popen_mock, patch('os.killpg') as killpg_mock:
            with self.assertRaises(__import__('subprocess').TimeoutExpired):
                _exec_codex_command(cmd=['codex'], prompt_text='x', timeout_sec=1)

        popen_mock.assert_called_once()
        killpg_mock.assert_called_once_with(4321, __import__('signal').SIGKILL)

    def test_exec_codex_command_allows_no_timeout(self) -> None:
        class FakeProc:
            pid = 9876
            returncode = 0

            def __init__(self):
                self.seen_timeout = "unset"

            def communicate(self, input=None, timeout=None):
                self.seen_timeout = timeout
                return b"{}", b""

        fake = FakeProc()
        with patch("subprocess.Popen", return_value=fake):
            stdout, stderr, returncode = _exec_codex_command(cmd=["codex"], prompt_text="x", timeout_sec=0)

        self.assertEqual(stdout, b"{}")
        self.assertEqual(stderr, b"")
        self.assertEqual(returncode, 0)
        self.assertIsNone(fake.seen_timeout)

    def test_exec_codex_command_streams_live_artifacts_when_paths_provided(self) -> None:
        class FakeProc:
            pid = 9753
            returncode = 0

            def __init__(self) -> None:
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO(b'{"type":"thread.started","thread_id":"thread-1"}\n')
                self.stderr = io.BytesIO(b"warning-line\n")
                self.seen_timeout = "unset"

            def wait(self, timeout=None):
                self.seen_timeout = timeout
                return self.returncode

            def poll(self):
                return self.returncode

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stdout_path = root / "live.jsonl"
            stderr_path = root / "live.stderr.txt"
            fake = FakeProc()
            with patch("subprocess.Popen", return_value=fake):
                stdout, stderr, returncode = _exec_codex_command(
                    cmd=["codex"],
                    prompt_text="x",
                    timeout_sec=0,
                    stdout_path=stdout_path,
                    stderr_path=stderr_path,
                )
            self.assertEqual(stdout_path.read_text(encoding="utf-8"), '{"type":"thread.started","thread_id":"thread-1"}\n')
            self.assertEqual(stderr_path.read_text(encoding="utf-8"), "warning-line\n")

        self.assertEqual(returncode, 0)
        self.assertEqual(stdout, b'{"type":"thread.started","thread_id":"thread-1"}\n')
        self.assertEqual(stderr, b"warning-line\n")
        self.assertIsNone(fake.seen_timeout)

    def test_exec_codex_command_reaps_process_group_on_interrupt(self) -> None:
        class FakeProc:
            pid = 2468
            returncode = -15

            def communicate(self, input=None, timeout=None):
                raise KeyboardInterrupt()

        with patch("subprocess.Popen", return_value=FakeProc()) as popen_mock, patch("os.killpg") as killpg_mock:
            with self.assertRaises(KeyboardInterrupt):
                _exec_codex_command(cmd=["codex"], prompt_text="x", timeout_sec=0)

        popen_mock.assert_called_once()
        killpg_mock.assert_called_once_with(2468, __import__("signal").SIGKILL)

    def test_round_qualified_artifacts_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": '{"type":"object","additionalProperties":false,"properties":{"ok":{"type":"boolean"}},"required":["ok"]}',
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                out_path = Path(cmd[cmd.index('-o') + 1])
                out_path.write_text('{"ok": true}', encoding='utf-8')
                stdout = b'{"type":"thread.started","thread_id":"thread-123"}\n'
                return stdout, b'', 0

            with patch('confinia.codex._exec_codex_command', side_effect=fake_exec):
                data, meta = run_codex_role(
                    repo_root=root,
                    role_name='macro_scout',
                    artifact_stem='round2__macro_scout',
                    system_prompt_path=root / 'system.md',
                    role_prompt_path=root / 'role.md',
                    research_program_path=root / 'research.md',
                    schema_path=root / 'schema.json',
                    model='gpt-5.4',
                    reasoning_effort='xhigh',
                    approval_policy='never',
                    sandbox_mode='read-only',
                    web_search_enabled=False,
                    js_repl_node_path=None,
                    run_dir=run_dir,
                    context_sections=[],
                    prompt_limits={},
                    timeout_sec=60,
                )

        self.assertEqual(data, {'ok': True})
        self.assertEqual(meta['artifact_stem'], 'round2__macro_scout')
        self.assertGreaterEqual(meta['duration_sec'], 0.0)
        self.assertGreater(meta['prompt_chars'], 0)
        self.assertTrue(meta['artifacts']['prompt_path'].endswith('round2__macro_scout_prompt.txt'))
        self.assertTrue(meta['artifacts']['output_path'].endswith('round2__macro_scout.json'))
        self.assertTrue(meta['artifacts']['jsonl_path'].endswith('round2__macro_scout.jsonl'))
        self.assertTrue(meta['artifacts']['stderr_path'].endswith('round2__macro_scout.stderr.txt'))
        self.assertTrue(meta['artifacts']['trace_events_path'].endswith('round2__macro_scout.trace_events.json'))
        self.assertEqual(meta['trace_event_count'], 1)
        self.assertEqual(meta['command_count'], 0)
        self.assertEqual(meta['web_search_count'], 0)
        self.assertEqual(meta['agent_message_count'], 0)
        self.assertEqual(meta['trace_events'][0]['event_type'], 'thread.started')

    def test_run_codex_role_reports_jsonl_error_when_schema_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": json.dumps(
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"ok": {"type": "boolean"}},
                        "required": ["ok"],
                    }
                ),
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                out_path = Path(cmd[cmd.index("-o") + 1])
                out_path.write_text("", encoding="utf-8")
                stdout = "\n".join(
                    [
                        json.dumps({"type": "thread.started", "thread_id": "thread-123"}),
                        json.dumps(
                            {
                                "type": "error",
                                "message": (
                                    '{"type":"error","error":{"type":"invalid_request_error",'
                                    '"code":"invalid_json_schema","message":"schema rejected"}}'
                                ),
                            }
                        ),
                    ]
                ).encode("utf-8")
                return stdout, b"Warning: no last agent message", 1

            with patch("confinia.codex._exec_codex_command", side_effect=fake_exec):
                with self.assertRaisesRegex(RuntimeError, "invalid_json_schema"):
                    run_codex_role(
                        repo_root=root,
                        role_name="research_editor",
                        artifact_stem="case_editor_1__research_editor",
                        system_prompt_path=root / "system.md",
                        role_prompt_path=root / "role.md",
                        research_program_path=root / "research.md",
                        schema_path=root / "schema.json",
                        model="gpt-5.4",
                        reasoning_effort="xhigh",
                        approval_policy="never",
                        sandbox_mode="read-only",
                        web_search_enabled=False,
                        js_repl_node_path=None,
                        run_dir=run_dir,
                        context_sections=[],
                        prompt_limits={},
                        timeout_sec=60,
                    )

    def test_run_codex_role_reports_signal_termination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": json.dumps(
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"ok": {"type": "boolean"}},
                        "required": ["ok"],
                    }
                ),
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                return b'{"type":"thread.started","thread_id":"thread-123"}\n', b"", -15

            with patch("confinia.codex._exec_codex_command", side_effect=fake_exec):
                with self.assertRaisesRegex(RuntimeError, "terminated by SIGTERM"):
                    run_codex_role(
                        repo_root=root,
                        role_name="analysis_worker",
                        artifact_stem="analysis_job",
                        system_prompt_path=root / "system.md",
                        role_prompt_path=root / "role.md",
                        research_program_path=root / "research.md",
                        schema_path=root / "schema.json",
                        model="gpt-5.4",
                        reasoning_effort="xhigh",
                        approval_policy="never",
                        sandbox_mode="read-only",
                        web_search_enabled=False,
                        js_repl_node_path=None,
                        run_dir=run_dir,
                        context_sections=[],
                        prompt_limits={},
                        timeout_sec=60,
                    )

    def test_run_codex_role_skips_usage_limited_primary_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": '{"type":"object","additionalProperties":false,"properties":{"ok":{"type":"boolean"}},"required":["ok"]}',
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            calls = []

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                model = cmd[cmd.index("--model") + 1]
                calls.append(model)
                out_path = Path(cmd[cmd.index("-o") + 1])
                if model == "spark":
                    stdout = "\n".join(
                        [
                            json.dumps({"type": "thread.started", "thread_id": "thread-spark"}),
                            json.dumps({"type": "error", "message": "You've hit your usage limit for Spark. Try again at tomorrow."}),
                            json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit for Spark. Try again at tomorrow."}}),
                        ]
                    ).encode("utf-8")
                    out_path.write_text("", encoding="utf-8")
                    return stdout, b"", 1
                out_path.write_text('{"ok": true}', encoding="utf-8")
                return b'{"type":"thread.started","thread_id":"thread-fallback"}\n', b"", 0

            with patch("confinia.codex._exec_codex_command", side_effect=fake_exec):
                data, meta = run_codex_role(
                    repo_root=root,
                    role_name="analysis_worker",
                    artifact_stem="analysis_job",
                    system_prompt_path=root / "system.md",
                    role_prompt_path=root / "role.md",
                    research_program_path=root / "research.md",
                    schema_path=root / "schema.json",
                    model="spark",
                    fallback_models=("fallback",),
                    reasoning_effort="high",
                    approval_policy="never",
                    sandbox_mode="read-only",
                    web_search_enabled=False,
                    js_repl_node_path=None,
                    run_dir=run_dir,
                    context_sections=[],
                    prompt_limits={},
                    timeout_sec=60,
                )
                self.assertEqual(data, {"ok": True})
                self.assertEqual(meta["attempted_models"], ["spark", "fallback"])

                calls.clear()
                data2, meta2 = run_codex_role(
                    repo_root=root,
                    role_name="analysis_worker",
                    artifact_stem="analysis_job_2",
                    system_prompt_path=root / "system.md",
                    role_prompt_path=root / "role.md",
                    research_program_path=root / "research.md",
                    schema_path=root / "schema.json",
                    model="spark",
                    fallback_models=("fallback",),
                    reasoning_effort="high",
                    approval_policy="never",
                    sandbox_mode="read-only",
                    web_search_enabled=False,
                    js_repl_node_path=None,
                    run_dir=run_dir,
                    context_sections=[],
                    prompt_limits={},
                    timeout_sec=60,
                )
                self.assertEqual(data2, {"ok": True})
                self.assertEqual(meta2["attempted_models"], ["fallback"])
                self.assertEqual(calls, ["fallback"])

    def test_run_codex_role_falls_back_when_usage_limited_attempt_returns_empty_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": '{"type":"object","additionalProperties":false,"properties":{"ok":{"type":"boolean"}},"required":["ok"]}',
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            calls = []

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                model = cmd[cmd.index("--model") + 1]
                calls.append(model)
                out_path = Path(cmd[cmd.index("-o") + 1])
                if model == "spark":
                    out_path.write_text("", encoding="utf-8")
                    stdout = "\n".join(
                        [
                            json.dumps({"type": "thread.started", "thread_id": "thread-spark"}),
                            json.dumps({"type": "error", "message": "You've hit your usage limit for Spark. Try again at tomorrow."}),
                            json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit for Spark. Try again at tomorrow."}}),
                        ]
                    ).encode("utf-8")
                    return stdout, b"Warning: no last agent message", 0
                out_path.write_text('{"ok": true}', encoding="utf-8")
                return b'{"type":"thread.started","thread_id":"thread-fallback"}\n', b"", 0

            with patch("confinia.codex._exec_codex_command", side_effect=fake_exec):
                data, meta = run_codex_role(
                    repo_root=root,
                    role_name="flow_scout",
                    artifact_stem="flow_job",
                    system_prompt_path=root / "system.md",
                    role_prompt_path=root / "role.md",
                    research_program_path=root / "research.md",
                    schema_path=root / "schema.json",
                    model="spark",
                    fallback_models=("fallback",),
                    reasoning_effort="high",
                    approval_policy="never",
                    sandbox_mode="read-only",
                    web_search_enabled=False,
                    js_repl_node_path=None,
                    run_dir=run_dir,
                    context_sections=[],
                    prompt_limits={},
                    timeout_sec=60,
                )

        self.assertEqual(data, {"ok": True})
        self.assertEqual(meta["attempted_models"], ["spark", "fallback"])
        self.assertEqual(calls, ["spark", "fallback"])

    def test_run_codex_role_retries_same_model_after_schema_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            for name, body in {
                "system.md": "system",
                "role.md": "role",
                "research.md": "research",
                "schema.json": '{"type":"object","additionalProperties":false,"properties":{"ok":{"type":"boolean"}},"required":["ok"]}',
            }.items():
                (root / name).write_text(body, encoding="utf-8")

            prompts = []
            call_count = {"value": 0}

            def fake_exec(*, cmd, prompt_text, timeout_sec, env=None, **_kwargs):
                call_count["value"] += 1
                prompts.append(prompt_text)
                out_path = Path(cmd[cmd.index("-o") + 1])
                if call_count["value"] == 1:
                    out_path.write_text('{"nope": true}', encoding="utf-8")
                else:
                    out_path.write_text('{"ok": true}', encoding="utf-8")
                return b'{"type":"thread.started","thread_id":"thread-123"}\n', b"", 0

            with patch("confinia.codex._exec_codex_command", side_effect=fake_exec):
                data, meta = run_codex_role(
                    repo_root=root,
                    role_name="analysis_worker",
                    artifact_stem="analysis_job",
                    system_prompt_path=root / "system.md",
                    role_prompt_path=root / "role.md",
                    research_program_path=root / "research.md",
                    schema_path=root / "schema.json",
                    model="gpt-5.4",
                    reasoning_effort="high",
                    approval_policy="never",
                    sandbox_mode="read-only",
                    web_search_enabled=False,
                    js_repl_node_path=None,
                    run_dir=run_dir,
                    context_sections=[],
                    prompt_limits={},
                    timeout_sec=60,
                )

        self.assertEqual(data, {"ok": True})
        self.assertEqual(meta["attempted_models"], ["gpt-5.4"])
        self.assertEqual(call_count["value"], 2)
        self.assertIn("STRUCTURED OUTPUT RECOVERY", prompts[-1])

    def test_trace_metrics_aggregate_stream_lag_warnings(self) -> None:
        jsonl_text = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "thread-123"}),
                json.dumps({"type": "error", "message": "in-process app-server event stream lagged; dropped 12 events"}),
                json.dumps({"type": "error", "message": "in-process app-server event stream lagged; dropped 8 events"}),
                json.dumps(
                    {
                        "type": "turn.item.completed",
                        "item": {
                            "id": "cmd-1",
                            "type": "command_execution",
                            "status": "completed",
                            "command": "echo ok",
                            "aggregated_output": "ok",
                        },
                    }
                ),
            ]
        )

        trace_events = _normalize_trace_events(jsonl_text)
        warning_events = [item for item in trace_events if item.get("item_type") == "trace_stream_warning"]
        self.assertEqual(len(warning_events), 1)
        self.assertEqual(warning_events[0]["warning_count"], 2)
        self.assertEqual(warning_events[0]["dropped_event_count"], 20)

        metrics = _trace_metrics(trace_events)
        self.assertEqual(metrics["trace_warning_count"], 2)
        self.assertEqual(metrics["trace_dropped_event_count"], 20)
        self.assertEqual(metrics["trace_integrity_state"], "degraded")


if __name__ == '__main__':
    unittest.main()
