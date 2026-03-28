from pathlib import Path
import tempfile
import unittest

from confinia.config import load_program, load_data_sources


class ConfigTests(unittest.TestCase):
    def test_program_loads(self) -> None:
        path = Path(__file__).resolve().parents[1] / 'ops/confinia/config/program.example.toml'
        program = load_program(path)
        self.assertEqual(program.program['name'], 'confinia')
        self.assertTrue(program.prompt_paths())
        self.assertIn('analysis_worker', program.role_program_map())
        self.assertIn('memory_curator', program.role_program_map())
        self.assertEqual(program.cases['max_case_context_nodes'], 24)
        self.assertIn('AGENTS.md', program.context_files['names'])
        self.assertEqual(program.research_jobs['fallback_max_runtime_seconds'], 1800)
        self.assertEqual(program.frontier['max_recent_publications'], 12)
        self.assertIn('alignment', program.deployment)
        self.assertIn('operator_review_required', program.notifier['event_types'])
        self.assertIn('operator_ping', program.notifier['event_types'])
        self.assertEqual(program.agent_runtime['default_backend'], 'codex_cli')
        self.assertIn('openai_auth', program.agent_runtime['profiles'])
        self.assertEqual(program.agent_runtime['profiles']['openai_auth']['backend'], 'codex_cli')

    def test_data_sources_load(self) -> None:
        path = Path(__file__).resolve().parents[1] / 'ops/confinia/config/data_sources.example.toml'
        data_sources = load_data_sources(path)
        self.assertIn('dsn_env', data_sources.market_core)
        self.assertIn('dsn_env', data_sources.options)
        self.assertIn('enabled', data_sources.position_backend)
        self.assertEqual(data_sources.alpha_lab['max_candidate_rows'], 24)
        self.assertEqual(data_sources.market_core['provider'], 'postgres_market')
        self.assertEqual(data_sources.position_backend['provider'], 'http_position_backend')

    def test_nonstandard_program_path_resolves_relative_runtime_paths_from_config_dir(self) -> None:
        example = Path(__file__).resolve().parents[1] / 'ops/confinia/config/program.example.toml'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'program.toml'
            path.write_text(example.read_text(encoding='utf-8'), encoding='utf-8')
            program = load_program(path)
            self.assertEqual(program.resolve_path('var/confinia'), (path.parent / 'var' / 'confinia').resolve())


if __name__ == '__main__':
    unittest.main()
