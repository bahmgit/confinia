from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confinia.config import load_program
from confinia.onboarding import onboard_runtime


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
                    notifier_secret_env_path=str(notifier_secret),
                )
            program = load_program(program_path)
            profile = program.agent_runtime["profiles"]["local_ollama"]
            self.assertEqual(program.agent_runtime["default_profile"], "local_ollama")
            self.assertEqual(profile["provider_mode"], "oss")
            self.assertEqual(profile["model"], "qwen3-coder")
            self.assertEqual(profile["base_url"], "http://127.0.0.1:11434")
            self.assertEqual(program.notifier["secret_env_path"], str(notifier_secret.resolve()))
            self.assertEqual(program.notifier["data_sources_path"], str(data_sources_path.resolve()))
            self.assertTrue(program.resolve_path(program.prompting["policy_path"]).is_absolute())
            self.assertTrue(data_sources_path.exists())
            self.assertEqual(payload["runtime_profile"], "local_ollama")
            self.assertEqual(payload["provider_mode"], "oss")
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


if __name__ == "__main__":
    unittest.main()
