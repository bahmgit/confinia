from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import URLError

from confinia.agent_runtime import resolve_runtime_profile, run_agent_role, runtime_health, runtime_routing_rows


class _ProgramStub:
    def __init__(self) -> None:
        self.agent_runtime = {
            "default_backend": "codex_cli",
            "default_profile": "remote",
            "profiles": {
                "remote": {
                    "backend": "codex_cli",
                    "provider_mode": "openai_auth",
                    "codex_bin": "codex",
                    "model": "gpt-5.4",
                },
                "local": {
                    "backend": "codex_cli",
                    "provider_mode": "oss",
                    "codex_bin": "codex",
                    "oss_provider": "ollama",
                    "base_url": "http://127.0.0.1:11434",
                    "model": "qwen3-coder",
                },
                "compat": {
                    "backend": "codex_cli",
                    "provider_mode": "openai_compatible",
                    "provider_id": "compat",
                    "base_url": "http://127.0.0.1:4000/v1",
                    "env_key": "COMPAT_API_KEY",
                    "model": "openai/gpt-4.1",
                },
            },
            "role_profiles": {"memory_curator": "local"},
        }


class AgentRuntimeTests(unittest.TestCase):
    def test_resolve_runtime_profile_uses_role_override(self) -> None:
        profile = resolve_runtime_profile(_ProgramStub(), "memory_curator")
        self.assertEqual(profile["profile_name"], "local")
        self.assertEqual(profile["provider_mode"], "oss")

    @patch("confinia.agent_runtime.subprocess.run")
    @patch("confinia.agent_runtime.shutil.which", return_value="/usr/local/bin/codex")
    def test_runtime_health_checks_codex_login_for_openai_auth(self, _which, run_mock) -> None:
        run_mock.return_value.returncode = 0
        run_mock.return_value.stdout = "logged in"
        run_mock.return_value.stderr = ""
        health = runtime_health(_ProgramStub())
        self.assertFalse(health["ok"])
        remote = next(row for row in health["profiles"] if row["profile_name"] == "remote")
        self.assertTrue(remote["ok"])

    @patch("confinia.agent_runtime.urlopen", side_effect=URLError("offline"))
    @patch("confinia.agent_runtime.shutil.which", return_value="/usr/local/bin/codex")
    @patch("confinia.agent_runtime.subprocess.run")
    def test_runtime_health_only_requires_profiles_routed_by_active_roles(self, run_mock, _which, _urlopen_mock) -> None:
        run_mock.return_value.returncode = 0
        run_mock.return_value.stdout = "logged in"
        run_mock.return_value.stderr = ""
        program = _ProgramStub()
        program.agent_runtime["role_profiles"] = {}
        health = runtime_health(program)
        self.assertTrue(health["ok"])
        local = next(row for row in health["profiles"] if row["profile_name"] == "local")
        compat = next(row for row in health["profiles"] if row["profile_name"] == "compat")
        self.assertFalse(local["required"])
        self.assertFalse(compat["required"])

    @patch("confinia.agent_runtime.urlopen")
    @patch("confinia.agent_runtime.shutil.which", return_value="/usr/local/bin/codex")
    @patch("confinia.agent_runtime.subprocess.run")
    def test_runtime_health_checks_openai_compatible_and_local_profiles(self, run_mock, _which, urlopen_mock) -> None:
        class _Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        run_mock.return_value.returncode = 0
        run_mock.return_value.stdout = "logged in"
        run_mock.return_value.stderr = ""
        urlopen_mock.return_value = _Response()
        with patch.dict("os.environ", {"COMPAT_API_KEY": "secret"}, clear=False):
            health = runtime_health(_ProgramStub())
        compat = next(row for row in health["profiles"] if row["profile_name"] == "compat")
        local = next(row for row in health["profiles"] if row["profile_name"] == "local")
        self.assertTrue(compat["ok"])
        self.assertTrue(local["ok"])

    @patch("confinia.agent_runtime.run_codex_role")
    def test_run_agent_role_dispatches_profile_specific_runtime_metadata(self, codex_mock) -> None:
        codex_mock.return_value = ({"ok": True}, {"model": "qwen3-coder"})
        program = _ProgramStub()
        run_agent_role(
            program=program,
            repo_root=Path("/tmp"),
            role_name="memory_curator",
            artifact_stem="memory",
            system_prompt_path=Path("/tmp/system.md"),
            role_prompt_path=Path("/tmp/role.md"),
            research_program_path=Path("/tmp/program.md"),
            schema_path=Path("/tmp/schema.json"),
            model="ignored",
            fallback_models=[],
            reasoning_effort="high",
            approval_policy="never",
            sandbox_mode="workspace-write",
            web_search_enabled=False,
            js_repl_node_path=None,
            run_dir=Path("/tmp"),
            context_sections=[],
            prompt_limits={},
            timeout_sec=60,
        )
        kwargs = codex_mock.call_args.kwargs
        self.assertEqual(kwargs["model"], "qwen3-coder")
        self.assertEqual(kwargs["runtime_metadata"]["runtime_profile"], "local")
        self.assertIn('model_provider="oss"', kwargs["config_overrides"])

    def test_runtime_routing_rows_prefer_profile_model(self) -> None:
        rows = runtime_routing_rows(
            _ProgramStub(),
            {
                "default_model": "gpt-5.4",
                "default_reasoning_effort": "high",
                "web_search_enabled": True,
                "web_search_roles": "chief_strategist",
                "role_overrides": {},
            },
            ["chief_strategist", "memory_curator"],
        )
        by_role = {row["role_name"]: row for row in rows}
        self.assertEqual(by_role["chief_strategist"]["model"], "gpt-5.4")
        self.assertEqual(by_role["memory_curator"]["model"], "qwen3-coder")
        self.assertTrue(by_role["chief_strategist"]["web_search_enabled"])
        self.assertFalse(by_role["memory_curator"]["web_search_enabled"])


if __name__ == "__main__":
    unittest.main()
