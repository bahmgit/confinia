import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from confinia.onboarding import onboard_runtime
from confinia.service_manager import install_services


def _completed_process(*, stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class ServiceManagerTests(unittest.TestCase):
    def _seed_runtime(self, root: Path) -> tuple[Path, Path]:
        program_path = root / "ops" / "confinia" / "config" / "program.toml"
        data_sources_path = root / "ops" / "confinia" / "config" / "data_sources.toml"
        with patch(
            "confinia.onboarding.runtime_health",
            return_value={"ok": True, "profiles": [{"profile_name": "openai_auth", "ok": True, "model": "gpt-5.4"}]},
        ):
            onboard_runtime(
                program_path=program_path,
                data_sources_path=data_sources_path,
                runtime_root=root,
                profile_name="openai_auth",
                provider_mode="openai_auth",
                model="gpt-5.4",
                notifier_enabled=True,
                telegram_bot_token="bot-token",
                secret_backend="file",
            )
        return program_path, data_sources_path

    def test_install_services_launchd_writes_managed_plists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path, data_sources_path = self._seed_runtime(root)
            launch_agents_dir = root / "LaunchAgents"
            launch_agents_dir.mkdir(parents=True, exist_ok=True)

            with patch.dict(
                os.environ,
                {
                    "CONFINIA_SOURCE_ROOT": str((root / "source-root").resolve()),
                    "CONFINIA_LAUNCH_AGENTS_DIR": str(launch_agents_dir.resolve()),
                },
                clear=False,
            ), patch("confinia.service_manager._require_launchd_tools"), patch(
                "confinia.service_manager.subprocess.run",
                side_effect=lambda *args, **kwargs: _completed_process(stdout="plist ok"),
            ):
                rows = install_services(program_path, data_sources_path, backend="launchd")

            row_names = {row["name"] for row in rows}
            self.assertIn("desk", row_names)
            self.assertIn("notifier", row_names)
            self.assertIn("alpha_lab", row_names)

            desk_plist = launch_agents_dir / "ai.confinia.desk.plist"
            with desk_plist.open("rb") as handle:
                payload = plistlib.load(handle)
            self.assertEqual(payload["Label"], "ai.confinia.desk")
            self.assertEqual(
                payload["EnvironmentVariables"]["CONFINIA_SOURCE_ROOT"],
                str((root / "source-root").resolve()),
            )
            self.assertIn("-m confinia.cli run daemon", payload["ProgramArguments"][2])

    def test_install_services_systemd_user_writes_managed_units(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program_path, data_sources_path = self._seed_runtime(root)
            systemd_user_dir = root / "systemd" / "user"
            systemd_user_dir.mkdir(parents=True, exist_ok=True)

            with patch.dict(
                os.environ,
                {
                    "CONFINIA_SOURCE_ROOT": str((root / "source-root").resolve()),
                    "CONFINIA_SYSTEMD_USER_DIR": str(systemd_user_dir.resolve()),
                },
                clear=False,
            ), patch("confinia.service_manager._require_systemd_user_tools"), patch(
                "confinia.service_manager.subprocess.run",
                side_effect=lambda *args, **kwargs: _completed_process(),
            ):
                rows = install_services(program_path, data_sources_path, backend="systemd-user")

            row_names = {row["name"] for row in rows}
            self.assertIn("desk", row_names)
            self.assertIn("notifier", row_names)
            self.assertIn("alpha_lab", row_names)

            desk_unit = systemd_user_dir / "ai.confinia.desk.service"
            text = desk_unit.read_text(encoding="utf-8")
            self.assertIn("ExecStart=/bin/sh -lc", text)
            self.assertIn("CONFINIA_SOURCE_ROOT=", text)
            self.assertIn("-m confinia.cli run daemon", text)


if __name__ == "__main__":
    unittest.main()
