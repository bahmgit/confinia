from datetime import datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from confinia.packet import build_research_packet


class _ProgramStub:
    def __init__(self):
        self.data = {"venue_scope": ["primary_perp", "primary_options", "cross_venue"], "symbol": "PRIMARY"}
        self.artifacts = {"chart_bucket_minutes": 15}
        self.codex = {"operator_directive_chars": 6000}
        self.prompting = dict(self.codex)
        self.research_packet = {
            "required_trade_windows": ["5m", "1h", "4h"],
            "directional_confirmation_windows": ["5m", "1h"],
            "max_trade_end_lag_ms": 120_000,
            "max_orderbook_age_ms": 120_000,
            "max_indicator_age_ms": 120_000,
            "min_trade_return_samples": 1,
            "required_consecutive_admissible_packets": 2,
            "max_confirmation_gap_ms": 3_600_000,
        }
        self.positions = {"require_decision_safe": True}
        self.deployment = {
            "max_active_sleeves": 8,
            "max_watchlist_rows": 8,
            "defensive_skew_abs_threshold": 0.03,
            "attention_state_factors": {"promoted": 1.0, "challenger": 0.7, "shadow": 0.35, "research": 0.15, "retired": 0.0},
            "trigger_factors": {"trigger": 1.0, "setup": 0.75, "monitor": 0.35},
            "significance_band_factors": {"high": 1.0, "medium": 0.7, "monitor": 0.4},
            "regime_thresholds": {
                "stressed_vol": 0.55,
                "stressed_macro": -0.45,
                "supportive_flow": 0.30,
                "supportive_macro": 0.15,
                "supportive_max_vol": 0.35,
                "fragile_options": 0.45,
                "fragile_macro": 0.0,
            },
            "alignment": {
                "promotion_promoted": 1.10,
                "promotion_challenger": 1.0,
                "promotion_other": 0.75,
                "drift_degrading": 0.8,
                "drift_broken": 0.25,
                "stressed_long": 0.45,
                "stressed_short": 0.75,
                "supportive_long": 1.05,
                "supportive_other": 0.75,
                "fragile": 0.85,
                "reduced_delta_regime_bonus": 1.05,
                "hedged_regime_bonus": 1.10,
            },
            "judge_alignment": {
                "judge_prior_weight": 0.10,
                "history_weight": 0.08,
                "controller_weight": 0.05,
                "minimum": 0.60,
                "maximum": 1.25,
            },
        }


class _DataSourcesStub:
    def __init__(self):
        self.market_core = {"symbol": "PRIMARY-USD"}
        self.market_indicator = {"symbol": "PRIMARY-USD"}
        self.macro = {"required": True, "overlay_json_path": ""}
        self.options = {"enabled": True, "required": True, "max_snapshot_age_ms": 300000, "max_expiries": 5, "health_json_path": ""}
        self.alpha_lab = {"enabled": False, "max_candidate_rows": 24, "max_attention_rows": 16, "max_focus_rows": 6, "max_sleeve_rows": 12}


class _SnapshotStub:
    active_hypotheses = []
    recent_posts = []
    memory_notes = []
    docket_items = []
    recent_events = []
    indicator_requests = []
    deployment_sleeves = []
    recent_deployment_decisions = []
    recent_packets = []


def _position_awareness_stub(*, primary_inventory_proven: bool) -> dict:
    primary_position = {"coin": "PRIMARY", "size": 0.25} if primary_inventory_proven else None
    position = {"coin": "PRIMARY", "size": 0.25 if primary_inventory_proven else 0.0}
    return {
        "aggregate": {"decision_safe": True, "execution_ready": False, "issues": []},
        "position_backend": {
            "summary": {
                "primary_position": primary_position,
                "primary_inventory_proven": primary_inventory_proven,
            },
            "position": position,
            "exposure": {
                "netDelta": 0.25 if primary_inventory_proven else 0.0,
                "instruments": [{"instrumentName": "PRIMARY", "size": 0.25, "netDelta": 0.25}] if primary_inventory_proven else [],
                "currencies": [{"currency": "PRIMARY", "netDelta": 0.25}] if primary_inventory_proven else [],
            },
        },
    }


class PacketTests(unittest.TestCase):
    def test_build_research_packet_allows_missing_macro_conn(self) -> None:
        temp_root = Path('/tmp/confinia-packet-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        with patch('confinia.packet.fetch_market_snapshot', return_value={'latest_trade': {'price': 70000.0}, 'latest_orderbook': {'spread_bps': 1.0}, 'windows': [], 'exchange': 'position_backend'}), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': []}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 123456780}), \
             patch('confinia.packet.latest_packet_timestamp', return_value=123456789):
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=_SnapshotStub(),
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=None,
                options_conn=object(),
                macro_issue='connection refused',
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness={'aggregate': {'observation_ready': True, 'execution_ready': False, 'issues': []}},
            )
        macro_db = packet['macro_pack']['macro_db']
        self.assertEqual(macro_db['regime_status'], 'unavailable')
        self.assertIn('macro_db_unavailable', macro_db['issues'][0])
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['panes']['macro']['status'], 'blocked')
        self.assertIn('macro:macro_db_unavailable: connection refused', gate['blocking_reasons'])
        self.assertEqual(packet['options_surface_pack']['underlying_price'], 70000.0)
        self.assertIn('alpha_lab_pack', packet)

    def test_build_research_packet_does_not_require_macro_overlay_when_db_is_healthy(self) -> None:
        temp_root = Path('/tmp/confinia-macro-overlay-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_200_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_200_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 4, 'return_bps': 6.0},
                    'trade_coverage': {
                        'requested_start_ms': 900_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': 900_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 300_000,
                        'requested_duration_ms': 300_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': 900_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '5m',
                        'timeframe_window_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 8, 'return_bps': 12.0},
                    'trade_coverage': {
                        'requested_start_ms': -2_400_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -2_400_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 3_600_000,
                        'requested_duration_ms': 3_600_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -2_400_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '1h',
                        'timeframe_window_ms': 3_600_000,
                    },
                    'derived_return_state': {'sample_count': 8},
                    'microstructure_stats': {'snapshots': 12},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 12, 'return_bps': 20.0},
                    'trade_coverage': {
                        'requested_start_ms': -13_200_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -13_200_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 14_400_000,
                        'requested_duration_ms': 14_400_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -13_200_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '4h',
                        'timeframe_window_ms': 14_400_000,
                    },
                    'derived_return_state': {'sample_count': 12},
                    'microstructure_stats': {'snapshots': 16},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '5m'},
            'microstructure_bar_source': 'indicator_spread_stats',
            'spread_bars': [{'bucket_ms': 900_000, 'avg_spread_bps': 1.2, 'samples': 6}],
        }
        previous_packet_path = temp_root / 'previous_packet.json'
        previous_packet_path.write_text(
            json.dumps(
                {
                    'freshness_and_lineage': {
                        'packet_timestamp_ms': 1_140_000,
                        'research_packet_hash': 'prev-hash',
                        'trade_window_lineage': [
                            {'label': '5m', 'admissible': True, 'direction_label': 'up'},
                            {'label': '1h', 'admissible': True, 'direction_label': 'up'},
                            {'label': '4h', 'admissible': True, 'direction_label': 'up'},
                        ],
                        'primary_decision_gate': {'status': 'admissible'},
                    }
                }
            ),
            encoding='utf-8',
        )
        snapshot = _SnapshotStub()
        snapshot.recent_packets = [
            {
                'packet_hash': 'prev-hash',
                'generated_at_utc': '2026-03-18T21:00:00Z',
                'packet_timestamp_ms': 1_140_000,
                'path': str(previous_packet_path),
            }
        ]
        macro_state = {
            'snapshot_ms': 1_190_000,
            'regime_status': 'observations',
            'regime_score': 0.2,
            'regime_confidence': 0.7,
            'insights': [],
            'issues': [],
        }
        data_sources = _DataSourcesStub()
        data_sources.macro = {'required': True, 'overlay_json_path': str(temp_root / 'missing_overlay.json')}
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_200_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_200_000}), \
             patch('confinia.packet.fetch_macro_state', return_value=macro_state), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_200_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=data_sources,
                storage_snapshot=snapshot,
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=object(),
                options_conn=object(),
                macro_issue=None,
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness={'aggregate': {'decision_safe': True, 'execution_ready': False, 'issues': []}},
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['panes']['macro']['status'], 'admissible')
        self.assertNotIn('macro:macro_overlay_missing', gate['blocking_reasons'])
        self.assertEqual(packet['macro_pack']['overlay_contract']['canonical_source'], 'macro_db')
        self.assertEqual(packet['macro_pack']['overlay_contract']['overlay_role'], 'supplemental')
        self.assertEqual(packet['flow_microstructure_pack']['bar_source'], 'indicator_spread_stats')
        self.assertEqual(packet['flow_microstructure_pack']['spread_bars'][0]['avg_spread_bps'], 1.2)
        self.assertEqual(packet['flow_microstructure_pack']['microstructure_windows'][0]['microstructure_stats']['snapshots'], 8)

    def test_build_research_packet_loads_alpha_lab_pack(self) -> None:
        temp_root = Path('/tmp/confinia-forecast-packet-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        forecast_dir = temp_root / 'forecast'
        forecast_dir.mkdir(exist_ok=True)
        latest_path = forecast_dir / 'latest_lab.json'
        latest_research_path = forecast_dir / 'latest_research.json'
        health_path = forecast_dir / 'health.json'
        as_of_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        latest_path.write_text(
            f'{{"as_of_ms": {as_of_ms}, "as_of_utc": "2026-03-12T00:00:00Z", "lab_run_key": "lab-1", "evidence_mode": "empirical_policy", "actionability": "event_driven_monitoring", "validation_state": "calibrating", "engine": {{"kind": "event_conditioned_policy_engine"}}, "evaluation_contract": {{"mechanism": "event_conditioned_policy"}}, "manifest": {{"manifest_id": "manifest-1"}}, "summary": {{"family_count": 1}}, "current_price": 70000.0, "current_context": {{"flow_context_score": 0.2}}, "candidates": [{{"candidate_id": "cand-1", "family_stream_id": "family-1", "indicator_type": "moving_anchor", "timeframe": "1h", "approach_side": "from_above", "predicate_summary": "flow_context_score>=0.8"}}], "focus": [{{"attention_key": "focus-1", "candidate_id": "cand-1", "level_id": "lvl-1", "indicator_type": "moving_anchor", "timeframe": "1h", "trigger_state": "setup", "significance_band": "high", "promotion_state": "challenger", "proximity_bps": 14.0}}], "attention": [{{"attention_key": "focus-1", "candidate_id": "cand-1", "trigger_state": "setup", "significance_band": "high"}}], "sleeves": [{{"sleeve_id": "sleeve-1", "candidate_id": "cand-1", "promotion_state": "challenger", "active_expression": {{"indicator_type": "moving_anchor", "timeframe": "1h", "approach_side": "from_above"}}, "risk_envelope": {{"stop_distance_pct": 1.0, "holding_hours": 6}}}}], "data_quality_snapshot": {{"data_confidence_score": 0.9}}}}',
            encoding='utf-8',
        )
        latest_research_path.write_text('{"research_key":"research-1","summary":"best family remains calibrated"}', encoding='utf-8')
        health_path.write_text('{"status":"ok","issues":[]}', encoding='utf-8')
        data_sources = _DataSourcesStub()
        data_sources.alpha_lab = {
            "enabled": True,
            "latest_json_path": str(latest_path),
            "latest_research_json_path": str(latest_research_path),
            "health_json_path": str(health_path),
            "max_snapshot_age_ms": 999999999999,
            "max_candidate_rows": 4,
            "max_attention_rows": 5,
            "max_focus_rows": 4,
            "max_sleeve_rows": 4,
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value={'latest_trade': {'price': 70000.0}, 'latest_orderbook': {'spread_bps': 1.0}, 'windows': [], 'exchange': 'position_backend'}), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': []}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 123456780}), \
             patch('confinia.packet.latest_packet_timestamp', return_value=123456789):
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=data_sources,
                storage_snapshot=_SnapshotStub(),
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=None,
                options_conn=object(),
                macro_issue='connection refused',
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness={'aggregate': {'observation_ready': True, 'execution_ready': False, 'issues': []}},
            )
        self.assertEqual(packet['alpha_lab_pack']['status'], 'ok')
        self.assertEqual(packet['alpha_lab_pack']['validation_state'], 'calibrating')
        self.assertEqual(packet['alpha_lab_pack']['lab_run_key'], 'lab-1')
        self.assertEqual(len(packet['alpha_lab_pack']['candidates']), 1)
        self.assertEqual(len(packet['alpha_lab_pack']['focus']), 1)
        self.assertEqual(len(packet['alpha_lab_pack']['attention']), 1)
        self.assertEqual(len(packet['alpha_lab_pack']['sleeves']), 1)
        self.assertIn('deployment_book_pack', packet)
        self.assertEqual(packet['deployment_book_pack']['summary']['entry_count'], 0)

    def test_build_research_packet_blocks_directional_routing_on_incomplete_windows(self) -> None:
        temp_root = Path('/tmp/confinia-freshness-packet-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_000_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_000_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 1, 'return_bps': 0.0},
                    'trade_coverage': {
                        'start_complete': True,
                        'end_complete': False,
                        'history_complete': False,
                        'end_lag_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 0},
                    'microstructure_stats': {'snapshots': 0},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 3, 'return_bps': 5.0},
                    'trade_coverage': {
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                    },
                    'derived_return_state': {'sample_count': 2},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 5, 'return_bps': 8.0},
                    'trade_coverage': {
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 12},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '7d'},
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_000_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_000_000}), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_000_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_000_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=_SnapshotStub(),
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=None,
                options_conn=object(),
                macro_issue='connection refused',
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness={'aggregate': {'decision_safe': True, 'execution_ready': False, 'issues': []}},
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['status'], 'blocked')
        self.assertFalse(gate['current_packet_admissible'])
        self.assertFalse(gate['inventory_management_allowed'])
        self.assertFalse(gate['directional_routing_allowed'])
        self.assertEqual(gate['mode'], 'blocked')
        self.assertIn('trade_windows:trade_window_end_incomplete:5m', gate['blocking_reasons'])

    def test_build_research_packet_allows_inventory_management_on_single_admissible_packet(self) -> None:
        temp_root = Path('/tmp/confinia-single-packet-management-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_200_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_200_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 4, 'return_bps': 6.0},
                    'trade_coverage': {
                        'requested_start_ms': 900_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': 900_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 300_000,
                        'requested_duration_ms': 300_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': 900_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '5m',
                        'timeframe_window_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 8, 'return_bps': 12.0},
                    'trade_coverage': {
                        'requested_start_ms': -2_400_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -2_400_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 3_600_000,
                        'requested_duration_ms': 3_600_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -2_400_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '1h',
                        'timeframe_window_ms': 3_600_000,
                    },
                    'derived_return_state': {'sample_count': 8},
                    'microstructure_stats': {'snapshots': 12},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 12, 'return_bps': 20.0},
                    'trade_coverage': {
                        'requested_start_ms': -13_200_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -13_200_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 14_400_000,
                        'requested_duration_ms': 14_400_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -13_200_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '4h',
                        'timeframe_window_ms': 14_400_000,
                    },
                    'derived_return_state': {'sample_count': 12},
                    'microstructure_stats': {'snapshots': 16},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '5m'},
        }
        macro_state = {
            'snapshot_ms': 1_190_000,
            'regime_status': 'observations',
            'regime_score': 0.2,
            'regime_confidence': 0.7,
            'insights': [],
            'issues': [],
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_200_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_200_000}), \
             patch('confinia.packet.fetch_macro_state', return_value=macro_state), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_200_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=_SnapshotStub(),
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=object(),
                options_conn=object(),
                macro_issue=None,
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness=_position_awareness_stub(primary_inventory_proven=True),
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['status'], 'admissible')
        self.assertTrue(gate['current_packet_admissible'])
        self.assertTrue(gate['inventory_management_allowed'])
        self.assertTrue(gate['primary_inventory_proven'])
        self.assertFalse(gate['directional_routing_allowed'])
        self.assertEqual(gate['mode'], 'inventory_management_only')
        self.assertEqual(gate['confirmation']['status'], 'blocked')
        self.assertIn('lineage_confirmation:need_2_consecutive_packets_have_1', gate['sponsorship_blocking_reasons'])

    def test_build_research_packet_keeps_single_admissible_packet_monitor_only_without_primary_inventory(self) -> None:
        temp_root = Path('/tmp/confinia-single-packet-monitor-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_200_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_200_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 4, 'return_bps': 6.0},
                    'trade_coverage': {
                        'requested_start_ms': 900_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': 900_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 300_000,
                        'requested_duration_ms': 300_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': 900_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '5m',
                        'timeframe_window_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 8, 'return_bps': 12.0},
                    'trade_coverage': {
                        'requested_start_ms': -2_400_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -2_400_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 3_600_000,
                        'requested_duration_ms': 3_600_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -2_400_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '1h',
                        'timeframe_window_ms': 3_600_000,
                    },
                    'derived_return_state': {'sample_count': 8},
                    'microstructure_stats': {'snapshots': 12},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 12, 'return_bps': 20.0},
                    'trade_coverage': {
                        'requested_start_ms': -13_200_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -13_200_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 14_400_000,
                        'requested_duration_ms': 14_400_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -13_200_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '4h',
                        'timeframe_window_ms': 14_400_000,
                    },
                    'derived_return_state': {'sample_count': 12},
                    'microstructure_stats': {'snapshots': 16},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '5m'},
        }
        macro_state = {
            'snapshot_ms': 1_190_000,
            'regime_status': 'observations',
            'regime_score': 0.2,
            'regime_confidence': 0.7,
            'insights': [],
            'issues': [],
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_200_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_200_000}), \
             patch('confinia.packet.fetch_macro_state', return_value=macro_state), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_200_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=_SnapshotStub(),
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=object(),
                options_conn=object(),
                macro_issue=None,
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness=_position_awareness_stub(primary_inventory_proven=False),
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['status'], 'admissible')
        self.assertTrue(gate['current_packet_admissible'])
        self.assertFalse(gate['inventory_management_allowed'])
        self.assertFalse(gate['primary_inventory_proven'])
        self.assertFalse(gate['directional_routing_allowed'])
        self.assertEqual(gate['mode'], 'monitor_only')
        self.assertEqual(gate['confirmation']['status'], 'blocked')

    def test_build_research_packet_requires_dual_packet_confirmation(self) -> None:
        temp_root = Path('/tmp/confinia-lineage-confirmation-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_200_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_200_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 4, 'return_bps': 6.0},
                    'trade_coverage': {
                        'requested_start_ms': 900_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': 900_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 300_000,
                        'requested_duration_ms': 300_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': 900_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '5m',
                        'timeframe_window_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 8, 'return_bps': 12.0},
                    'trade_coverage': {
                        'requested_start_ms': -2_400_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -2_400_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 3_600_000,
                        'requested_duration_ms': 3_600_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -2_400_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '1h',
                        'timeframe_window_ms': 3_600_000,
                    },
                    'derived_return_state': {'sample_count': 8},
                    'microstructure_stats': {'snapshots': 12},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 12, 'return_bps': 20.0},
                    'trade_coverage': {
                        'requested_start_ms': -13_200_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -13_200_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 14_400_000,
                        'requested_duration_ms': 14_400_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -13_200_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '4h',
                        'timeframe_window_ms': 14_400_000,
                    },
                    'derived_return_state': {'sample_count': 12},
                    'microstructure_stats': {'snapshots': 16},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '5m'},
        }
        previous_packet_path = temp_root / 'previous_packet.json'
        previous_packet_path.write_text(
            json.dumps(
                {
                    'freshness_and_lineage': {
                        'packet_timestamp_ms': 1_140_000,
                        'research_packet_hash': 'prev-hash',
                        'trade_window_lineage': [
                            {'label': '5m', 'admissible': True, 'direction_label': 'up'},
                            {'label': '1h', 'admissible': True, 'direction_label': 'up'},
                            {'label': '4h', 'admissible': True, 'direction_label': 'up'},
                        ],
                        'primary_decision_gate': {'status': 'admissible'},
                    }
                }
            ),
            encoding='utf-8',
        )
        snapshot = _SnapshotStub()
        snapshot.recent_packets = [
            {
                'packet_hash': 'prev-hash',
                'generated_at_utc': '2026-03-18T21:00:00Z',
                'packet_timestamp_ms': 1_140_000,
                'path': str(previous_packet_path),
            }
        ]
        macro_state = {
            'snapshot_ms': 1_190_000,
            'regime_status': 'observations',
            'regime_score': 0.2,
            'regime_confidence': 0.7,
            'insights': [],
            'issues': [],
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_200_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_200_000}), \
             patch('confinia.packet.fetch_macro_state', return_value=macro_state), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_200_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=snapshot,
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=object(),
                options_conn=object(),
                macro_issue=None,
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness=_position_awareness_stub(primary_inventory_proven=True),
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['status'], 'admissible')
        self.assertTrue(gate['current_packet_admissible'])
        self.assertTrue(gate['inventory_management_allowed'])
        self.assertTrue(gate['primary_inventory_proven'])
        self.assertTrue(gate['directional_routing_allowed'])
        self.assertTrue(gate['fresh_directional_sponsorship_allowed'])
        self.assertEqual(gate['mode'], 'directional_sponsorship_allowed')
        self.assertEqual(gate['confirmation']['status'], 'confirmed')
        self.assertEqual(len(gate['confirmation']['confirmed_packets']), 1)

    def test_build_research_packet_counts_admissible_predecessor_even_if_prior_sponsorship_was_blocked(self) -> None:
        temp_root = Path('/tmp/confinia-lineage-predecessor-test')
        temp_root.mkdir(exist_ok=True)
        for name in ['policy.toml', 'program.toml', 'data_sources.toml']:
            (temp_root / name).write_text('test', encoding='utf-8')
        market_state = {
            'latest_trade': {'price': 70000.0, 'timestamp_ms': 1_200_000},
            'latest_orderbook': {'spread_bps': 1.0, 'timestamp_ms': 1_200_000},
            'windows': [
                {
                    'label': '5m',
                    'trade_stats': {'trades': 4, 'return_bps': 6.0},
                    'trade_coverage': {
                        'requested_start_ms': 900_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': 900_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 300_000,
                        'requested_duration_ms': 300_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': 900_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '5m',
                        'timeframe_window_ms': 300_000,
                    },
                    'derived_return_state': {'sample_count': 4},
                    'microstructure_stats': {'snapshots': 8},
                },
                {
                    'label': '1h',
                    'trade_stats': {'trades': 8, 'return_bps': 12.0},
                    'trade_coverage': {
                        'requested_start_ms': -2_400_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -2_400_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 3_600_000,
                        'requested_duration_ms': 3_600_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -2_400_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '1h',
                        'timeframe_window_ms': 3_600_000,
                    },
                    'derived_return_state': {'sample_count': 8},
                    'microstructure_stats': {'snapshots': 12},
                },
                {
                    'label': '4h',
                    'trade_stats': {'trades': 12, 'return_bps': 20.0},
                    'trade_coverage': {
                        'requested_start_ms': -13_200_000,
                        'requested_end_ms': 1_200_000,
                        'available_start_ms': -13_200_000,
                        'available_end_ms': 1_200_000,
                        'available_duration_ms': 14_400_000,
                        'requested_duration_ms': 14_400_000,
                        'coverage_ratio': 1.0,
                        'start_complete': True,
                        'end_complete': True,
                        'history_complete': True,
                        'end_lag_ms': 0,
                        'source_first_bucket_ms': -13_200_000,
                        'source_last_bucket_ms': 1_140_000,
                        'bucket_timeframe': '4h',
                        'timeframe_window_ms': 14_400_000,
                    },
                    'derived_return_state': {'sample_count': 12},
                    'microstructure_stats': {'snapshots': 16},
                },
            ],
            'exchange': 'position_backend',
            'trade_bucket_source': {'timeframe': '5m'},
        }
        previous_packet_path = temp_root / 'previous_packet.json'
        previous_packet_path.write_text(
            json.dumps(
                {
                    'freshness_and_lineage': {
                        'packet_timestamp_ms': 1_140_000,
                        'research_packet_hash': 'prev-hash',
                        'trade_window_lineage': [
                            {'label': '5m', 'admissible': True, 'direction_label': 'up'},
                            {'label': '1h', 'admissible': True, 'direction_label': 'up'},
                            {'label': '4h', 'admissible': True, 'direction_label': 'up'},
                        ],
                        'primary_decision_gate': {
                            'status': 'blocked',
                            'current_packet_admissible': True,
                            'directional_routing_allowed': False,
                            'blocking_reasons': ['lineage_confirmation:need_2_consecutive_packets_have_1'],
                        },
                    }
                }
            ),
            encoding='utf-8',
        )
        snapshot = _SnapshotStub()
        snapshot.recent_packets = [
            {
                'packet_hash': 'prev-hash',
                'generated_at_utc': '2026-03-18T21:00:00Z',
                'packet_timestamp_ms': 1_140_000,
                'path': str(previous_packet_path),
            }
        ]
        macro_state = {
            'snapshot_ms': 1_190_000,
            'regime_status': 'observations',
            'regime_score': 0.2,
            'regime_confidence': 0.7,
            'insights': [],
            'issues': [],
        }
        with patch('confinia.packet.fetch_market_snapshot', return_value=market_state), \
             patch('confinia.packet.fetch_indicator_state', return_value={'levels': [], 'state': [{'last_timestamp_ms': 1_200_000}]}), \
             patch('confinia.packet.fetch_trade_bars', return_value=[]), \
             patch('confinia.packet.fetch_options_surface_state', return_value={'issues': [], 'expiries': [], 'underlying_price': 70000.0, 'snapshot_ms': 1_200_000}), \
             patch('confinia.packet.fetch_macro_state', return_value=macro_state), \
             patch('confinia.packet.latest_packet_timestamp', return_value=1_200_000), \
             patch('confinia.packet.datetime') as mock_datetime:
            mock_datetime.now.return_value = datetime.fromtimestamp(1_200_000 / 1000.0, timezone.utc)
            mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            packet = build_research_packet(
                root=temp_root,
                program=_ProgramStub(),
                data_sources=_DataSourcesStub(),
                storage_snapshot=snapshot,
                market_conn=object(),
                indicator_conn=object(),
                macro_conn=object(),
                options_conn=object(),
                macro_issue=None,
                options_issue=None,
                symbol='PRIMARY',
                operator_directive='stay scarce',
                prompt_bundle_paths=[],
                policy_path=temp_root / 'policy.toml',
                program_path=temp_root / 'program.toml',
                data_sources_path=temp_root / 'data_sources.toml',
                position_awareness={'aggregate': {'decision_safe': True, 'execution_ready': False, 'issues': []}},
            )
        gate = packet['freshness_and_lineage']['primary_decision_gate']
        self.assertEqual(gate['status'], 'admissible')
        self.assertTrue(gate['current_packet_admissible'])
        self.assertTrue(gate['directional_routing_allowed'])
        self.assertEqual(gate['confirmation']['status'], 'confirmed')


if __name__ == '__main__':
    unittest.main()
