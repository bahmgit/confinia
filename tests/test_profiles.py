from io import StringIO
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from confinia.cli import main
from confinia.config import load_data_sources, load_program
from confinia.profiles import available_profiles, materialize_profile


class ProfileTests(unittest.TestCase):
    def test_available_profiles_lists_expected_names(self) -> None:
        rows = available_profiles(source_root=Path(__file__).resolve().parents[1])
        self.assertEqual([row["name"] for row in rows], ["demo", "local", "reference_live"])

    def test_materialize_demo_profile_writes_runtime_specific_paths(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)
            runtime_root = temp_root / "runtime"
            alpha_root = temp_root / "alpha-lab"
            program_path = temp_root / "config" / "program.toml"
            data_sources_path = temp_root / "config" / "data_sources.toml"
            alpha_lab_config_path = alpha_root / "config" / "alpha_lab.toml"
            with patch("confinia.home.current_alpha_lab_executable", return_value=Path("/tmp/venv/bin/alpha-lab")):
                payload = materialize_profile(
                    "demo",
                    program_path=program_path,
                    data_sources_path=data_sources_path,
                    alpha_lab_config_path=alpha_lab_config_path,
                    runtime_root=runtime_root,
                    source_root=repo_root,
                )
            self.assertEqual(payload["profile_name"], "demo")
            self.assertTrue(program_path.exists())
            self.assertTrue(data_sources_path.exists())
            self.assertTrue(alpha_lab_config_path.exists())
            program = load_program(program_path)
            data_sources = load_data_sources(data_sources_path)
            self.assertEqual(program.root, runtime_root.resolve())
            self.assertEqual(program.notifier["data_sources_path"], str(data_sources_path.resolve()))
            self.assertEqual(program.research_jobs["alpha_lab_config_path"], str(alpha_lab_config_path.resolve()))
            self.assertEqual(data_sources.market_core["provider"], "file_market")
            self.assertTrue(str(data_sources.market_core["snapshot_json_path"]).startswith(str(runtime_root.resolve())))
            self.assertEqual(
                data_sources.alpha_lab["latest_json_path"],
                str((alpha_root / "var" / "control_plane" / "latest_lab.json").resolve()),
            )
            self.assertTrue((alpha_root / "var" / "control_plane" / "latest_lab.json").exists())

    def test_cli_profiles_init_seeds_custom_runtime_root_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home_root = root / "home"
            runtime_root = root / "runtime"
            program_path = root / "config" / "program.toml"
            data_sources_path = root / "config" / "data_sources.toml"
            alpha_lab_config_path = root / "custom-alpha-lab" / "config" / "alpha_lab.toml"
            stdout = StringIO()
            with patch.dict(os.environ, {"CONFINIA_HOME": str(home_root)}, clear=False), \
                patch("confinia.home.current_alpha_lab_executable", return_value=Path("/tmp/venv/bin/alpha-lab")), \
                patch("sys.argv", [
                    "confinia",
                    "profiles",
                    "init",
                    "--name",
                    "demo",
                    "--runtime-root",
                    str(runtime_root),
                    "--program",
                    str(program_path),
                    "--data-sources",
                    str(data_sources_path),
                    "--alpha-lab-config",
                    str(alpha_lab_config_path),
                ]), \
                patch("sys.stdout", stdout):
                main()
            program = load_program(program_path)
            self.assertEqual(program.root, runtime_root.resolve())
            self.assertEqual(program.domain["generated_root"], "var/domain/generated")
            self.assertTrue(program.resolve_path(program.prompting["constitution_path"]).exists())
            self.assertTrue((runtime_root / "ops" / "confinia" / "demo_data" / "confinia" / "market_snapshot.json").exists())
            self.assertTrue((alpha_lab_config_path.parent.parent / "config" / "alpha_lab.demo.toml").exists())
            self.assertTrue((alpha_lab_config_path.parent.parent / "var" / "control_plane" / "latest_lab.json").exists())
            alpha_config = tomllib.loads(alpha_lab_config_path.read_text(encoding="utf-8"))
            self.assertEqual(
                alpha_config["data"]["policy_input_json_path"],
                str((runtime_root / "ops" / "confinia" / "demo_data" / "alpha_lab" / "policy_input.json").resolve()),
            )
            self.assertTrue(Path(alpha_config["data"]["policy_input_json_path"]).exists())


if __name__ == "__main__":
    unittest.main()
