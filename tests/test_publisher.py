from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from confinia.config import load_program
from confinia.publisher import publish_site
from confinia.storage import Storage


class PublisherTests(unittest.TestCase):
    def test_publish_site_writes_index_and_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact_root = root / 'var' / 'confinia'
            run_dir = artifact_root / 'runs' / 'run_1'
            run_dir.mkdir(parents=True)
            (run_dir / 'dashboard').mkdir()
            (run_dir / 'dashboard' / 'index.html').write_text('<html></html>')
            (run_dir / 'chief_strategist.json').write_text(json.dumps({'executive_summary': 'summary', 'provisional_truth_summary': 'truth', 'ranked_proposals': []}))
            (run_dir / 'research_packet.json').write_text(json.dumps({'position_awareness_pack': {'aggregate': {'observation_ready': True, 'execution_ready': False, 'issues': []}}}))
            (run_dir / 'run_manifest.json').write_text(json.dumps({'ok': True}))
            (run_dir / 'process_report.json').write_text(json.dumps({'summary': 'process summary'}))
            (run_dir / 'process_report.md').write_text('# process summary')
            (run_dir / 'case_report.json').write_text(json.dumps({'summary': 'Monitor acceptance above the weekly anchor.'}))
            (run_dir / 'case_report.md').write_text('# PRIMARY Market Structure And Regime')
            (run_dir / 'analysis_report.json').write_text(json.dumps({'summary': 'Acceptance remains unproven.'}))
            (run_dir / 'analysis_report.md').write_text('# Acceptance study')
            (run_dir / 'audit').mkdir()
            (run_dir / 'audit' / 'run_audit_pack.json').write_text(json.dumps({'summary': 'run audit'}))
            (run_dir / 'audit' / 'run_audit_pack.md').write_text('# run audit')
            (run_dir / 'audit' / 'run_audit_pack.html').write_text('<html></html>')
            storage = Storage(root / 'state.sqlite')
            storage.record_run_start('run_1', run_dir, 'packet', {'classification': 'wake'})
            storage.record_run_complete('run_1', 'completed', 'sleep', 1800, 'summary')
            storage.upsert_case(
                run_id='run_1',
                case_key='domain::market_regime',
                case_kind='market_regime',
                title='PRIMARY Market Structure And Regime',
                summary='Monitor acceptance above the weekly anchor.',
                scope={},
                source_event_types=['price_move'],
                linked_hypotheses=[],
                priority=5,
                status='watch',
                confidence=0.6,
                novelty=0.5,
                urgency=0.7,
                owner_role='chief_strategist',
                case_thesis='Acceptance remains unresolved.',
                next_wake_at_utc='2026-03-10T12:00:00Z',
                last_decision='monitor',
            )
            storage.record_case_report(
                case_key='domain::market_regime',
                run_id='run_1',
                title='PRIMARY Market Structure And Regime',
                case_kind='market_regime',
                status='watch',
                summary='Monitor acceptance above the weekly anchor.',
                report_json_path=run_dir / 'case_report.json',
                report_md_path=run_dir / 'case_report.md',
                artifact_manifest={'dashboard_path': 'dashboard/index.html'},
            )
            storage.record_forecast_contracts(
                run_id='run_1',
                contracts=[{
                    'hypothesis_key': None,
                    'owner_role': 'chief_strategist',
                    'contract_kind': 'abstention',
                    'question': 'Will abstention remain correct through the next session?',
                    'prediction': 'Yes, no proposal should have been escalated.',
                    'settlement_basis': 'next session review',
                    'settlement_deadline_utc': None,
                    'confidence': 0.7,
                    'linked_criteria': ['no high-quality proposal appears'],
                    'settlement_rules': [{
                        'rule_kind': 'proposal_presence',
                        'subject_scope': 'run',
                        'operator': 'count_lte',
                        'threshold': 0,
                    }],
                }],
            )
            storage.record_process_report(
                run_id='run_1',
                summary='process summary',
                findings=[{'source_role': 'chief_strategist', 'title': 'Finding', 'finding': 'Good scarcity discipline.', 'evidence': ['no weak escalation'], 'recommended_action': 'publish_internal', 'publication_candidate': True}],
                metrics={'publication_candidate_count': 1},
                report_json_path=run_dir / 'process_report.json',
                report_md_path=run_dir / 'process_report.md',
            )
            storage.record_analysis_report(
                run_id='run_1',
                request_key='analysis-1',
                request_title='Acceptance study',
                hypothesis_key=None,
                status='completed',
                summary='Acceptance remains unproven.',
                methodology=['sql aggregation'],
                key_findings=['No clean acceptance'],
                follow_up_questions=['Recheck next session'],
                cited_sources=[],
                created_artifacts=[],
                report_json_path=run_dir / 'analysis_report.json',
                report_md_path=run_dir / 'analysis_report.md',
                workspace_dir=run_dir / 'analysis' / 'analysis-1',
            )
            storage.upsert_proposal_ledger_entry(
                proposal_key='proposal-1',
                run_id='run_1',
                case_key='domain::market_regime',
                hypothesis_key=None,
                rank=1,
                action='buy',
                venue='primary_options',
                expression='call spread',
                thesis='Upside continuation remains underpriced.',
                why_now='Cross-context alignment improved.',
                trigger_text='Acceptance above the weekly anchor.',
                invalidation='Fail back below the anchor.',
                position_interaction='flat',
                max_loss_expression='defined-risk only',
                confidence=0.71,
                novelty_score=0.58,
                numeric_evidence_state='supported',
                numeric_evidence_summary='Forecast pack aligned with the thesis.',
                missing_context_warnings=[],
                evaluation_mode='directional_long',
                entry_price=71000.0,
                entry_timestamp_ms=1_700_000_000_000,
                entry_timestamp_utc='2023-11-14T22:13:20Z',
                source_provider='coinbase_spot',
                source_market='spot',
                source_symbol='PRIMARY-USD',
                artifact_manifest={'proposal_rank': 1},
                proposal_payload={'action': 'buy'},
                summary='buy primary_options | call spread',
            )
            storage.upsert_proposal_outcome(
                proposal_key='proposal-1',
                horizon_hours=24,
                status='settled',
                target_timestamp_ms=1_700_086_400_000,
                settled_timestamp_ms=1_700_086_400_000,
                realized_price=71850.0,
                realized_return_bps=119.71830985915489,
                signed_return_bps=119.71830985915489,
                max_favorable_bps=158.0,
                max_adverse_bps=-39.0,
                hit=True,
                confidence_bucket='0.65-0.80',
                outcome_label='strong_positive',
                notes='shadow settlement',
            )
            storage.record_audit_pack(
                audit_key='audit-run-1',
                run_id='run_1',
                case_key=None,
                proposal_key=None,
                scope_kind='run',
                title='Run audit run_1',
                summary='Audit summary',
                report_json_path=run_dir / 'audit' / 'run_audit_pack.json',
                report_md_path=run_dir / 'audit' / 'run_audit_pack.md',
                report_html_path=run_dir / 'audit' / 'run_audit_pack.html',
            )
            storage.ensure_research_job(
                job_key='job-1',
                source_run_id='run_1',
                source_case_key='domain::market_regime',
                source_hypothesis_key=None,
                job_kind='external_research',
                role_name='external_research_desk',
                title='Async external research',
                objective='Challenge the local thesis.',
                priority=4,
                requested_by_roles=['research_editor'],
                request_payload={'job_key': 'job-1'},
                job_dir=run_dir / 'research_jobs' / 'job-1',
            )
            manifest = publish_site(
                storage=storage,
                artifact_root=artifact_root,
                publishing_cfg={'site_dir': 'site', 'max_runs': 10, 'max_hypotheses': 10, 'max_posts': 10, 'max_notes': 10, 'max_docket': 10, 'max_events': 10, 'max_indicator_requests': 10, 'max_process_reports': 10, 'max_forecast_contracts': 10, 'max_analysis_reports': 10, 'max_research_jobs': 10},
                current_run_id='run_1',
            )
            self.assertTrue(Path(manifest['index_path']).exists())
            self.assertTrue(Path(manifest['feed_path']).exists())
            self.assertTrue(Path(manifest['analysis_reports_path']).exists())
            self.assertTrue(Path(manifest['research_jobs_path']).exists())
            self.assertTrue(Path(manifest['active_cases_path']).exists())
            self.assertTrue(Path(manifest['case_reports_path']).exists())
            self.assertTrue(Path(manifest['process_publications_path']).exists())
            self.assertTrue(Path(manifest['proposals_path']).exists())
            self.assertTrue(Path(manifest['proposal_scorecard_path']).exists())
            self.assertTrue(Path(manifest['audit_packs_path']).exists())
            manifest_file = json.loads(Path(manifest['manifest_path']).read_text())
            self.assertIn('manifest_path', manifest_file)
            self.assertIn('manifest_path', manifest_file['hashes'])
            self.assertIn('analysis_reports_path', manifest_file)
            self.assertIn('research_jobs_path', manifest_file)
            self.assertIn('active_cases_path', manifest_file)
            self.assertIn('case_reports_path', manifest_file)
            self.assertIn('process_publications_path', manifest_file)
            self.assertIn('proposals_path', manifest_file)
            self.assertIn('proposal_scorecard_path', manifest_file)
            self.assertIn('audit_packs_path', manifest_file)
            feed = json.loads(Path(manifest['feed_path']).read_text())
            self.assertEqual(feed['latest_run']['run_id'], 'run_1')
            self.assertEqual(len(feed['active_cases']), 1)
            self.assertEqual(len(feed['recent_case_reports']), 1)
            self.assertEqual(len(feed['recent_process_reports']), 1)
            self.assertEqual(len(feed['recent_process_publications']), 1)
            self.assertEqual(len(feed['open_forecast_contracts']), 1)
            self.assertEqual(len(feed['recent_proposals']), 1)
            self.assertEqual(feed['proposal_scorecard']['settled_outcome_count'], 1)
            self.assertEqual(len(feed['recent_audit_packs']), 1)
            self.assertEqual(len(feed['recent_analysis_reports']), 1)
            self.assertEqual(len(feed['recent_research_jobs']), 1)
            self.assertEqual(feed['latest_run_artifacts']['dashboard_href'], 'runs/run_1/dashboard/index.html')
            self.assertEqual(feed['latest_run_artifacts']['chief_href'], 'runs/run_1/chief_strategist.json')
            self.assertEqual(feed['recent_case_reports'][0]['public_report_md_href'], 'publications/cases/run_1/case_report.md')
            self.assertEqual(feed['recent_case_reports'][0]['public_report_json_href'], 'publications/cases/run_1/case_report.json')
            self.assertEqual(feed['recent_process_reports'][0]['public_report_md_href'], 'publications/process/run_1/process_report.md')
            self.assertEqual(feed['recent_analysis_reports'][0]['public_report_json_href'], 'publications/analysis/run_1/analysis_report.json')
            self.assertEqual(feed['recent_proposals'][0]['proposal_key'], 'proposal-1')
            self.assertTrue(feed['recent_audit_packs'][0]['public_report_html_href'].startswith('publications/audit/run_1/run/'))
            self.assertTrue(feed['recent_process_publications'][0]['source_report_md_href'].startswith('publications/process_publications/run_1/'))
            self.assertEqual(feed['recent_process_publications'][0]['publication_target'], 'internal')
            self.assertTrue((Path(manifest['index_path']).parent / feed['latest_run_artifacts']['dashboard_href']).exists())
            self.assertTrue((Path(manifest['index_path']).parent / feed['recent_case_reports'][0]['public_report_md_href']).exists())
            self.assertTrue((Path(manifest['index_path']).parent / feed['recent_process_reports'][0]['public_report_json_href']).exists())
            self.assertTrue((Path(manifest['index_path']).parent / feed['recent_analysis_reports'][0]['public_report_md_href']).exists())
            self.assertTrue((Path(manifest['index_path']).parent / feed['recent_audit_packs'][0]['public_report_html_href']).exists())
            self.assertTrue((Path(manifest['index_path']).parent / feed['recent_process_publications'][0]['source_report_md_href']).exists())
            index_text = Path(manifest['index_path']).read_text()
            self.assertIn('Analysis reports', index_text)
            self.assertIn('Research jobs', index_text)
            self.assertIn('Active cases', index_text)
            self.assertIn('Recent case reports', index_text)
            self.assertIn('Process publications', index_text)
            self.assertIn('Proposal ledger', index_text)
            self.assertIn('Proposal scorecard', index_text)
            self.assertIn('Audit packs', index_text)
            self.assertIn('runs/run_1/dashboard/index.html', index_text)
            self.assertIn('publications/cases/run_1/case_report.md', index_text)
            storage.close()

    @patch("confinia.runtime_services.doctor_snapshot")
    @patch("confinia.runtime_services.research_worker_status")
    @patch("confinia.runtime_services.guardian_service_snapshot")
    def test_publish_site_writes_control_plane_when_program_is_provided(self, guardian_mock, research_mock, doctor_mock) -> None:
        guardian_mock.return_value = {
            "services": [{"name": "confinia", "status": "stopped", "manager": "launchd", "ok": True}],
        }
        research_mock.return_value = {"queue": {"active": []}, "status": "idle"}
        doctor_mock.return_value = {"ok": True, "issues": []}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact_root = root / 'var' / 'confinia'
            run_dir = artifact_root / 'runs' / 'run_1'
            run_dir.mkdir(parents=True)
            (run_dir / 'dashboard').mkdir()
            (run_dir / 'dashboard' / 'index.html').write_text('<html></html>')
            (run_dir / 'chief_strategist.json').write_text(json.dumps({'executive_summary': 'summary', 'provisional_truth_summary': 'truth', 'ranked_proposals': []}))
            (run_dir / 'research_packet.json').write_text(json.dumps({'position_awareness_pack': {'aggregate': {'observation_ready': True, 'execution_ready': False, 'issues': []}}}))
            (run_dir / 'run_manifest.json').write_text(json.dumps({'ok': True}))
            storage = Storage(root / 'state.sqlite')
            storage.record_run_start('run_1', run_dir, 'packet', {'classification': 'wake'})
            storage.record_run_complete('run_1', 'completed', 'sleep', 1800, 'summary')
            storage.record_operator_review_required(
                run_id='run_1',
                title='Review sleeve',
                body_markdown='operator review needed',
                review_kind='alpha_lab_promotion_review',
                payload={'sleeve_id': 'sleeve-1'},
            )
            repo_root = Path(__file__).resolve().parents[1]
            program_path = repo_root / 'ops' / 'confinia' / 'config' / 'program.example.toml'
            program = load_program(program_path)
            manifest = publish_site(
                storage=storage,
                artifact_root=artifact_root,
                publishing_cfg={'site_dir': 'site', 'max_runs': 10, 'max_hypotheses': 10, 'max_posts': 10, 'max_notes': 10, 'max_docket': 10, 'max_events': 10, 'max_indicator_requests': 10, 'max_process_reports': 10, 'max_forecast_contracts': 10, 'max_analysis_reports': 10, 'max_research_jobs': 10},
                current_run_id='run_1',
                program=program,
                runtime_program_path=program_path,
            )
            self.assertTrue(Path(manifest['control_index_path']).exists())
            self.assertTrue(Path(manifest['control_manifest_path']).exists())
            self.assertTrue(Path(manifest['runtime_graph_path']).exists())
            self.assertTrue(Path(manifest['institution_graph_path']).exists())
            manifest_file = json.loads(Path(manifest['manifest_path']).read_text())
            self.assertIn('control_index_path', manifest_file)
            self.assertIn('control_manifest_path', manifest_file)
            self.assertIn('runtime_graph_path', manifest_file)
            self.assertIn('institution_graph_path', manifest_file)
            storage.close()


if __name__ == '__main__':
    unittest.main()
