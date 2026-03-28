from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confinia.positions import fetch_position_backend, fetch_position_awareness


class DummySources:
    position_backend = {'enabled': True}


class DummyProgram:
    positions = {'require_all_enabled_sources': False, 'require_decision_safe': False}


class PositionTests(unittest.TestCase):
    @patch('confinia.positions._get_json')
    def test_position_backend_summary(self, mock_get_json) -> None:
        mock_get_json.side_effect = [
            {'ok': True, 'readiness': {'ready': False, 'reasons': ['wallet_missing']}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': 0.1, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [{'coin': 'PRIMARY', 'size': 0.5}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': 0.5},
            {'count': 0, 'orders': []},
        ]
        payload = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        self.assertTrue(payload['available'])
        self.assertEqual(payload['summary']['positions_count'], 1)
        self.assertEqual(payload['summary']['primary_position']['coin'], 'PRIMARY')
        self.assertTrue(payload['summary']['observation_ready'])
        self.assertFalse(payload['summary']['execution_ready'])

    @patch('confinia.positions._get_json')
    def test_position_backend_state_hash_ignores_mark_to_market_only_changes(self, mock_get_json) -> None:
        mock_get_json.side_effect = [
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': 0.1, 'metadata': {'positions': '0'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [], 'allOrders': [], 'price': 70000.0},
            {'coin': 'PRIMARY', 'size': 0.0, 'entryPrice': 0.0, 'liqPrice': 0.0, 'currentPrice': 70000.0, 'unrealizedPnl': 0.0, 'notionalUsd': 0.0},
            {'count': 0, 'orders': []},
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1005.0, 'netDelta': 0.2, 'metadata': {'positions': '0'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1005.0, 'allPositions': [], 'allOrders': [], 'price': 70100.0},
            {'coin': 'PRIMARY', 'size': 0.0, 'entryPrice': 0.0, 'liqPrice': 0.0, 'currentPrice': 70100.0, 'unrealizedPnl': 0.0, 'notionalUsd': 0.0},
            {'count': 0, 'orders': []},
        ]
        payload_a = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        payload_b = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        self.assertEqual(payload_a['summary']['positions_count'], 0)
        self.assertEqual(payload_b['summary']['positions_count'], 0)
        self.assertIsNone(payload_a['summary']['primary_position'])
        self.assertIsNone(payload_b['summary']['primary_position'])
        self.assertEqual(payload_a['state_hash'], payload_b['state_hash'])

    @patch('confinia.positions._get_json')
    def test_position_backend_state_hash_ignores_liq_price_drift_for_same_position(self, mock_get_json) -> None:
        mock_get_json.side_effect = [
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': -0.25, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [{'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 81234.5}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 81234.5},
            {'count': 0, 'orders': []},
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1012.0, 'netDelta': -0.25, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1012.0, 'allPositions': [{'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 79999.9}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 79999.9},
            {'count': 0, 'orders': []},
        ]
        payload_a = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        payload_b = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        self.assertNotEqual(payload_a['summary']['primary_position']['liqPrice'], payload_b['summary']['primary_position']['liqPrice'])
        self.assertEqual(payload_a['state_hash'], payload_b['state_hash'])

    @patch('confinia.positions._get_json')
    def test_position_backend_state_hash_changes_when_position_size_changes(self, mock_get_json) -> None:
        mock_get_json.side_effect = [
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': -0.25, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [{'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 81234.5}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': -0.25, 'entryPrice': 70200.0, 'liqPrice': 81234.5},
            {'count': 0, 'orders': []},
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1012.0, 'netDelta': -0.5, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1012.0, 'allPositions': [{'coin': 'PRIMARY', 'size': -0.5, 'entryPrice': 70210.0, 'liqPrice': 79999.9}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': -0.5, 'entryPrice': 70210.0, 'liqPrice': 79999.9},
            {'count': 0, 'orders': []},
        ]
        payload_a = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        payload_b = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        self.assertNotEqual(payload_a['state_hash'], payload_b['state_hash'])

    @patch('confinia.positions._get_json')
    def test_position_backend_state_hash_ignores_zero_size_position_rows(self, mock_get_json) -> None:
        mock_get_json.side_effect = [
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': 0.0, 'metadata': {'positions': '0'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': 0.0, 'entryPrice': 0.0},
            {'count': 0, 'orders': []},
            {'ok': True, 'readiness': {'ready': True, 'reasons': []}},
            {'readOnly': True},
            {'accountEquityUsd': 1000.0, 'netDelta': 0.0, 'metadata': {'positions': '1'}},
            {'activeCoin': 'PRIMARY', 'accountValue': 1000.0, 'allPositions': [{'coin': 'PRIMARY', 'size': 0.0, 'entryPrice': 0.0}], 'allOrders': []},
            {'coin': 'PRIMARY', 'size': 0.0, 'entryPrice': 0.0},
            {'count': 0, 'orders': []},
        ]
        payload_a = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        payload_b = fetch_position_backend({'enabled': True, 'base_url': 'http://127.0.0.1:8080'})
        self.assertEqual(payload_a['summary']['positions_count'], 0)
        self.assertEqual(payload_b['summary']['positions_count'], 0)
        self.assertIsNone(payload_a['summary']['primary_position'])
        self.assertIsNone(payload_b['summary']['primary_position'])
        self.assertEqual(payload_a['state_hash'], payload_b['state_hash'])

    def test_position_backend_supports_file_provider(self) -> None:
        sample = {
            'available': True,
            'summary': {'venue': 'position_backend', 'observation_ready': True, 'execution_ready': False},
            'state_hash': 'file-hash',
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'awareness.json'
            path.write_text('{"available": true, "summary": {"venue": "position_backend", "observation_ready": true, "execution_ready": false}, "state_hash": "file-hash"}', encoding='utf-8')
            payload = fetch_position_backend({'enabled': True, 'provider': 'file_position_awareness', 'awareness_json_path': str(path)})
        self.assertEqual(payload['summary'], sample['summary'])
        self.assertEqual(payload['state_hash'], sample['state_hash'])
        self.assertTrue(payload['available'])

    @patch('confinia.positions.fetch_position_backend')
    def test_position_awareness_distinguishes_observation_and_execution(self, mock_hl) -> None:
        mock_hl.return_value = {
            'enabled': True,
            'required': True,
            'available': True,
            'summary': {'venue': 'position_backend', 'observation_ready': True, 'execution_ready': False},
            'state_hash': 'hl',
        }
        payload = fetch_position_awareness(DummySources(), DummyProgram())
        self.assertTrue(payload['aggregate']['ready'])
        self.assertTrue(payload['aggregate']['observation_ready'])
        self.assertTrue(payload['aggregate']['decision_safe'])
        self.assertEqual(payload['aggregate']['completeness_state'], 'complete')
        self.assertEqual(payload['aggregate']['unlock_state'], 'decision_safe')
        self.assertFalse(payload['aggregate']['execution_ready'])
        self.assertFalse(payload['aggregate']['degraded'])

    @patch('confinia.positions.fetch_position_backend')
    def test_position_awareness_surfaces_partial_completeness(self, mock_hl) -> None:
        mock_hl.return_value = {
            'enabled': True,
            'required': True,
            'available': True,
            'summary': {'venue': 'position_backend', 'observation_ready': False, 'execution_ready': False},
            'state_hash': 'hl',
        }
        payload = fetch_position_awareness(DummySources(), DummyProgram())
        self.assertTrue(payload['aggregate']['ready'])
        self.assertFalse(payload['aggregate']['observation_ready'])
        self.assertFalse(payload['aggregate']['decision_safe'])
        self.assertEqual(payload['aggregate']['completeness_state'], 'partial')
        self.assertEqual(payload['aggregate']['unlock_state'], 'observe_only')
        self.assertIn('position_backend_required_observation_unready', payload['aggregate']['reason_codes'])


if __name__ == '__main__':
    unittest.main()
