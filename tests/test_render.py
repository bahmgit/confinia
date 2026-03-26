import unittest

from confinia.render import render_forum_snapshot, render_markdown_brief, render_process_report


class RenderTests(unittest.TestCase):
    def test_brief_render(self) -> None:
        text = render_markdown_brief(
            {
                'brief_date_utc': '2026-03-10',
                'cycle_decision': 'sleep',
                'executive_summary': 'Nothing strong enough to escalate.',
                'provisional_truth_summary': 'The desk has no high-confidence edge right now.',
                'scarcity_explanation': 'Signals are weak.',
                'forum_highlights': ['Flow disagrees with regime.'],
                'ranked_proposals': [],
                'adjudications': [],
                'forecast_contracts': [],
                'role_assessments': [],
                'process_findings': [],
                'monitoring_board': ['Watch 70000.'],
                'open_questions': ['Does options vol lead spot?'],
                'operator_questions': ['Any reason to keep bias?'],
                'recommended_sleep_seconds': 1800,
                'analysis_reports': [
                    {
                        'status': 'completed',
                        'request_title': 'Acceptance study',
                        'request_key': 'acceptance-study-abc',
                        'summary': 'Acceptance remains unproven.',
                        'key_findings': ['No stable acceptance above the anchor.'],
                    }
                ],
                'case_reports': [
                    {
                        'case_key': 'domain::market_regime',
                        'case_kind': 'market_regime',
                        'title': 'PRIMARY Market Structure And Regime',
                        'status': 'watch',
                        'priority': 5,
                        'cycle_decision': 'monitor',
                        'executive_summary': 'Keep the case open and monitor acceptance.',
                        'provisional_truth_summary': 'No clean acceptance yet.',
                    }
                ],
            }
        )
        self.assertIn('Provisional Desk Truth', text)
        self.assertIn('Nothing strong enough to escalate.', text)
        self.assertIn('Analysis Reports', text)
        self.assertIn('Acceptance study', text)
        self.assertIn('Case Reports', text)
        self.assertIn('PRIMARY Market Structure And Regime', text)

    def test_process_report_tolerates_missing_source_role(self) -> None:
        text = render_process_report(
            {
                'run_id': 'run-123',
                'generated_at_utc': '2026-03-11T02:00:00Z',
                'cycle_decision': 'sleep',
                'summary': 'No action.',
                'provisional_truth_summary': 'Stay patient.',
                'metrics': {},
                'adjudications': [],
                'flaw_assessments': [],
                'role_assessments': [],
                'process_findings': [
                    {
                        'title': 'Finding',
                        'finding': 'Renderer should not crash.',
                        'evidence': ['legacy payload'],
                        'recommended_action': 'keep',
                        'publication_candidate': False,
                    }
                ],
                'forecast_contracts': [],
                'analysis_reports': [],
            }
        )
        self.assertIn('unknown | Finding: Renderer should not crash.', text)

    def test_forum_snapshot_renders_process_publications(self) -> None:
        text = render_forum_snapshot(
            posts=[],
            hypotheses=[],
            recent_process_publications=[
                {
                    'created_at_utc': '2026-03-11T03:00:00Z',
                    'source_role': 'chief_strategist',
                    'title': 'Publication candidate',
                    'summary': 'A strong process finding.',
                }
            ],
        )
        self.assertIn('Process Publications', text)
        self.assertIn('Publication candidate', text)

    def test_forum_snapshot_compresses_middle_sections(self) -> None:
        text = render_forum_snapshot(
            posts=[
                {
                    'created_at_utc': f'2026-03-11T03:0{idx}:00Z',
                    'role': 'flow_scout',
                    'post_type': 'observation',
                    'hypothesis_key': None,
                    'title': f'post-{idx}',
                    'body_markdown': f'body-{idx}',
                }
                for idx in range(8)
            ],
            hypotheses=[],
        )
        self.assertIn('omitted', text)
        self.assertIn('post-0', text)
        self.assertIn('post-7', text)


if __name__ == '__main__':
    unittest.main()
