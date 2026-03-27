from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confinia.cli import main
from confinia.config import load_data_sources, load_program
from confinia.onboarding import OnboardingPrompter, onboard_runtime, render_onboarding_summary, run_onboarding_wizard


class OnboardingTests(unittest.TestCase):
    def test_onboard_runtime_materializes_local_profile_and_notifier_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path = root / "ops" / "confinia" / "config" / "program.toml"
            data_sources_path = root / "ops" / "confinia" / "config" / "data_sources.toml"
            notifier_secret = root / "ops" / "confinia" / ".env.telegram"
            notifier_secret.parent.mkdir(parents=True, exist_ok=True)
            notifier_secret.write_text("TELEGRAM_BOT_TOKEN=x\n", encoding="utf-8")
            with patch("confinia.onboarding.runtime_health", return_value={"ok": True, "profiles": [{"profile_name": "local_ollama", "ok": True}]}):
                payload = onboard_runtime(
                    program_path=program_path,
                    data_sources_path=data_sources_path,
                    profile_name="local_ollama",
                    provider_mode="oss",
                    model="qwen3-coder",
                    base_url="http://127.0.0.1:11434",
                    oss_provider="ollama",
                    notifier_enabled=True,
                    telegram_bot_token="bot-token",
                    telegram_chat_id="123456",
                    notifier_secret_env_path=str(notifier_secret),
                    secret_backend="file",
                )
            program = load_program(program_path)
            profile = program.agent_runtime["profiles"]["local_ollama"]
            self.assertEqual(program.agent_runtime["default_profile"], "local_ollama")
            self.assertEqual(profile["provider_mode"], "oss")
            self.assertEqual(profile["model"], "qwen3-coder")
            self.assertEqual(profile["base_url"], "http://127.0.0.1:11434")
            self.assertTrue(program.notifier["enabled"])
            self.assertEqual(program.notifier["secret_env_path"], str(notifier_secret.resolve()))
            self.assertEqual(program.notifier["data_sources_path"], str(data_sources_path.resolve()))
            self.assertTrue(str(program.notifier.get("telegram_token_secret_ref") or "").startswith("file:"))
            self.assertTrue(str(program.notifier.get("telegram_chat_id_secret_ref") or "").startswith("file:"))
            self.assertTrue(program.resolve_path(program.prompting["policy_path"]).is_absolute())
            self.assertTrue(data_sources_path.exists())
            self.assertEqual(payload["runtime_profile"], "local_ollama")
            self.assertEqual(payload["provider_mode"], "oss")
            self.assertTrue(payload["notifier_setup"]["enabled"])
            self.assertTrue(payload["notifier_setup"]["token_configured"])
            self.assertTrue(payload["notifier_setup"]["chat_id_configured"])
            self.assertTrue(payload["env_presence"]["runtime_env_path_exists"])

    def test_onboard_runtime_materializes_openai_compatible_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path = root / "ops" / "confinia" / "config" / "program.toml"
            data_sources_path = root / "ops" / "confinia" / "config" / "data_sources.toml"
            with patch("confinia.onboarding.runtime_health", return_value={"ok": True, "profiles": [{"profile_name": "gateway", "ok": True}]}):
                onboard_runtime(
                    program_path=program_path,
                    data_sources_path=data_sources_path,
                    profile_name="gateway",
                    provider_mode="openai_compatible",
                    model="openai/gpt-4.1",
                    base_url="http://127.0.0.1:4000/v1",
                    env_key="LITELLM_API_KEY",
                )
            program = load_program(program_path)
            profile = program.agent_runtime["profiles"]["gateway"]
            self.assertEqual(profile["provider_mode"], "openai_compatible")
            self.assertEqual(profile["model"], "openai/gpt-4.1")
            self.assertEqual(profile["base_url"], "http://127.0.0.1:4000/v1")
            self.assertEqual(profile["env_key"], "LITELLM_API_KEY")
            self.assertEqual(profile["wire_api"], "responses")

    def test_run_onboarding_wizard_quickstart_seeds_runtime_assets_and_secret_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path = root / "ops" / "confinia" / "config" / "program.toml"
            data_sources_path = root / "ops" / "confinia" / "config" / "data_sources.toml"
            answers = iter([
                "",
                "1",
                "BTC-USD",
                "1",
                "",
                "",
            ])
            secrets = iter([
                "postgres://market-core",
                "postgres://indicator-context",
            ])
            prompter = OnboardingPrompter(
                input_fn=lambda _prompt: next(answers),
                secret_input_fn=lambda _prompt: next(secrets),
                output_fn=lambda _line: None,
            )
            with patch("confinia.onboarding.runtime_health", return_value={"ok": True, "profiles": [{"profile_name": "openai_auth", "ok": True, "model": "gpt-5.4"}]}), \
                patch("confinia.onboarding.default_secret_backend", return_value="keychain"):
                payload = run_onboarding_wizard(
                    program_path=program_path,
                    data_sources_path=data_sources_path,
                    runtime_root=root,
                    flow="quickstart",
                    prompter=prompter,
                )
            program = load_program(program_path)
            data_sources = load_data_sources(data_sources_path)
            self.assertEqual(payload["flow"], "quickstart")
            self.assertEqual(program.domain["asset_label"], "BTC")
            self.assertEqual(program.agent_runtime["default_profile"], "openai_auth")
            self.assertFalse(program.guardian["enabled"])
            self.assertFalse(program.frontier["enabled"])
            self.assertFalse(program.research_jobs["enabled"])
            self.assertFalse(program.quant_engineering["enabled"])
            self.assertEqual(data_sources.market_core["symbol"], "BTC-USD")
            self.assertEqual(data_sources.market_indicator["symbol"], "BTC-USD")
            self.assertFalse(data_sources.macro["enabled"])
            self.assertFalse(data_sources.options["enabled"])
            self.assertTrue(str(data_sources.market_core.get("dsn_secret_ref") or "").startswith("file:"))
            self.assertTrue(str(data_sources.market_indicator.get("dsn_secret_ref") or "").startswith("file:"))
            self.assertTrue((root / "ops" / "confinia" / "config" / "codex_policy.toml").exists())
            self.assertTrue((root / "alpha-lab" / "config" / "alpha_lab.toml").exists())
            summary = render_onboarding_summary(payload)
            self.assertIn("confinia preflight", summary)
            self.assertIn("confinia run cycle", summary)

    def test_cli_onboard_command_runs_wizard_and_prints_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path = root / "ops" / "confinia" / "config" / "program.toml"
            data_sources_path = root / "ops" / "confinia" / "config" / "data_sources.toml"
            stdout = StringIO()
            input_answers = iter([
                "",
                "1",
                "ETH-USD",
                "1",
                "",
                "",
            ])
            secret_answers = iter([
                "postgres://market-core",
                "postgres://indicator-context",
            ])
            with patch("confinia.onboarding.runtime_health", return_value={"ok": True, "profiles": [{"profile_name": "openai_auth", "ok": True, "model": "gpt-5.4"}]}), \
                patch("confinia.onboarding.default_secret_backend", return_value="keychain"), \
                patch("builtins.input", side_effect=lambda _prompt="": next(input_answers)), \
                patch("confinia.onboarding.getpass", side_effect=lambda _prompt="": next(secret_answers)), \
                patch("sys.argv", [
                    "confinia",
                    "onboard",
                    "--program",
                    str(program_path),
                    "--data-sources",
                    str(data_sources_path),
                    "--runtime-root",
                    str(root),
                    "--flow",
                    "quickstart",
                ]), \
                patch("sys.stdout", stdout):
                main()
            output = stdout.getvalue()
            self.assertIn("Confinia onboarding complete", output)
            self.assertIn(str(program_path), output)
            self.assertTrue(program_path.exists())
            self.assertTrue(data_sources_path.exists())

    def test_render_onboarding_summary_uses_managed_install_commands_when_available(self) -> None:
        payload = {
            "flow": "quickstart",
            "program_path": "/tmp/program.toml",
            "data_sources_path": "/tmp/data_sources.toml",
            "runtime_root": "/tmp/runtime",
            "runtime_profile": "openai_auth",
            "provider_mode": "openai_auth",
            "runtime_health": {
                "profiles": [
                    {"profile_name": "openai_auth", "ok": True, "model": "gpt-5.4"},
                ]
            },
            "alpha_lab_runtime": {"config_path": "/tmp/alpha_lab.toml"},
            "notifier_setup": {
                "enabled": True,
                "mode": "secure",
                "token_configured": True,
                "chat_id_configured": False,
                "chat_id_discovery_pending": True,
            },
            "ready_for_preflight": True,
        }
        with patch("confinia.onboarding.infer_install_root", return_value=Path("/tmp/install")):
            summary = render_onboarding_summary(payload)
        self.assertIn("`alpha-lab run-once --config /tmp/alpha_lab.toml`", summary)
        self.assertIn("`confinia preflight --program /tmp/program.toml --data-sources /tmp/data_sources.toml`", summary)
        self.assertIn("`confinia run cycle --program /tmp/program.toml --data-sources /tmp/data_sources.toml`", summary)
        self.assertIn("`confinia services install notifier --program /tmp/program.toml --data-sources /tmp/data_sources.toml`", summary)
        self.assertIn("DM your Telegram bot once so Confinia can discover the chat id.", summary)
        self.assertNotIn("uv run confinia", summary)


if __name__ == "__main__":
    unittest.main()
