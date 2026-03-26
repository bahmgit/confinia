from pathlib import Path
import unittest

from confinia.governance import normalize_indicator_request_payload, validate_engineering_plan


class _ProgramStub:
    def __init__(self) -> None:
        self.quant_engineering = {
            "default_target_repo": "/abs/path/to/target-repo",
            "default_label_namespace": "agent",
            "allowed_target_repos": ["/abs/path/to/target-repo"],
            "allowed_namespace_roots": ["agent"],
            "require_owned_namespace": True,
            "max_backfill_days": 30,
            "default_validation_checks": ["replay_consistency", "backfill_sanity"],
            "owner_role": "quant_engineer",
            "ownership_mode": "agent_owned",
            "approval_required": True,
        }


class GovernanceTests(unittest.TestCase):
    def test_normalize_indicator_request_payload_sets_owned_contract(self) -> None:
        program = _ProgramStub()
        request = normalize_indicator_request_payload(
            request={
                "title": "Compression label",
                "objective": "Track anchored compression.",
                "label_namespace": "agent.flow.compression",
                "scope_markdown": "PRIMARY only.",
                "data_sources": ["market_core", "market_indicator"],
                "backfill_window": "14d",
                "priority": 3,
            },
            requester_role="flow_scout",
            program=program,
        )
        self.assertEqual(request["owner_role"], "quant_engineer")
        self.assertEqual(request["ownership_mode"], "agent_owned")
        self.assertEqual(request["target_repo"], "/abs/path/to/target-repo")
        self.assertEqual(request["request_contract"]["namespace_root"], "agent")
        self.assertEqual(request["request_contract"]["backfill_days"], 14)
        self.assertEqual(request["validation_contract"], ["replay_consistency", "backfill_sanity"])

    def test_validate_engineering_plan_enforces_request_contract(self) -> None:
        program = _ProgramStub()
        request_row = {
            "request_key": "req-1",
            "owner_role": "quant_engineer",
            "ownership_mode": "agent_owned",
            "label_namespace": "agent.flow.compression",
            "target_repo": "/abs/path/to/target-repo",
            "backfill_window": "14d",
            "data_sources": ["market_core", "market_indicator"],
            "approval_scope": {
                "owner_role": "quant_engineer",
                "ownership_mode": "agent_owned",
                "label_namespace_prefix": "agent",
                "target_repo": "/abs/path/to/target-repo",
                "max_backfill_days": 14,
                "allowed_data_sources": ["market_core", "market_indicator"],
                "required_validation_checks": ["replay_consistency"],
            },
        }
        result = validate_engineering_plan(
            engineer_output={
                "request_key": "req-1",
                "decision": "plan",
                "indicator_spec": {
                    "owner_role": "quant_engineer",
                    "ownership_mode": "agent_owned",
                    "label_namespace": "agent.flow.compression",
                    "target_repo": "/abs/path/to/target-repo",
                    "backfill_window": "14d",
                    "data_sources": ["market_core"],
                },
                "validation_contract": ["replay_consistency", "backfill_sanity"],
            },
            request_row=request_row,
            program=program,
        )
        self.assertEqual(result["approval_scope"]["target_repo"], "/abs/path/to/target-repo")
        self.assertIn("replay_consistency", result["validation_contract"])


if __name__ == "__main__":
    unittest.main()
