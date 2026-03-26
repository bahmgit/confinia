from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from confinia.audit_pack import build_audit_packs
from confinia.storage import Storage


class AuditPackTests(unittest.TestCase):
    def test_build_audit_packs_writes_run_and_proposal_exports(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "var" / "confinia" / "runs" / "run_audit"
            run_dir.mkdir(parents=True)
            storage = Storage(root / "state.sqlite")
            case_json = run_dir / "case_report.json"
            case_md = run_dir / "case_report.md"
            analysis_json = run_dir / "analysis_report.json"
            analysis_md = run_dir / "analysis_report.md"
            process_json = run_dir / "process_report.json"
            process_md = run_dir / "process_report.md"
            for path, body in (
                (case_json, json.dumps({"summary": "case"})),
                (case_md, "# case"),
                (analysis_json, json.dumps({"summary": "analysis"})),
                (analysis_md, "# analysis"),
                (process_json, json.dumps({"summary": "process"})),
                (process_md, "# process"),
            ):
                path.write_text(body, encoding="utf-8")
            storage.record_run_start("run_audit", run_dir, "packet", {"classification": "wake"})
            storage.record_run_complete("run_audit", "completed", "monitor", 3600, "audit summary")
            storage.upsert_proposal_ledger_entry(
                proposal_key="proposal-audit-1",
                run_id="run_audit",
                case_key="domain::cross_context_research",
                hypothesis_key="hypo-audit-1",
                rank=1,
                action="buy",
                venue="primary_options",
                expression="call spread",
                thesis="The cross-context stack favors continuation.",
                why_now="Flow, options, and macro aligned.",
                trigger_text="Acceptance above the pivot.",
                invalidation="Fail back below support.",
                position_interaction="flat",
                max_loss_expression="defined-risk only",
                confidence=0.78,
                novelty_score=0.62,
                numeric_evidence_state="supported",
                numeric_evidence_summary="Alpha lab and deployment packs aligned.",
                missing_context_warnings=[],
                evaluation_mode="directional_long",
                entry_price=71000.0,
                entry_timestamp_ms=1_700_000_000_000,
                entry_timestamp_utc="2023-11-14T22:13:20Z",
                source_provider="coinbase_spot",
                source_market="spot",
                source_symbol="PRIMARY-USD",
                artifact_manifest={"proposal_rank": 1},
                proposal_payload={"action": "buy"},
                summary="buy primary_options | call spread",
            )
            storage.upsert_proposal_outcome(
                proposal_key="proposal-audit-1",
                horizon_hours=24,
                status="settled",
                target_timestamp_ms=1_700_086_400_000,
                settled_timestamp_ms=1_700_086_400_000,
                realized_price=72050.0,
                realized_return_bps=147.88732394366192,
                signed_return_bps=147.88732394366192,
                max_favorable_bps=191.0,
                max_adverse_bps=-36.0,
                hit=True,
                confidence_bucket="0.65-0.80",
                outcome_label="strong_positive",
                notes="shadow settlement",
            )
            storage.record_case_report(
                case_key="domain::cross_context_research",
                run_id="run_audit",
                title="Cross-context case",
                case_kind="cross_context_research",
                status="watch",
                summary="Broad research remains constructive.",
                report_json_path=case_json,
                report_md_path=case_md,
                artifact_manifest={"dashboard_path": "dashboard/index.html"},
            )
            storage.record_analysis_report(
                run_id="run_audit",
                request_key="analysis-audit-1",
                request_title="Alignment study",
                hypothesis_key="hypo-audit-1",
                status="completed",
                summary="Alignment remains strong.",
                methodology=["aggregation"],
                key_findings=["Alignment held through the last session."],
                follow_up_questions=["Watch the next acceptance test."],
                cited_sources=[],
                created_artifacts=[],
                report_json_path=analysis_json,
                report_md_path=analysis_md,
                workspace_dir=run_dir / "analysis" / "analysis-audit-1",
                case_key="domain::cross_context_research",
            )
            storage.record_adjudications(
                run_id="run_audit",
                adjudications=[
                    {
                        "hypothesis_key": "hypo-audit-1",
                        "disposition": "promote",
                        "provisional_truth": "The thesis is actionable under defined risk.",
                        "strongest_dissent": "Macro could still invalidate quickly.",
                        "adjudication_confidence": 0.74,
                        "settlement_horizon": "multi_session",
                        "settlement_deadline_utc": None,
                        "settlement_criteria": ["Continuation holds through 24h."],
                        "abstention_rationale": "No abstention warranted.",
                        "support_summary": ["Alpha lab and deployment preview agree."],
                        "dissent_summary": ["Macro impulse is not yet fully confirmed."],
                    }
                ],
                case_key="domain::cross_context_research",
            )
            storage.record_forecast_contracts(
                run_id="run_audit",
                case_key="domain::cross_context_research",
                contracts=[
                    {
                        "hypothesis_key": "hypo-audit-1",
                        "owner_role": "chief_strategist",
                        "contract_kind": "continuation",
                        "question": "Will continuation hold through the next 24h?",
                        "prediction": "Yes.",
                        "settlement_basis": "24h close review",
                        "settlement_deadline_utc": None,
                        "confidence": 0.76,
                        "linked_criteria": ["Continuation holds."],
                        "settlement_rules": [
                            {
                                "rule_kind": "price_threshold",
                                "subject_scope": "hypothesis",
                                "subject_ref": "hypo-audit-1",
                                "operator": "close_gte",
                                "threshold": 72000.0,
                                "source": "primary_spot",
                                "market": "spot",
                                "symbol": "PRIMARY-USD",
                                "interval": "1h",
                                "horizon_hours": 24,
                            }
                        ],
                    }
                ],
            )
            manifest = build_audit_packs(
                storage=storage,
                run_id="run_audit",
                run_dir=run_dir,
                packet={"alpha_lab_pack": {"latest_research": {"research_key": "research-1", "summary": "Continuation target remains best calibrated."}}},
                chief_output={"cycle_decision": "propose", "executive_summary": "A defined-risk continuation proposal cleared the desk."},
                process_report={"summary": "The desk maintained strong challenge discipline."},
            )
            self.assertTrue(Path(manifest["run_report_json_path"]).exists())
            self.assertTrue(Path(manifest["run_report_md_path"]).exists())
            self.assertTrue(Path(manifest["run_report_html_path"]).exists())
            self.assertEqual(len(manifest["proposal_audits"]), 1)
            stored_packs = storage.load_run_audit_packs("run_audit")
            self.assertEqual(len(stored_packs), 2)
            proposal_pack = json.loads(Path(manifest["proposal_audits"][0]["report_json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(proposal_pack["proposal"]["proposal_key"], "proposal-audit-1")
            self.assertEqual(proposal_pack["latest_research"]["research_key"], "research-1")
            run_pack = json.loads(Path(manifest["run_report_json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(run_pack["proposal_scorecard"]["settled_outcome_count"], 1)
            self.assertGreaterEqual(len(run_pack["evidence_graph"]["nodes"]), 4)
            storage.close()


if __name__ == "__main__":
    unittest.main()
