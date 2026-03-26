from pathlib import Path
import tempfile
import unittest

from confinia.analysis_lane import (
    analysis_request_key,
    collect_analysis_requests,
    collect_lab_research_requests,
    verify_created_artifacts,
)


class AnalysisLaneTests(unittest.TestCase):
    def test_collect_analysis_requests_merges_duplicates(self) -> None:
        reports = {
            'regime_scout': {
                'analysis_requests': [
                    {
                        'title': 'Acceptance study',
                        'objective': 'Measure acceptance above weekly VWAP.',
                        'hypothesis_key': 'hypo-1',
                        'scope_markdown': 'Use PRIMARY only.',
                        'data_sources': ['market_core'],
                        'preferred_methods': ['sql'],
                        'preferred_deliverables': ['markdown'],
                        'priority': 3,
                        'cited_sources': [],
                    }
                ]
            },
            'options_scout': {
                'analysis_requests': [
                    {
                        'title': 'Acceptance study',
                        'objective': 'Measure acceptance above weekly VWAP.',
                        'hypothesis_key': 'hypo-1',
                        'scope_markdown': 'Use PRIMARY and options state.',
                        'data_sources': ['market_core', 'market_indicator'],
                        'preferred_methods': ['python'],
                        'preferred_deliverables': ['notebook'],
                        'priority': 5,
                        'cited_sources': [],
                    }
                ]
            },
        }
        requests = collect_analysis_requests(reports, max_requests=4)
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request['priority'], 5)
        self.assertEqual(sorted(request['requested_by_roles']), ['options_scout', 'regime_scout'])
        self.assertIn('market_indicator', request['data_sources'])
        self.assertIn('python', request['preferred_methods'])
        self.assertIn('notebook', request['preferred_deliverables'])

    def test_verify_created_artifacts_accepts_workspace_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            artifact = workspace / 'chart.png'
            artifact.write_bytes(b'png')
            report = {
                'created_artifacts': [
                    {
                        'relative_path': 'chart.png',
                        'artifact_kind': 'image',
                        'description': 'test chart',
                    }
                ]
            }
            verified = verify_created_artifacts(report, workspace)
            self.assertEqual(len(verified), 1)
            self.assertEqual(verified[0]['path'], str(artifact.resolve()))
            self.assertTrue(verified[0]['sha256'])

    def test_verify_created_artifacts_rejects_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            outside = workspace.parent / 'outside.txt'
            outside.write_text('bad', encoding='utf-8')
            report = {
                'created_artifacts': [
                    {
                        'relative_path': '../outside.txt',
                        'artifact_kind': 'other',
                        'description': 'escape',
                    }
                ]
            }
            with self.assertRaises(RuntimeError):
                verify_created_artifacts(report, workspace)

    def test_collect_lab_research_requests_merges_duplicates_and_excludes_from_analysis(self) -> None:
        reports = {
            'regime_scout': {
                'analysis_requests': [
                    {
                        'title': 'Regime continuation benchmark',
                        'objective': 'Test whether continuation scores beat naive baselines.',
                        'hypothesis_key': 'hypo-1',
                        'scope_markdown': 'Use PRIMARY hourly features.',
                        'data_sources': ['market_core'],
                        'preferred_methods': ['walk_forward_research'],
                        'preferred_deliverables': ['json'],
                        'priority': 3,
                        'cited_sources': [],
                        'experiment_spec': {
                            'target_kinds': ['regime_continuation'],
                            'horizons_hours': [12],
                        },
                    }
                ]
            },
            'options_scout': {
                'analysis_requests': [
                    {
                        'title': 'Regime continuation benchmark',
                        'objective': 'Test whether continuation scores beat naive baselines.',
                        'hypothesis_key': 'hypo-1',
                        'scope_markdown': 'Add vol-dislocation features.',
                        'data_sources': ['market_core', 'options_surface'],
                        'preferred_methods': ['regime_scorecard'],
                        'preferred_deliverables': ['markdown'],
                        'priority': 5,
                        'cited_sources': [],
                        'experiment_spec': {
                            'feature_profiles': ['full_context', 'no_options'],
                        },
                    }
                ]
            },
        }
        analysis_requests = collect_analysis_requests(reports, max_requests=4)
        lab_research_requests = collect_lab_research_requests(reports, max_requests=4)
        self.assertEqual(analysis_requests, [])
        self.assertEqual(len(lab_research_requests), 1)
        request = lab_research_requests[0]
        self.assertEqual(request['priority'], 5)
        self.assertEqual(sorted(request['requested_by_roles']), ['options_scout', 'regime_scout'])
        self.assertEqual(request['experiment_spec']['target_kinds'], ['regime_continuation'])
        self.assertEqual(request['experiment_spec']['feature_profiles'], ['full_context', 'no_options'])

    def test_scenario_request_key_changes_with_scenario_spec(self) -> None:
        base = {
            "title": "Market shock path tree",
            "objective": "Map likely first and second-order reactions to a rates shock.",
            "context_key": "case-1",
            "request_kind": "scenario_lab",
            "scenario_spec": {
                "actors": ["macro_desk", "perp_momentum"],
                "shock_type": "hawkish_rates_surprise",
            },
        }
        other = {
            **base,
            "scenario_spec": {
                "actors": ["macro_desk", "options_dealer"],
                "shock_type": "hawkish_rates_surprise",
            },
        }
        self.assertNotEqual(analysis_request_key(base), analysis_request_key(other))


if __name__ == '__main__':
    unittest.main()
