from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from confinia.run_settlement import reconcile_run_after_async
from confinia.storage import Storage


class RunSettlementTests(unittest.TestCase):
    def test_reconcile_run_after_async_rewrites_settled_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_db = root / "state.sqlite"
            run_dir = root / "artifacts" / "runs" / "run_async"
            run_dir.mkdir(parents=True)
            truth_anchor = {"position_state_hash": "pos-a", "decision_gate_hash": "gate-a"}
            storage = Storage(state_db)
            storage.record_run_start(
                "run_async",
                run_dir,
                "packet-1",
                {"classification": "wake"},
                mandate_key="mandate-1",
                truth_anchor=truth_anchor,
            )
            storage.record_run_complete(
                "run_async",
                "waiting_research",
                "monitor",
                1800,
                "Initial result.",
                truth_anchor=truth_anchor,
            )
            storage.ensure_research_job(
                job_key="job-1",
                mandate_key="mandate-1",
                source_run_id="run_async",
                source_case_key="domain::market_regime",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Async corroboration",
                objective="Corroborate the case.",
                priority=3,
                requested_by_roles=["chief_strategist"],
                request_payload={"request_key": "analysis-1"},
                job_dir=root / "research_jobs" / "job-1",
                truth_anchor=truth_anchor,
            )
            storage.complete_research_job(
                job_key="job-1",
                summary="Async corroboration completed.",
                result_payload={"status": "completed"},
                cited_sources=[],
                report_json_path=root / "job-1.json",
                report_md_path=root / "job-1.md",
                truth_anchor=truth_anchor,
            )
            storage.close()

            (run_dir / "chief_strategist.json").write_text(
                json.dumps(
                    {
                        "cycle_decision": "monitor",
                        "recommended_sleep_seconds": 1800,
                        "executive_summary": "Initial result.",
                        "ranked_proposals": [],
                        "adjudications": [],
                        "forecast_contracts": [],
                        "process_findings": [],
                    },
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            (run_dir / "process_report.json").write_text(
                json.dumps({"summary": "Initial result.", "metrics": {}, "process_findings": []}, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            (run_dir / "run_manifest.json").write_text(
                json.dumps(
                    {
                        "case_manifests": [
                            {
                                "case_key": "domain::market_regime",
                                "case_kind": "market_regime",
                                "status": "watch",
                                "title": "Market regime",
                                "priority": 5,
                                "cycle_decision": "monitor",
                                "executive_summary": "Initial result.",
                                "provisional_truth_summary": "Still unresolved.",
                            }
                        ]
                    },
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            (run_dir / "mandate_evaluation.json").write_text(
                json.dumps({"completion_state": "waiting_research"}, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            (run_dir / "research_packet.json").write_text("{}", encoding="utf-8")

            program = SimpleNamespace(
                root=root,
                publishing={},
                website_export={},
                runtime={},
                resolve_path=lambda value: (root / value),
            )
            with patch("confinia.run_settlement.load_program", return_value=program), patch(
                "confinia.run_settlement.state_db_path", return_value=state_db
            ), patch(
                "confinia.run_settlement.artifact_root", return_value=root / "artifacts"
            ), patch(
                "confinia.run_settlement.build_audit_packs", return_value={"audit": "ok"}
            ), patch(
                "confinia.run_settlement.publish_site", return_value={"site": "ok"}
            ):
                payload = reconcile_run_after_async(
                    runtime_program_path=root / "ops" / "confinia" / "config" / "program.toml",
                    run_id="run_async",
                    force=True,
                )

            self.assertIsNotNone(payload)
            self.assertEqual(payload["status"], "completed")
            mandate_eval = json.loads((run_dir / "mandate_evaluation.json").read_text(encoding="utf-8"))
            self.assertEqual(mandate_eval["completion_state"], "completed")
            self.assertEqual(mandate_eval["completed_research_job_count"], 1)
            settled = json.loads((run_dir / "async_research_settlement.json").read_text(encoding="utf-8"))
            self.assertEqual(settled["counts"]["completed"], 1)
            run_row = Storage(state_db).load_run("run_async")
            self.assertEqual(run_row["status"], "completed")


if __name__ == "__main__":
    unittest.main()
