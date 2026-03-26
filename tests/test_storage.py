from pathlib import Path
import tempfile
import unittest

from confinia.storage import Storage


class StorageTests(unittest.TestCase):
    def test_hypothesis_and_memory_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            key = storage.upsert_hypothesis(
                run_id='run1',
                title='Test thesis',
                thesis='PRIMARY compression with vol expansion risk',
                venue_scope=['primary_perp'],
                expression_preferences=['perp breakout'],
                confidence=0.7,
                novelty=0.8,
                urgency=0.6,
                support=['packet evidence'],
                counter=['macro uncertainty'],
                next_review_at_utc=None,
                status='watch',
            )
            self.assertTrue(storage.hypothesis_exists(key))
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.active_hypotheses), 1)
            self.assertGreaterEqual(snapshot.context_summary_pack.get('node_count', 0), 1)
            self.assertTrue(snapshot.context_summary_pack.get('featured_nodes'))
            storage.apply_memory_actions(
                run_id='run1',
                memory_actions={
                    'memory_notes': [{'scope': 'global', 'title': 'Note', 'body_markdown': 'Body', 'hypothesis_key': key}],
                    'docket_updates': [{'title': 'Study', 'body_markdown': 'Need more data', 'priority': 3, 'status': 'open', 'due_at_utc': None, 'hypothesis_key': key}],
                    'hypothesis_actions': [{'hypothesis_key': key, 'status': 'open', 'reason': 'Keep alive', 'next_review_at_utc': None}],
                },
            )
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.memory_notes), 1)
            self.assertEqual(len(snapshot.docket_items), 1)
            self.assertIn('hypothesis', snapshot.context_summary_pack.get('by_kind', {}))
            storage.close()

    def test_structured_memory_actions_build_context_spine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            case_key = 'case-1'
            hypothesis_key = storage.upsert_hypothesis(
                run_id='run-context',
                title='Liquidity regime test',
                thesis='Market is repricing toward thinner liquidity conditions.',
                venue_scope=['primary_perp'],
                expression_preferences=['stay patient'],
                confidence=0.6,
                novelty=0.5,
                urgency=0.4,
                support=['microstructure deterioration'],
                counter=['macro still supportive'],
                next_review_at_utc=None,
                status='watch',
            )
            storage.upsert_case(
                run_id='run-context',
                case_key=case_key,
                case_kind='market_research',
                title='PRIMARY liquidity deterioration',
                summary='Track whether PRIMARY depth deterioration is becoming regime-defining.',
                scope={'venue': 'position_backend'},
                source_event_types=['wake'],
                linked_hypotheses=[hypothesis_key],
                priority=3,
                status='open',
                confidence=0.61,
                novelty=0.44,
                urgency=0.52,
                owner_role='chief_strategist',
                case_thesis='Depth deterioration may matter more than directional noise.',
                next_wake_at_utc=None,
                last_decision='monitor',
            )
            storage.apply_memory_actions(
                run_id='run-context',
                memory_actions={
                    'pattern_memories': [{
                        'title': 'Weekend liquidity fade',
                        'body_markdown': 'Liquidity tends to thin into weekends before funding dislocations.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'signals': ['depth decay', 'funding stretch'],
                        'evidence': ['recent weekend sessions'],
                        'importance': 0.7,
                    }, {
                        'title': 'Weekend liquidity vacuum',
                        'body_markdown': 'Weekend sessions repeatedly show liquidity vacuum behavior before stress accelerates.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'signals': ['liquidity vacuum', 'weekend stress'],
                        'evidence': ['two prior Friday closes'],
                        'importance': 0.62,
                    }, {
                        'title': 'Weekend liquidity break',
                        'body_markdown': 'Breaks that begin into thin weekend books often align with stressed funding and weaker depth.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'signals': ['thin books', 'funding stress'],
                        'evidence': ['recent weekend moves'],
                        'importance': 0.58,
                    }],
                    'failure_mode_memories': [{
                        'title': 'False breakdown on thin books',
                        'body_markdown': 'Thin-book breakdowns can reverse quickly when the cash session opens.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'trigger_signals': ['overnight cascade'],
                        'repair_tests': ['watch cash-session follow-through'],
                        'importance': 0.6,
                    }],
                    'source_reliability_notes': [{
                        'title': 'Telegram flow chatter is lagging',
                        'body_markdown': 'Desk chatter is useful directionally but poor for precise timing.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'source_label': 'telegram_flow',
                        'reliability_assessment': 'directional_only',
                        'importance': 0.4,
                    }],
                    'process_lessons': [{
                        'title': 'Escalate only after cash confirmation',
                        'body_markdown': 'Do not treat overnight structure alone as sufficient for escalation.',
                        'scope_kind': 'case',
                        'scope_key': case_key,
                        'case_key': case_key,
                        'hypothesis_key': hypothesis_key,
                        'recommended_action': 'wait_for_confirmation',
                        'evidence': ['two recent false breaks'],
                        'importance': 0.55,
                    }],
                    'analog_links': [{
                        'source_scope_kind': 'hypothesis',
                        'source_scope_key': hypothesis_key,
                        'target_scope_kind': 'case',
                        'target_scope_key': case_key,
                        'reason': 'Similar liquidity deterioration profile',
                        'weight': 0.73,
                    }],
                },
            )
            graph = storage.load_case_context_graph(case_key, limit=24)
            node_kinds = {node['kind'] for node in graph['nodes']}
            edge_types = {edge['relation_type'] for edge in graph['edges']}
            self.assertIn('case', node_kinds)
            self.assertIn('hypothesis', node_kinds)
            self.assertIn('context_family', node_kinds)
            self.assertIn('pattern', node_kinds)
            self.assertIn('failure_mode', node_kinds)
            self.assertIn('source_note', node_kinds)
            self.assertIn('process_lesson', node_kinds)
            self.assertIn('member_of_family', edge_types)
            self.assertIn('same_regime_as', edge_types)
            query_rows = storage.query_context(query_text='weekend liquidity stress', scope_kind='case', scope_key=case_key, limit=8)
            self.assertTrue(query_rows)
            query_pattern_titles = [row['title'] for row in query_rows if row['kind'] == 'pattern']
            self.assertLessEqual(len(query_pattern_titles), 2)
            hyphen_query_rows = storage.query_context(query_text='fail-closed weekend liquidity', scope_kind='case', scope_key=case_key, limit=8)
            self.assertTrue(hyphen_query_rows)
            self.assertGreaterEqual(graph['summary']['node_count'], 4)
            self.assertTrue(graph['summary'].get('family_summaries'))
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertTrue(snapshot.context_summary_pack.get('family_summaries'))
            storage.close()

    def test_sync_alpha_lab_context_links_candidates_and_sleeves_into_case_graph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            alpha_pack = {
                'enabled': True,
                'lab_run_key': 'lab-run-1',
                'validation_state': 'challenger_ready',
                'actionability': 'validated_sleeve_supervision',
                'as_of_utc': '2026-03-22T18:00:00Z',
                'summary': {'candidate_count': 2, 'promoted_sleeve_count': 0, 'challenger_sleeve_count': 1, 'focus_count': 1},
                'evaluation_contract': {'mechanism': 'event_conditioned_policy'},
                'manifest': {'manifest_id': 'manifest-1'},
                'current_context': {'flow_context_score': 0.8},
                'data_quality_snapshot': {'data_confidence_score': 0.9},
                'candidates': [{
                    'candidate_id': 'cand-1',
                    'family_stream_id': 'family-1',
                    'indicator_type': 'moving_anchor',
                    'timeframe': '1h',
                    'approach_side': 'from_above',
                    'stop_distance_pct': 1.0,
                    'holding_hours': 6,
                    'status': 'ready',
                    'expectancy_bps': 14.0,
                    'recent_expectancy_bps': 15.0,
                    'event_count': 18,
                    'significance_score': 0.78,
                    'predicate_summary': 'flow_context_score>=0.8000 (q75_or_higher)',
                    'predicate': {'clauses': [{'field': 'flow_context_score', 'op': 'gte', 'value': 0.8, 'label': 'q75_or_higher'}]},
                    'support_ratio': 0.45,
                    'edge_lift_bps': 6.0,
                    'drift_status': 'stable',
                }],
                'sleeves': [{
                    'sleeve_id': 'sleeve-1',
                    'candidate_id': 'cand-1',
                    'promotion_state': 'challenger',
                    'mechanism': 'event_conditioned_policy',
                    'active_expression': {'indicator_type': 'moving_anchor', 'timeframe': '1h', 'predicate_summary': 'flow_context_score>=0.8000 (q75_or_higher)'},
                    'risk_envelope': {'stop_distance_pct': 1.0, 'holding_hours': 6, 'support_ratio': 0.45},
                    'monitoring_contract': {'significance_score': 0.78, 'edge_lift_bps': 6.0, 'recent_expectancy_bps': 15.0, 'drift_status': 'stable'},
                }],
                'latest_research': {
                    'research_key': 'research-1',
                    'request': {'title': 'Continuous alpha lab research'},
                    'summary': 'Conditioned sleeve remains strong.',
                    'validation_state': 'candidate_ready',
                    'scoreboard': {'focus_count': 1},
                    'promotions': [{'candidate_key': 'cand-1'}],
                    'retirement_updates': [],
                    'ablations': [],
                    'generated_at_utc': '2026-03-22T18:01:00Z',
                },
            }
            storage.sync_alpha_lab_context(alpha_pack)
            storage.upsert_case(
                run_id='run-alpha',
                case_key='case-alpha',
                case_kind='event_review',
                title='Event Review | moving_anchor 1h',
                summary='Review conditioned alpha sleeve.',
                scope={'event_focus': {'candidate_id': 'cand-1', 'sleeve_id': 'sleeve-1'}},
                source_event_types=['event_setup'],
                linked_hypotheses=[],
                priority=5,
                status='open',
                confidence=0.6,
                novelty=0.4,
                urgency=0.7,
                owner_role='chief_strategist',
                case_thesis='Review alpha sleeve under current context.',
                next_wake_at_utc=None,
                last_decision='monitor',
            )
            graph = storage.load_case_context_graph('case-alpha', limit=16)
            node_kinds = {node['kind'] for node in graph['nodes']}
            edge_types = {edge['relation_type'] for edge in graph['edges']}
            self.assertIn('alpha_candidate', node_kinds)
            self.assertIn('alpha_sleeve', node_kinds)
            self.assertIn('derived_from', edge_types)
            storage.close()

    def test_search_context_surface_returns_operator_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            hypothesis_key = storage.upsert_hypothesis(
                run_id="run-search",
                title="PRIMARY Compression Thesis",
                thesis="Compression with responsive flow may be a viable sleeve.",
                venue_scope=["primary_perp"],
                expression_preferences=["perp"],
                confidence=0.7,
                novelty=0.4,
                urgency=0.5,
                support=["alpha lab support"],
                counter=["macro fragility"],
                next_review_at_utc=None,
                status="watch",
            )
            storage.apply_memory_actions(
                run_id="run-search",
                memory_actions={
                    "memory_notes": [
                        {
                            "scope": "global",
                            "title": "Compression lesson",
                            "body_markdown": "Avoid chasing compression breaks without flow confirmation.",
                            "hypothesis_key": hypothesis_key,
                        }
                    ]
                },
            )
            rows = storage.search_context_surface(query_text="compression flow", limit=8)
            self.assertTrue(rows)
            self.assertTrue(any("Compression" in str(row.get("title")) for row in rows))
            self.assertTrue(all("summary" in row for row in rows))
            storage.close()

    def test_sync_alpha_lab_research_memory_builds_forum_hypothesis_and_notes_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            alpha_pack = {
                'enabled': True,
                'lab_run_key': 'lab-run-memory',
                'validation_state': 'deployment_ready',
                'actionability': 'validated_sleeve_supervision',
                'as_of_utc': '2026-03-22T20:00:00Z',
                'summary': {'candidate_count': 1, 'promoted_sleeve_count': 1, 'challenger_sleeve_count': 0, 'focus_count': 1},
                'evaluation_contract': {'mechanism': 'event_conditioned_policy'},
                'manifest': {'manifest_id': 'manifest-memory'},
                'current_context': {'flow_context_score': 0.93, 'macro_context_score': 0.42},
                'data_quality_snapshot': {'data_confidence_score': 0.94},
                'candidates': [{
                    'candidate_id': 'cand-memory',
                    'family_stream_id': 'family-memory',
                    'indicator_type': 'moving_anchor',
                    'timeframe': '1h',
                    'approach_side': 'from_above',
                    'stop_distance_pct': 1.0,
                    'holding_hours': 6,
                    'status': 'ready',
                    'expectancy_bps': 16.0,
                    'recent_expectancy_bps': 14.0,
                    'event_count': 24,
                    'significance_score': 0.82,
                    'predicate_summary': 'flow_context_score>=0.8000 (q75_or_higher)',
                    'predicate_fields': ['flow_context_score'],
                    'predicate': {'clauses': [{'field': 'flow_context_score', 'op': 'gte', 'value': 0.8, 'label': 'q75_or_higher'}]},
                    'support_ratio': 0.5,
                    'edge_lift_bps': 7.0,
                    'drift_status': 'stable',
                    'tail_10_bps': -12.0,
                }],
                'sleeves': [{
                    'sleeve_id': 'sleeve-memory',
                    'candidate_id': 'cand-memory',
                    'promotion_state': 'promoted',
                    'mechanism': 'event_conditioned_policy',
                    'active_expression': {'indicator_type': 'moving_anchor', 'timeframe': '1h', 'predicate_summary': 'flow_context_score>=0.8000 (q75_or_higher)'},
                    'risk_envelope': {'stop_distance_pct': 1.0, 'holding_hours': 6, 'support_ratio': 0.5},
                    'monitoring_contract': {'significance_score': 0.82, 'edge_lift_bps': 7.0, 'recent_expectancy_bps': 14.0, 'drift_status': 'stable'},
                }],
                'latest_research': {
                    'research_key': 'research-memory',
                    'request': {'title': 'Continuous alpha discovery'},
                    'summary': 'One conditioned sleeve remains deployable.',
                    'validation_state': 'candidate_ready',
                    'scoreboard': {'focus_count': 1, 'search_diagnostics': {'evaluated_predicate_count': 22, 'accepted_predicate_count': 5}},
                    'promotions': [{
                        'candidate_key': 'cand-memory',
                        'indicator_type': 'moving_anchor',
                        'timeframe': '1h',
                        'approach_side': 'from_above',
                        'predicate_summary': 'flow_context_score>=0.8000 (q75_or_higher)',
                    }],
                    'retirement_updates': [{
                        'candidate_key': 'cand-retired',
                        'indicator_type': 'window_anchor',
                        'timeframe': '4h',
                        'approach_side': 'from_above',
                        'predicate_summary': 'macro_context_score<=-0.7000 (q25_or_lower)',
                        'reason': 'degraded_or_broken',
                    }],
                    'rejected_candidates': [{
                        'candidate_key': 'cand-rejected',
                        'indicator_type': 'window_anchor',
                        'timeframe': '4h',
                        'approach_side': 'from_below',
                        'predicate_summary': 'options_context_score>=0.7500 (q75_or_higher)',
                        'reason': 'recent_expectancy_non_positive',
                    }],
                    'generated_at_utc': '2026-03-22T20:01:00Z',
                },
            }
            storage.sync_alpha_lab_context(alpha_pack)
            storage.sync_alpha_lab_research_memory(
                run_id='run-alpha-memory',
                alpha_lab_pack=alpha_pack,
                truth_anchor={'packet_hash': 'packet-1'},
            )
            storage.sync_alpha_lab_research_memory(
                run_id='run-alpha-memory-2',
                alpha_lab_pack=alpha_pack,
                truth_anchor={'packet_hash': 'packet-1'},
            )
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.active_hypotheses), 1)
            self.assertEqual(len(snapshot.recent_posts), 2)
            self.assertEqual(len(snapshot.memory_notes), 2)
            row = storage._execute("select count(*) as n from hypotheses").fetchone()
            self.assertEqual(int(row["n"]), 2)
            closed = storage._execute("select count(*) as n from hypotheses where status = 'closed'").fetchone()
            self.assertEqual(int(closed["n"]), 1)
            hypothesis_key = snapshot.active_hypotheses[0]['hypothesis_key']
            graph = storage.load_hypothesis_context_graph(hypothesis_key, limit=16)
            node_kinds = {node['kind'] for node in graph['nodes']}
            edge_types = {edge['relation_type'] for edge in graph['edges']}
            self.assertIn('alpha_research_run', node_kinds)
            self.assertIn('hypothesis', node_kinds)
            self.assertIn('updates', edge_types)
            self.assertIn('supports', edge_types)
            storage.close()

    def test_indicator_request_lifecycle_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            key = storage.create_indicator_request(
                run_id='run2',
                requester_role='regime_scout',
                title='Anchored volatility compression label',
                objective='Track post-break compression around multi-session anchors.',
                hypothesis_key=None,
                owner_role='quant_engineer',
                ownership_mode='agent_owned',
                label_namespace='agent.vol_compression',
                target_repo='/abs/path/to/target-repo',
                scope_markdown='PRIMARY only, 5m cadence, no retroactive relabeling.',
                data_sources=['market_indicator', 'market_core'],
                proposed_formula='rolling std of anchored distance',
                backfill_window='30d',
                validation_notes='Compare against existing zscore family.',
                validation_contract=['replay_consistency', 'backfill_sanity'],
                request_contract={'owner_role': 'quant_engineer', 'ownership_mode': 'agent_owned'},
                priority=4,
            )
            request = storage.load_indicator_request(key)
            self.assertIsNotNone(request)
            self.assertEqual(request['status'], 'proposed')
            self.assertEqual(request['owner_role'], 'quant_engineer')
            self.assertEqual(request['ownership_mode'], 'agent_owned')
            self.assertEqual(request['validation_contract'], ['replay_consistency', 'backfill_sanity'])
            self.assertEqual(request['request_contract']['owner_role'], 'quant_engineer')
            storage.approve_indicator_request(
                request_key=key,
                approved_by='operator',
                approval_scope={
                    'owner_role': 'quant_engineer',
                    'ownership_mode': 'agent_owned',
                    'max_backfill_days': 30,
                    'target_repo': '/abs/path/to/target-repo',
                },
                operator_notes='approved for planning only',
            )
            request = storage.load_indicator_request(key)
            self.assertEqual(request['status'], 'approved')
            storage.record_event(
                run_id='run2',
                event_type='indicator_request_approved',
                severity='normal',
                title='Indicator request approved',
                body_markdown='Operator approved the engineering scope.',
                payload={'request_key': key},
            )
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.indicator_requests), 1)
            event_types = {row['event_type'] for row in snapshot.recent_events}
            self.assertIn('operator_review_required', event_types)
            self.assertIn('indicator_request_approved', event_types)
            storage.close()

    def test_truth_scoring_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            storage.record_adjudications(
                run_id='run_truth',
                adjudications=[{
                    'hypothesis_key': 'hypo-1',
                    'disposition': 'monitor',
                    'provisional_truth': 'The desk should watch, not act.',
                    'strongest_dissent': 'Momentum could break higher.',
                    'adjudication_confidence': 0.68,
                    'settlement_horizon': 'session',
                    'settlement_deadline_utc': None,
                    'settlement_criteria': ['No clean acceptance above resistance'],
                    'abstention_rationale': 'Evidence is mixed.',
                    'support_summary': ['flow is soft'],
                    'dissent_summary': ['macro is supportive'],
                }],
            )
            keys = storage.record_forecast_contracts(
                run_id='run_truth',
                contracts=[{
                    'hypothesis_key': 'hypo-1',
                    'owner_role': 'chief_strategist',
                    'contract_kind': 'price_acceptance',
                    'question': 'Will PRIMARY accept above resistance this session?',
                    'prediction': 'No.',
                    'settlement_basis': 'session close review',
                    'settlement_deadline_utc': None,
                    'confidence': 0.66,
                    'linked_criteria': ['acceptance above resistance'],
                    'settlement_rules': [{
                        'rule_kind': 'price_threshold',
                        'subject_scope': 'hypothesis',
                        'subject_ref': 'hypo-1',
                        'operator': 'close_gte',
                        'threshold': 71000.0,
                        'source': 'primary_spot',
                        'market': 'spot',
                        'symbol': 'PRIMARY-USD',
                        'interval': '1h',
                        'horizon_hours': 24,
                    }],
                }],
            )
            storage.record_flaw_assessments(
                run_id='run_truth',
                source_role='research_skeptic',
                assessments=[{
                    'hypothesis_key': 'hypo-1',
                    'flaw_class': 'evidence_gap',
                    'severity': 0.8,
                    'should_block': True,
                    'title': 'Missing confirmation',
                    'body_markdown': 'The proposal lacks follow-through evidence.',
                    'repair_tests': ['confirm higher acceptance'],
                    'settlement_relevance': 'This determines whether abstention was right.',
                    'cited_sources': [],
                }],
            )
            storage.record_role_assessments(
                run_id='run_truth',
                source_role='chief_strategist',
                assessments=[{
                    'subject_role': 'research_skeptic',
                    'contribution_class': 'skepticism',
                    'provisional_credit': 0.9,
                    'rationale': 'Blocked a weak escalation.',
                }],
            )
            storage.record_process_report(
                run_id='run_truth',
                summary='Scarcity discipline held.',
                findings=[{'source_role': 'chief_strategist', 'title': 'Scarcity', 'finding': 'The desk avoided low-quality escalation.', 'evidence': ['mixed evidence'], 'recommended_action': 'publish_internal', 'publication_candidate': True}],
                metrics={'publication_candidate_count': 1},
                report_json_path=Path(tmp) / 'process_report.json',
                report_md_path=Path(tmp) / 'process_report.md',
            )
            storage.record_analysis_report(
                run_id='run_truth',
                request_key='analysis-1',
                request_title='Acceptance study',
                hypothesis_key='hypo-1',
                status='completed',
                summary='Acceptance remains unproven.',
                methodology=['sql aggregation'],
                key_findings=['No clean acceptance'],
                follow_up_questions=['Check next session'],
                cited_sources=[],
                created_artifacts=[],
                report_json_path=Path(tmp) / 'analysis.json',
                report_md_path=Path(tmp) / 'analysis.md',
                workspace_dir=Path(tmp) / 'analysis_workspace',
            )
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(keys), 1)
            self.assertEqual(len(snapshot.open_forecast_contracts), 1)
            self.assertEqual(len(snapshot.recent_process_reports), 1)
            self.assertEqual(len(snapshot.recent_process_publications), 1)
            self.assertEqual(snapshot.recent_process_publications[0]['title'], 'Scarcity')
            self.assertEqual(len(snapshot.recent_analysis_reports), 1)
            process_context = storage.load_recent_context_nodes(limit=16, kinds=['process_report', 'process_publication'])
            process_kinds = {row['kind'] for row in process_context}
            self.assertIn('process_report', process_kinds)
            self.assertIn('process_publication', process_kinds)
            storage.close()

    def test_scenario_analysis_report_writes_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / 'state.sqlite')
            hypothesis_key = storage.upsert_hypothesis(
                run_id='run-scenario',
                title='Macro spillover risk',
                thesis='Rates shock could trigger a second-order deleveraging path.',
                venue_scope=['primary_perp'],
                expression_preferences=['wait for path confirmation'],
                confidence=0.58,
                novelty=0.51,
                urgency=0.62,
                support=['rates vol rising'],
                counter=['spot demand resilient'],
                next_review_at_utc=None,
                status='watch',
            )
            storage.record_analysis_report(
                run_id='run-scenario',
                request_key='scenario-1',
                request_title='Rates shock path tree',
                hypothesis_key=hypothesis_key,
                request_kind='scenario_lab',
                context_key=hypothesis_key,
                status='completed',
                summary='A hawkish shock most likely forces a two-stage deleveraging path before reflexive stabilization.',
                methodology=['scenario tree', 'actor-state propagation'],
                key_findings=['Perp momentum reacts before allocators'],
                follow_up_questions=['Does options positioning confirm the path?'],
                cited_sources=[],
                created_artifacts=[],
                scenario_world={'actors': ['macro_desk', 'perp_momentum']},
                scenario_path_tree=[{'step': 'rates_up', 'probability': 0.6}],
                scenario_triggers=[{'label': 'funding inversion', 'why_it_matters': 'signals stress'}],
                scenario_missing_observables=['dealer gamma estimate'],
                report_json_path=root / 'scenario.json',
                report_md_path=root / 'scenario.md',
                workspace_dir=root / 'scenario_workspace',
            )
            reports = storage.load_recent_analysis_reports(limit=10)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]['request_kind'], 'scenario_lab')
            self.assertEqual(reports[0]['context_key'], hypothesis_key)
            graph = storage.load_hypothesis_context_graph(hypothesis_key, limit=12)
            node_kinds = {node['kind'] for node in graph['nodes']}
            self.assertIn('analysis_report', node_kinds)
            self.assertIn('scenario_run', node_kinds)
            self.assertIn('scenario_step', node_kinds)
            self.assertIn('scenario_trigger', node_kinds)
            self.assertTrue(storage.render_context_digest(scope_kind='hypothesis', scope_key=hypothesis_key, limit=8))
            storage.close()

    def test_case_context_graph_keeps_scenario_run_with_triggers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / 'state.sqlite')
            case_key = 'domain::packet_freshness'
            storage.upsert_case(
                run_id='run-case-scenario',
                case_key=case_key,
                case_kind='packet_freshness',
                title='PRIMARY Packet Freshness And Admissibility',
                summary='Track reopening conditions for PRIMARY directional routing.',
                scope={'symbol': 'PRIMARY-USD'},
                source_event_types=['wake'],
                linked_hypotheses=[],
                priority=4,
                status='watch',
                confidence=0.66,
                novelty=0.41,
                urgency=0.8,
                owner_role='chief_strategist',
                case_thesis='Routing should remain fail-closed until reopening conditions are machine-verifiable.',
                next_wake_at_utc=None,
                last_decision='monitor',
            )
            storage.record_analysis_report(
                run_id='run-case-scenario',
                request_key='scenario-case-1',
                request_title='Packet repair scenario tree',
                case_key=case_key,
                hypothesis_key=None,
                request_kind='scenario_lab',
                context_key=case_key,
                status='completed',
                summary='A repaired packet does not automatically justify directional risk.',
                methodology=['scenario tree'],
                key_findings=['Options skew still blocks easy upside'],
                follow_up_questions=['Does a second packet persist?'],
                cited_sources=[],
                created_artifacts=[],
                scenario_world={'actors': ['risk_manager', 'perp_momentum']},
                scenario_path_tree=[
                    {'title': 'base path', 'summary': 'Hold flat', 'actor': 'risk_manager'},
                    {'title': 'downside path', 'summary': 'Consider short only if momentum persists', 'actor': 'perp_momentum'},
                ],
                scenario_triggers=[
                    {'label': 'gate_reopen', 'description': 'Two confirmed packets'},
                    {'label': 'rollback_safety', 'description': 'Fail closed on quality slip'},
                ],
                scenario_missing_observables=['4h alignment'],
                report_json_path=root / 'scenario_case.json',
                report_md_path=root / 'scenario_case.md',
                workspace_dir=root / 'scenario_case_workspace',
            )
            graph = storage.load_case_context_graph(case_key, limit=6)
            node_kinds = [node['kind'] for node in graph['nodes']]
            self.assertIn('scenario_run', node_kinds)
            self.assertIn('scenario_trigger', node_kinds)
            views = graph.get('views', {})
            self.assertTrue(views.get('scenario_runs'))
            self.assertTrue(views.get('scenario_triggers'))
            storage.close()

    def test_proposal_ledger_and_audit_pack_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / 'state.sqlite')
            proposal_json = root / 'proposal_audit.json'
            proposal_md = root / 'proposal_audit.md'
            proposal_html = root / 'proposal_audit.html'
            proposal_json.write_text("{}", encoding="utf-8")
            proposal_md.write_text("# proposal", encoding="utf-8")
            proposal_html.write_text("<html></html>", encoding="utf-8")
            storage.upsert_proposal_ledger_entry(
                proposal_key='proposal-1',
                run_id='run-proposal',
                case_key='domain::market_regime',
                hypothesis_key='hypo-1',
                rank=1,
                action='buy',
                venue='primary_options',
                expression='call spread',
                thesis='Upside continuation remains underpriced.',
                why_now='Alignment across flow, options, and macro improved.',
                trigger_text='Acceptance above the weekly pivot.',
                invalidation='Fail back below the pivot.',
                position_interaction='flat',
                max_loss_expression='defined-risk structure only',
                confidence=0.72,
                novelty_score=0.64,
                numeric_evidence_state='supported',
                numeric_evidence_summary='Forecast challenger and experiment pack agree.',
                missing_context_warnings=['awaiting cleaner skew confirmation'],
                evaluation_mode='directional_long',
                entry_price=71000.0,
                entry_timestamp_ms=1_700_000_000_000,
                entry_timestamp_utc='2023-11-14T22:13:20Z',
                source_provider='coinbase_spot',
                source_market='spot',
                source_symbol='PRIMARY-USD',
                artifact_manifest={'proposal_report': 'proposal.json'},
                proposal_payload={'thesis': 'payload copy'},
                summary='buy primary_options | call spread',
            )
            storage.upsert_proposal_outcome(
                proposal_key='proposal-1',
                horizon_hours=24,
                status='settled',
                target_timestamp_ms=1_700_086_400_000,
                settled_timestamp_ms=1_700_086_400_000,
                realized_price=71950.0,
                realized_return_bps=133.80281690140845,
                signed_return_bps=133.80281690140845,
                max_favorable_bps=181.0,
                max_adverse_bps=-42.0,
                hit=True,
                confidence_bucket='0.65-0.80',
                outcome_label='strong_positive',
                notes='walk-forward shadow settlement',
            )
            storage.record_audit_pack(
                audit_key='audit-1',
                run_id='run-proposal',
                case_key='domain::market_regime',
                proposal_key='proposal-1',
                scope_kind='proposal',
                title='Proposal audit proposal-1',
                summary='Audit summary',
                report_json_path=proposal_json,
                report_md_path=proposal_md,
                report_html_path=proposal_html,
            )
            proposal = storage.load_proposal('proposal-1')
            self.assertIsNotNone(proposal)
            assert proposal is not None
            self.assertEqual(proposal['latest_outcome_status'], 'settled')
            self.assertAlmostEqual(float(proposal['latest_signed_return_bps']), 133.80281690140845)
            outcomes = storage.load_proposal_outcomes('proposal-1')
            self.assertEqual(len(outcomes), 1)
            self.assertTrue(outcomes[0]['hit'])
            scorecard = storage.load_proposal_scorecard()
            self.assertEqual(scorecard['proposal_count'], 1)
            self.assertEqual(scorecard['settled_outcome_count'], 1)
            self.assertEqual(scorecard['by_horizon'][0]['horizon_hours'], 24)
            self.assertAlmostEqual(float(scorecard['by_horizon'][0]['hit_rate']), 1.0)
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.recent_proposals), 1)
            self.assertEqual(len(snapshot.recent_audit_packs), 1)
            self.assertEqual(snapshot.recent_audit_packs[0]['proposal_key'], 'proposal-1')
            storage.close()

    def test_frontier_report_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            report_json = root / "frontier_report.json"
            report_md = root / "frontier_report.md"
            report_json.write_text("{}", encoding="utf-8")
            report_md.write_text("# frontier", encoding="utf-8")
            storage.record_frontier_report(
                source_run_id="run_source",
                frontier_run_id="frontier_1",
                status="completed",
                trigger_classification="wake",
                summary="A deeper PRIMARY structure hypothesis emerged.",
                body_markdown="The frontier lane found a cleaner formulation.",
                proposal_candidates=[{
                    "title": "Structure retest candidate",
                    "hypothesis_key": None,
                    "action": "monitor",
                    "venue": "primary_perp",
                    "expression": "monitor retest",
                    "thesis": "Retest quality matters more than first impulse.",
                    "why_now": "The material wake exposed a cleaner structure.",
                    "trigger": "acceptance on retest",
                    "invalidation": "failed acceptance",
                    "max_loss_expression": "no trade until acceptance",
                    "confidence": 0.68,
                    "novelty_score": 0.72,
                    "urgency": 0.55,
                    "open_questions": ["Does options skew confirm?"],
                    "cited_sources": [],
                }],
                candidate_hypotheses=[],
                publication_candidates=[{
                    "title": "Why acceptance quality matters",
                    "summary": "The frontier lane found a cleaner structural discriminator.",
                    "body_markdown": "A public-facing note.",
                    "publication_target": "external",
                    "tags": ["primary", "structure"],
                    "evidence": ["material wake exposed the distinction"],
                }],
                indicator_requests=[],
                analysis_requests=[],
                operator_pings=[{
                    "severity": "warning",
                    "title": "Watch acceptance quality",
                    "message": "The new frontier thesis depends on retest acceptance.",
                    "why_operator_should_know": "This changes how later proposals should be judged.",
                }],
                open_questions=["Does the flow regime confirm the retest?"],
                report_json_path=report_json,
                report_md_path=report_md,
            )
            reports = storage.load_recent_frontier_reports(limit=10)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]["frontier_run_id"], "frontier_1")
            publications = storage.load_recent_frontier_publications(limit=10)
            self.assertEqual(len(publications), 1)
            self.assertEqual(publications[0]["publication_target"], "external")
            snapshot = storage.load_memory_snapshot(max_hypotheses=10, max_posts=10, max_notes=10, max_docket=10)
            self.assertEqual(len(snapshot.recent_frontier_reports), 1)
            self.assertEqual(len(snapshot.recent_frontier_publications), 1)
            self.assertTrue(storage.has_frontier_report_for_source_run("run_source"))
            context_rows = storage.query_context(query_text="acceptance quality", limit=12)
            context_kinds = {row["kind"] for row in context_rows}
            self.assertIn("frontier_report", context_kinds)
            self.assertIn("frontier_publication", context_kinds)
            storage.close()

    def test_role_execution_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / 'state.sqlite')
            run_dir = root / 'run_exec'
            run_dir.mkdir()
            prompt = run_dir / 'role_prompt.txt'
            output = run_dir / 'role_output.json'
            jsonl = run_dir / 'role_trace.jsonl'
            stderr = run_dir / 'role.stderr.txt'
            trace_events = run_dir / 'role.trace_events.json'
            workspace = run_dir / 'analysis_workspace'
            workspace.mkdir()
            workspace_manifest = workspace / 'workspace_manifest.json'
            for path, body in {
                prompt: 'prompt',
                output: '{"ok": true}',
                jsonl: '{\"type\":\"thread.started\",\"thread_id\":\"thread-1\"}\n',
                stderr: '',
                trace_events: '[]\n',
                workspace_manifest: '{\"files\": []}\n',
            }.items():
                path.write_text(body, encoding='utf-8')
            execution_key = storage.record_role_execution(
                run_id='run_exec',
                role_name='analysis_worker',
                metadata={
                    'artifact_stem': 'analysis__demo',
                    'model': 'gpt-5.4',
                    'reasoning_effort': 'xhigh',
                    'approval_policy': 'never',
                    'sandbox_mode': 'workspace-write',
                    'web_search_enabled': True,
                    'duration_sec': 12.5,
                    'prompt_chars': 100,
                    'jsonl_chars': 50,
                    'stderr_chars': 0,
                    'trace_event_count': 2,
                    'command_count': 1,
                    'web_search_count': 1,
                    'agent_message_count': 0,
                    'thread_id': 'thread-1',
                    'trace_sha256': 'trace-hash',
                    'prompt_sha256': 'prompt-hash',
                    'output_sha256': 'output-hash',
                    'schema_path': '/tmp/schema.json',
                    'artifacts': {
                        'prompt_path': str(prompt),
                        'output_path': str(output),
                        'jsonl_path': str(jsonl),
                        'stderr_path': str(stderr),
                        'trace_events_path': str(trace_events),
                        'prompt_sha256': 'prompt-artifact-hash',
                        'output_sha256': 'output-artifact-hash',
                        'jsonl_sha256': 'jsonl-artifact-hash',
                        'stderr_sha256': 'stderr-artifact-hash',
                        'trace_events_sha256': 'trace-events-artifact-hash',
                    },
                    'trace_events': [
                        {'event_index': 1, 'event_type': 'thread.started', 'item_id': None, 'item_type': None, 'status': None, 'command_text': None, 'query_text': None, 'message_excerpt': None, 'exit_code': None, 'aggregated_output_excerpt': None, 'raw_event': {'type': 'thread.started'}},
                        {'event_index': 2, 'event_type': 'item.completed', 'item_id': 'item_1', 'item_type': 'command_execution', 'status': 'completed', 'command_text': 'echo ok', 'query_text': None, 'message_excerpt': None, 'exit_code': 0, 'aggregated_output_excerpt': 'ok', 'raw_event': {'type': 'item.completed'}},
                    ],
                },
                workspace_dir=workspace,
                workspace_manifest_path=workspace_manifest,
                workspace_manifest_sha256='workspace-manifest-hash',
            )
            row = storage._execute('select * from role_executions where execution_key = ?', (execution_key,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['role_name'], 'analysis_worker')
            self.assertEqual(row['command_count'], 1)
            self.assertEqual(row['workspace_manifest_sha256'], 'workspace-manifest-hash')
            events = storage._execute('select * from role_trace_events where execution_key = ? order by event_index', (execution_key,)).fetchall()
            self.assertEqual(len(events), 2)
            self.assertEqual(events[1]['item_type'], 'command_execution')
            self.assertEqual(events[1]['command_text'], 'echo ok')
            storage.close()


    def test_run_bootstrap_failure_and_recent_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            run_dir = Path(tmp) / 'runs' / 'run3'
            run_dir.mkdir(parents=True)
            storage.record_run_bootstrap('run3', run_dir)
            storage.record_run_failure('run3', 'chief: RuntimeError: provider timeout')
            recent = storage.load_recent_runs(limit=10)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]['status'], 'failed')
            self.assertEqual(recent[0]['chief_decision'], 'error')
            storage.close()

    def test_mark_incomplete_runs_failed_marks_running_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            run_dir = Path(tmp) / 'runs' / 'run4'
            run_dir.mkdir(parents=True)
            storage.record_run_bootstrap('run4', run_dir)
            storage.record_run_start('run4', run_dir, 'packet-hash', {'classification': 'wake'})
            updated = storage.mark_incomplete_runs_failed('interrupted before completion')
            row = storage._execute('select status, chief_decision, summary, completed_at_utc from runs where run_id = ?', ('run4',)).fetchone()
            self.assertEqual(updated, 1)
            self.assertEqual(row['status'], 'failed')
            self.assertEqual(row['chief_decision'], 'error')
            self.assertEqual(row['summary'], 'interrupted before completion')
            self.assertIsNotNone(row['completed_at_utc'])
            storage.close()

    def test_load_case_hypotheses_excludes_retired_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / 'state.sqlite')
            active_key = storage.upsert_hypothesis(
                run_id='run_case',
                title='Active thesis',
                thesis='Still live.',
                venue_scope=['primary_perp'],
                expression_preferences=['monitor'],
                confidence=0.6,
                novelty=0.4,
                urgency=0.5,
                support=['fresh evidence'],
                counter=[],
                next_review_at_utc=None,
                status='watch',
            )
            retired_key = storage.upsert_hypothesis(
                run_id='run_case',
                title='Retired thesis',
                thesis='No longer relevant.',
                venue_scope=['primary_perp'],
                expression_preferences=['monitor'],
                confidence=0.2,
                novelty=0.1,
                urgency=0.1,
                support=[],
                counter=['superseded'],
                next_review_at_utc=None,
                status='retired',
            )
            storage.upsert_case(
                case_key='domain::portfolio_interaction',
                case_kind='portfolio_interaction',
                title='Portfolio interaction',
                scope={},
                status='open',
                source_event_types=['position_update'],
                summary='Check live exposure.',
                case_thesis='Evaluate the active portfolio context.',
                owner_role=None,
                priority=5,
                confidence=0.5,
                novelty=0.4,
                urgency=0.6,
                linked_hypotheses=[active_key, retired_key],
                run_id='run_case',
                last_decision='watch',
                next_wake_at_utc=None,
            )
            hypotheses = storage.load_case_hypotheses('domain::portfolio_interaction')
            self.assertEqual([item['hypothesis_key'] for item in hypotheses], [active_key])
            storage.close()

    def test_research_job_lifecycle_and_case_nudge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            storage.upsert_case(
                run_id="run_async",
                case_key="domain::market_regime",
                case_kind="market_regime",
                title="PRIMARY Market Structure And Regime",
                summary="Watch acceptance.",
                scope={},
                source_event_types=["price_move"],
                linked_hypotheses=[],
                priority=5,
                status="watch",
                confidence=0.5,
                novelty=0.4,
                urgency=0.6,
                owner_role="chief_strategist",
                case_thesis="Acceptance is unresolved.",
                next_wake_at_utc="2099-01-01T00:00:00Z",
                last_decision="monitor",
            )
            row = storage.ensure_research_job(
                job_key="job-1",
                source_run_id="run_async",
                source_case_key="domain::market_regime",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Acceptance audit",
                objective="Replay the acceptance path.",
                priority=3,
                requested_by_roles=["regime_scout"],
                request_payload={"request_key": "analysis-1"},
                job_dir=root / "research_jobs" / "job-1",
            )
            self.assertEqual(row["status"], "queued")
            claimed = storage.claim_next_research_job(worker_id="worker-1")
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["job_key"], "job-1")
            self.assertEqual(claimed["status"], "running")
            storage.complete_research_job(
                job_key="job-1",
                summary="Replay completed.",
                result_payload={"status": "completed"},
                cited_sources=[],
                report_json_path=root / "report.json",
                report_md_path=root / "report.md",
            )
            completed = storage.load_research_job("job-1")
            self.assertEqual(completed["status"], "completed")
            self.assertEqual(storage.load_research_job_counts()["completed"], 1)
            self.assertEqual(len(storage.load_case_research_jobs("domain::market_regime")), 1)
            storage.nudge_case("domain::market_regime", next_wake_at_utc="2026-03-11T00:00:00Z")
            due_cases = storage.load_due_cases("2026-03-11T00:00:01Z")
            self.assertEqual([item["case_key"] for item in due_cases], ["domain::market_regime"])
            storage.close()

    def test_cancel_run_research_jobs_cancels_only_live_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            storage.ensure_research_job(
                job_key="job-queued",
                source_run_id="run_async",
                source_case_key="domain::market_regime",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Queued job",
                objective="Queued objective",
                priority=3,
                requested_by_roles=["regime_scout"],
                request_payload={"request_key": "queued-1"},
                job_dir=root / "research_jobs" / "job-queued",
            )
            storage.ensure_research_job(
                job_key="job-complete",
                source_run_id="run_async",
                source_case_key="domain::market_regime",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Completed job",
                objective="Completed objective",
                priority=3,
                requested_by_roles=["regime_scout"],
                request_payload={"request_key": "complete-1"},
                job_dir=root / "research_jobs" / "job-complete",
            )
            storage.complete_research_job(
                job_key="job-complete",
                summary="done",
                result_payload={"status": "completed"},
                cited_sources=[],
                report_json_path=root / "complete.json",
                report_md_path=root / "complete.md",
            )
            cancelled = storage.cancel_run_research_jobs("run_async", "cancelled for test")
            self.assertEqual(cancelled, ["job-queued"])
            self.assertEqual(storage.load_research_job("job-queued")["status"], "cancelled")
            self.assertEqual(storage.load_research_job("job-complete")["status"], "completed")
            storage.close()

    def test_record_run_start_clears_prior_completion_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            run_dir = root / "runs" / "run-1"
            run_dir.mkdir(parents=True)
            storage.record_run_bootstrap("run-1", run_dir)
            storage.record_run_failure("run-1", "failed once")
            trigger_report = {"classification": "wake", "severity": "elevated"}
            storage.record_run_start("run-1", run_dir, "packet-1", trigger_report)
            row = storage.load_run("run-1")
            self.assertEqual(row["status"], "running")
            self.assertIsNone(row["completed_at_utc"])
            self.assertIsNone(row["chief_decision"])
            storage.close()

    def test_invalidate_incompatible_truth_retires_state_bound_reasoning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            truth_anchor = {"position_state_hash": "pos-a", "decision_gate_hash": "gate-a"}
            hypothesis_key = storage.upsert_hypothesis(
                run_id="run_truth",
                title="State-bound thesis",
                thesis="This only holds for the current position state.",
                venue_scope=["primary_perp"],
                expression_preferences=["monitor"],
                confidence=0.6,
                novelty=0.4,
                urgency=0.5,
                support=["current position state"],
                counter=[],
                next_review_at_utc=None,
                status="watch",
                truth_anchor=truth_anchor,
            )
            contract_keys = storage.record_forecast_contracts(
                run_id="run_truth",
                contracts=[
                    {
                        "owner_role": "chief_strategist",
                        "contract_kind": "state_check",
                        "question": "Will the current state persist?",
                        "prediction": "Yes",
                        "settlement_basis": "operator review",
                        "confidence": 0.55,
                        "linked_criteria": [],
                        "settlement_rules": [{
                            "rule_kind": "event_log",
                            "subject_scope": "run",
                            "subject_ref": "run_truth",
                            "operator": "count_gte",
                            "threshold": 1,
                            "event_type": "operator_review_required",
                        }],
                        "truth_anchor": truth_anchor,
                    }
                ],
                truth_anchor=truth_anchor,
            )
            summary = storage.invalidate_incompatible_truth(
                current_truth_anchor={"position_state_hash": "pos-b", "decision_gate_hash": "gate-a"},
                run_id="run_truth",
            )
            hypothesis = storage._execute(
                "select status from hypotheses where hypothesis_key = ?",
                (hypothesis_key,),
            ).fetchone()
            contract = storage._execute(
                "select status, settlement_outcome from forecast_contracts where contract_key = ?",
                (contract_keys[0],),
            ).fetchone()
            self.assertEqual(summary["invalidated_hypotheses"], 1)
            self.assertEqual(summary["invalidated_contracts"], 1)
            self.assertEqual(hypothesis["status"], "stale")
            self.assertEqual(contract["status"], "invalidated")
            self.assertEqual(contract["settlement_outcome"], "invalidated_by_truth_anchor")
            snapshot = storage.load_memory_snapshot(
                max_hypotheses=8,
                max_posts=4,
                max_notes=4,
                max_docket=4,
                truth_anchor={"position_state_hash": "pos-b", "decision_gate_hash": "gate-a"},
            )
            self.assertEqual([row["hypothesis_key"] for row in snapshot.active_hypotheses], [])
            storage.close()

    def test_query_context_records_memory_retrieval_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            storage.upsert_context_node(
                {
                    "node_key": "node-1",
                    "kind": "memory_note",
                    "scope_kind": "global",
                    "scope_key": None,
                    "parent_node_key": None,
                    "source_run_id": "run-1",
                    "source_case_key": None,
                    "source_hypothesis_key": None,
                    "title": "Liquidity lesson",
                    "abstract_markdown": "Liquidity deteriorates before weekend stress.",
                    "overview": {"signals": ["liquidity", "weekend"]},
                    "overview_text": "signals liquidity weekend",
                    "detail_artifact_path": None,
                    "detail_artifact_sha256": None,
                    "status": "active",
                    "importance": 0.8,
                    "hotness": 0.1,
                    "touch_count": 0,
                    "last_touched_at_utc": None,
                    "created_at_utc": "2026-03-23T00:00:00Z",
                    "updated_at_utc": "2026-03-23T00:00:00Z",
                    "metadata": {"source": "test"},
                    "metadata_text": "source test",
                }
            )
            rows = storage.query_context(
                query_text="liquidity weekend",
                limit=4,
                retrieval_attribution={"source_kind": "test_query", "source_run_id": "run-1"},
            )
            self.assertTrue(rows)
            events = storage.load_memory_retrieval_events(limit=4, source_kind="test_query")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["source_run_id"], "run-1")
            self.assertTrue(events[0]["selected_node_keys"])
            storage.close()

    def test_sync_alpha_lab_research_memory_records_study_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            alpha_pack = {
                "enabled": True,
                "lab_run_key": "lab-run-2",
                "validation_state": "deployment_ready",
                "actionability": "validated_sleeve_supervision",
                "as_of_utc": "2026-03-23T18:00:00Z",
                "summary": {"candidate_count": 1, "promoted_sleeve_count": 1},
                "evaluation_contract": {"mechanism": "event_conditioned_policy"},
                "manifest": {"manifest_id": "manifest-2"},
                "current_context": {"flow_context_score": 0.7},
                "data_quality_snapshot": {"data_confidence_score": 0.9},
                "candidates": [{
                    "candidate_id": "cand-2",
                    "indicator_type": "context_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "predicate_summary": "flow_context_score>=0.7",
                    "significance_score": 0.8,
                    "expectancy_bps": 12.0,
                    "recent_expectancy_bps": 10.0,
                    "judge_prior_score": 0.3,
                    "historical_reward_mean": 0.2,
                    "edge_lift_bps": 4.0,
                    "drift_status": "stable",
                }],
                "sleeves": [{
                    "sleeve_id": "sleeve-2",
                    "candidate_id": "cand-2",
                    "promotion_state": "promoted",
                    "mechanism": "event_conditioned_policy",
                    "active_expression": {"indicator_type": "context_anchor", "timeframe": "1h", "approach_side": "from_above", "predicate_summary": "flow_context_score>=0.7"},
                    "risk_envelope": {"stop_distance_pct": 1.0, "holding_hours": 6, "support_ratio": 0.4},
                    "monitoring_contract": {"significance_score": 0.8, "edge_lift_bps": 4.0, "recent_expectancy_bps": 10.0, "drift_status": "stable"},
                }],
                "latest_research": {
                    "research_key": "research-2",
                    "request": {"title": "Continuous alpha lab research"},
                    "summary": "Promoted one sleeve and rejected one branch.",
                    "research_charter": {"objective": "test"},
                    "program_boundary": {"planner": "typed_event_rule_program"},
                    "loop_discipline": {"keep_candidate_count": 1, "discard_candidate_count": 1},
                    "promotions": [{"candidate_key": "cand-2", "indicator_type": "context_anchor", "timeframe": "1h", "approach_side": "from_above", "predicate_summary": "flow_context_score>=0.7"}],
                    "retirement_updates": [],
                    "rejected_candidates": [{"indicator_type": "context_anchor", "timeframe": "1h", "approach_side": "from_below", "predicate_summary": "bad branch", "reason": "low support"}],
                    "ablations": [{"indicator_type": "context_anchor", "timeframe": "1h", "approach_side": "from_above", "predicate_summary": "drop options filter"}],
                    "generated_at_utc": "2026-03-23T18:01:00Z",
                },
            }
            storage.sync_alpha_lab_context(alpha_pack)
            storage.sync_alpha_lab_research_memory(run_id="run-alpha-2", alpha_lab_pack=alpha_pack, truth_anchor={"alpha_lab_run_key": "lab-run-2"})
            events = storage.load_study_events(limit=4, event_kind="alpha_lab_research_summary")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["payload"]["request"]["title"], "Continuous alpha lab research")
            self.assertEqual(events[0]["metrics"]["promotion_count"], 1)
            storage.close()

    def test_record_deployment_decision_writes_decision_and_study_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            preview = {
                "deployment_mode": "validated_sleeve_deployment",
                "lab_run_key": "lab-run-3",
                "active_sleeves": [{"sleeve_id": "s1", "weight": 0.6, "target_delta_weight": 0.6}],
                "monitoring_watchlist": [{"attention_key": "a1"}],
                "portfolio_blueprint": {"gross_target": 0.6, "net_target": 0.6, "hedge_directive": "none"},
                "portfolio_program": {"program_type": "portfolio_supervision_program.v1"},
                "review_triggers": {"blocking_reasons": [], "context_flags": ["live_inventory_present"], "top_attention_keys": ["a1"]},
            }
            decision_key = storage.record_deployment_decision(
                run_id="run-deploy",
                mandate_key="mandate-deploy",
                decision_kind="packet_preview",
                deployment_preview=preview,
                truth_anchor={"position_state_hash": "abc"},
            )
            decisions = storage.load_recent_deployment_decisions(limit=4)
            self.assertEqual(decisions[0]["decision_key"], decision_key)
            self.assertEqual(decisions[0]["portfolio_program"]["program_type"], "portfolio_supervision_program.v1")
            study_events = storage.load_study_events(limit=4, event_kind="deployment_decision")
            self.assertEqual(len(study_events), 1)
            self.assertEqual(study_events[0]["payload"]["decision_key"], decision_key)
            storage.close()

    def test_upsert_deployment_sleeve_writes_book_row_and_transition_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            entry = storage.upsert_deployment_sleeve(
                sleeve_id="sleeve-9",
                candidate_id="cand-9",
                status="shadow_active",
                approval_class="shadow_supervision",
                approved_by="operator",
                operator_notes="start in shadow only",
                weight_envelope={"max_weight": 0.35},
                activation_policy={"require_hedge": False},
                truth_anchor={"alpha_lab_run_key": "lab-9"},
                source_run_id="run-9",
            )
            self.assertEqual(entry["status"], "shadow_active")
            loaded = storage.load_deployment_sleeve("sleeve-9")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["approval_class"], "shadow_supervision")
            rows = storage.list_deployment_sleeves(statuses=["shadow_active"], limit=4)
            self.assertEqual(rows[0]["sleeve_id"], "sleeve-9")
            study_events = storage.load_study_events(limit=4, event_kind="deployment_sleeve_transition")
            self.assertEqual(len(study_events), 1)
            self.assertEqual(study_events[0]["payload"]["sleeve_id"], "sleeve-9")
            storage.close()

    def test_sync_alpha_lab_research_memory_dedupes_repeated_summary_and_candidate_posts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            alpha_pack = {
                "enabled": True,
                "lab_run_key": "lab-run-1",
                "validation_state": "deployment_ready",
                "actionability": "validated_sleeve_supervision",
                "candidates": [{
                    "candidate_id": "cand-1",
                    "indicator_type": "moving_anchor",
                    "timeframe": "1h",
                    "approach_side": "from_above",
                    "predicate_summary": "flow_context_score>=0.8",
                    "significance_score": 0.8,
                    "expectancy_bps": 12.0,
                    "recent_expectancy_bps": 11.0,
                    "judge_prior_score": 0.2,
                    "historical_reward_mean": 0.4,
                    "edge_lift_bps": 4.0,
                    "support_ratio": 0.5,
                    "drift_status": "stable",
                }],
                "sleeves": [{
                    "candidate_id": "cand-1",
                    "sleeve_id": "sleeve-1",
                    "promotion_state": "promoted",
                }],
                "latest_research": {
                    "research_key": "research-1",
                    "request": {"title": "Continuous alpha lab research"},
                    "summary": "Promoted one sleeve.",
                    "research_charter": {"objective": "test"},
                    "program_boundary": {"planner": "typed_event_rule_program"},
                    "loop_discipline": {"keep_candidate_count": 1, "discard_candidate_count": 0},
                    "promotions": [{
                        "candidate_key": "cand-1",
                        "indicator_type": "moving_anchor",
                        "timeframe": "1h",
                        "approach_side": "from_above",
                        "predicate_summary": "flow_context_score>=0.8",
                    }],
                    "retirement_updates": [],
                    "rejected_candidates": [],
                    "ablations": [],
                },
            }
            storage.sync_alpha_lab_research_memory(run_id="run-alpha-1", alpha_lab_pack=alpha_pack, truth_anchor={"alpha_lab_run_key": "lab-run-1"})
            first_post_count = storage._execute("select count(*) from forum_posts").fetchone()[0]
            first_hypothesis_count = storage._execute("select count(*) from hypotheses").fetchone()[0]
            first_event_count = storage._execute(
                "select count(*) from event_log where event_type = 'operator_review_required'"
            ).fetchone()[0]
            alpha_pack["lab_run_key"] = "lab-run-2"
            alpha_pack["latest_research"] = {**alpha_pack["latest_research"], "research_key": "research-2"}
            storage.sync_alpha_lab_research_memory(run_id="run-alpha-2", alpha_lab_pack=alpha_pack, truth_anchor={"alpha_lab_run_key": "lab-run-2"})
            second_post_count = storage._execute("select count(*) from forum_posts").fetchone()[0]
            second_hypothesis_count = storage._execute("select count(*) from hypotheses").fetchone()[0]
            second_event_count = storage._execute(
                "select count(*) from event_log where event_type = 'operator_review_required'"
            ).fetchone()[0]
            self.assertEqual(first_post_count, 2)
            self.assertEqual(second_post_count, 2)
            self.assertEqual(first_hypothesis_count, 1)
            self.assertEqual(second_hypothesis_count, 1)
            self.assertEqual(first_event_count, 1)
            self.assertEqual(second_event_count, 1)
            event = storage.load_events_after(0, limit=8)[0]
            self.assertEqual(event["payload"]["operator_review_kind"], "alpha_lab_promotion_review")
            storage.close()

    def test_create_indicator_request_emits_operator_review_event_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            request_key = storage.create_indicator_request(
                run_id="run-indicator",
                requester_role="chief_strategist",
                title="Need flow imbalance feature",
                objective="Build a bounded flow imbalance feature for PRIMARY.",
                hypothesis_key="hyp-1",
                label_namespace="agent.flow.imbalance",
                target_repo="/abs/path/to/target-repo",
                scope_markdown="Use PRIMARY trades and orderbook only.",
                data_sources=["market_core", "indicator"],
                proposed_formula="imbalance = bid_size / ask_size",
                backfill_window="7d",
                validation_notes="Check replay consistency.",
                priority=4,
                request_contract={"approval_required": True},
            )
            self.assertTrue(request_key)
            events = storage.load_events_after(0, limit=8)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event_type"], "operator_review_required")
            self.assertEqual(events[0]["payload"]["operator_review_kind"], "indicator_request_approval")
            self.assertEqual(events[0]["payload"]["request_key"], request_key)
            storage.create_indicator_request(
                run_id="run-indicator-2",
                requester_role="chief_strategist",
                title="Need flow imbalance feature",
                objective="Build a bounded flow imbalance feature for PRIMARY.",
                hypothesis_key="hyp-1",
                label_namespace="agent.flow.imbalance",
                target_repo="/abs/path/to/target-repo",
                scope_markdown="Use PRIMARY trades and orderbook only.",
                data_sources=["market_core", "indicator"],
                proposed_formula="imbalance = bid_size / ask_size",
                backfill_window="7d",
                validation_notes="Check replay consistency.",
                priority=4,
                request_contract={"approval_required": True},
            )
            repeated_events = storage.load_events_after(0, limit=8)
            self.assertEqual(len(repeated_events), 1)
            storage.close()

    def test_load_operator_review_queue_dedupes_events_and_includes_indicator_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp) / "state.sqlite")
            storage.record_operator_review_required(
                run_id="run_1",
                title="Review sleeve",
                body_markdown="Please review.",
                review_kind="alpha_lab_promotion_review",
                payload={"sleeve_id": "sleeve-1"},
            )
            storage.record_operator_review_required(
                run_id="run_2",
                title="Review sleeve duplicate",
                body_markdown="Please review again.",
                review_kind="alpha_lab_promotion_review",
                payload={"sleeve_id": "sleeve-1"},
            )
            storage.create_indicator_request(
                run_id="run_3",
                requester_role="quant_engineer",
                title="Need new feature",
                objective="Add a bounded indicator.",
                hypothesis_key=None,
                label_namespace="alpha",
                target_repo="collector",
                scope_markdown="bounded scope",
                data_sources=["market_core"],
                proposed_formula=None,
                backfill_window="14d",
                validation_notes=None,
                priority=5,
            )
            queue = storage.load_operator_review_queue(limit=8)
            alpha_events = [
                row
                for row in queue
                if row["queue_kind"] == "event" and row["payload"].get("sleeve_id") == "sleeve-1"
            ]
            self.assertEqual(len(alpha_events), 1)
            self.assertTrue(any(row["queue_kind"] == "indicator_request" for row in queue))
            storage.close()


if __name__ == '__main__':
    unittest.main()
