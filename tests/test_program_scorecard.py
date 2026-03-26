from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from confinia.program_scorecard import build_role_program_scorecard, scorecard_rows
from confinia.storage import Storage


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _metadata(*, stem: str, prompt_sha: str, output_sha: str, prompt_path: Path, output_path: Path, trace_id: str) -> dict:
    jsonl_path = output_path.with_suffix(".jsonl")
    stderr_path = output_path.with_suffix(".stderr.txt")
    trace_events_path = output_path.with_suffix(".trace.json")
    prompt_path.write_text(f"prompt {stem}\n", encoding="utf-8")
    jsonl_path.write_text("", encoding="utf-8")
    stderr_path.write_text("", encoding="utf-8")
    trace_events_path.write_text("[]\n", encoding="utf-8")
    return {
        "artifact_stem": stem,
        "model": "gpt-5",
        "reasoning_effort": "medium",
        "approval_policy": "never",
        "sandbox_mode": "workspace-write",
        "web_search_enabled": False,
        "duration_sec": 12.5,
        "prompt_chars": 1200,
        "jsonl_chars": 12,
        "stderr_chars": 0,
        "trace_event_count": 0,
        "command_count": 2,
        "web_search_count": 0,
        "agent_message_count": 0,
        "thread_id": "thread-1",
        "trace_sha256": trace_id,
        "prompt_sha256": prompt_sha,
        "output_sha256": output_sha,
        "schema_path": "/tmp/schema.json",
        "artifacts": {
            "prompt_path": str(prompt_path),
            "output_path": str(output_path),
            "jsonl_path": str(jsonl_path),
            "stderr_path": str(stderr_path),
            "trace_events_path": str(trace_events_path),
            "prompt_sha256": f"artifact-{prompt_sha}",
            "output_sha256": f"artifact-{output_sha}",
            "jsonl_sha256": "jsonl-sha",
            "stderr_sha256": "stderr-sha",
            "trace_events_sha256": "trace-events-sha",
        },
        "trace_events": [],
    }


class ProgramScorecardTests(unittest.TestCase):
    def test_analysis_worker_scorecard_groups_by_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            try:
                output_a = root / "analysis_a.json"
                _write_json(
                    output_a,
                    {
                        "role": "analysis_worker",
                        "request_key": "req-a",
                        "request_title": "Scenario A",
                        "hypothesis_key": "hypo-1",
                        "request_kind": "scenario_lab",
                        "status": "completed",
                        "summary": "Completed scenario run.",
                        "methodology": ["scenario world review", "path compression"],
                        "key_findings": ["finding-1", "finding-2"],
                        "follow_up_questions": ["question-1"],
                        "scenario_path_tree": [
                            {
                                "title": "path-1",
                                "summary": "Continuation path.",
                                "actor": "perp_momentum",
                                "signals": ["funding"],
                                "trigger_conditions": ["price acceptance"],
                            }
                        ],
                        "scenario_triggers": [
                            {
                                "label": "Trigger A",
                                "description": "Watch funding breakout.",
                                "watch_variable": "funding",
                                "threshold": "> 40bps",
                            }
                        ],
                        "scenario_missing_observables": ["open interest split"],
                        "created_artifacts": [{"relative_path": "chart.md", "artifact_kind": "markdown", "description": "chart"}],
                        "cited_sources": [{"source_type": "packet", "label": "packet", "claim": "claim", "url": None}],
                    },
                )
                storage.record_role_execution(
                    run_id="run-1",
                    role_name="analysis_worker",
                    metadata=_metadata(
                        stem="analysis__req-a",
                        prompt_sha="prompt-a",
                        output_sha="output-a",
                        prompt_path=root / "analysis_a_prompt.txt",
                        output_path=output_a,
                        trace_id="trace-a",
                    ),
                )

                output_b = root / "analysis_b.json"
                _write_json(
                    output_b,
                    {
                        "role": "analysis_worker",
                        "request_key": "req-b",
                        "request_title": "Scenario B",
                        "hypothesis_key": "hypo-1",
                        "request_kind": "scenario_lab",
                        "status": "insufficient",
                        "summary": "Data was too thin.",
                        "methodology": ["scenario world review"],
                        "key_findings": [],
                        "follow_up_questions": ["need more data"],
                        "scenario_path_tree": [],
                        "scenario_triggers": [],
                        "scenario_missing_observables": ["cash session flow"],
                        "created_artifacts": [],
                        "cited_sources": [],
                    },
                )
                storage.record_role_execution(
                    run_id="run-2",
                    role_name="analysis_worker",
                    metadata=_metadata(
                        stem="analysis__req-b",
                        prompt_sha="prompt-a",
                        output_sha="output-b",
                        prompt_path=root / "analysis_b_prompt.txt",
                        output_path=output_b,
                        trace_id="trace-b",
                    ),
                )

                scorecard = build_role_program_scorecard(
                    storage,
                    role_name="analysis_worker",
                    request_kind="scenario_lab",
                )
                self.assertEqual(scorecard["execution_count"], 2)
                self.assertEqual(scorecard["prompt_count"], 1)
                prompt_row = scorecard["by_prompt"][0]
                self.assertEqual(prompt_row["prompt_sha256"], "prompt-a")
                self.assertEqual(prompt_row["executions"], 2)
                self.assertAlmostEqual(prompt_row["avg_completed_count"], 0.5)
                self.assertAlmostEqual(prompt_row["avg_path_count"], 0.5)
                self.assertAlmostEqual(prompt_row["avg_trigger_count"], 0.5)
                self.assertEqual(len(scorecard_rows(scorecard, view="executions")), 2)
            finally:
                storage.close()

    def test_memory_curator_scorecard_tracks_structured_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            try:
                output_path = root / "memory_curator.json"
                _write_json(
                    output_path,
                    {
                        "role": "memory_curator",
                        "summary": "Captured one durable pattern and one process lesson.",
                        "hypothesis_actions": [{"hypothesis_key": "hypo-1", "status": "watch", "reason": "keep alive", "next_review_at_utc": None}],
                        "memory_notes": [],
                        "docket_updates": [],
                        "pattern_memories": [{"title": "Pattern", "body_markdown": "Body", "scope_kind": "case", "scope_key": "case-1", "case_key": "case-1", "hypothesis_key": "hypo-1", "importance": 0.7}],
                        "failure_mode_memories": [],
                        "source_reliability_notes": [],
                        "process_lessons": [{"title": "Lesson", "body_markdown": "Body", "scope_kind": "case", "scope_key": "case-1", "case_key": "case-1", "hypothesis_key": "hypo-1", "importance": 0.6, "recommended_action": "wait", "evidence": ["e1"]}],
                        "analog_links": [{"source_scope_kind": "case", "source_scope_key": "case-1", "target_scope_kind": "hypothesis", "target_scope_key": "hypo-1", "reason": "Similar shape", "weight": 0.8}],
                    },
                )
                storage.record_role_execution(
                    run_id="run-memory",
                    role_name="memory_curator",
                    metadata=_metadata(
                        stem="desk__memory_curator",
                        prompt_sha="prompt-m",
                        output_sha="output-m",
                        prompt_path=root / "memory_prompt.txt",
                        output_path=output_path,
                        trace_id="trace-memory",
                    ),
                )
                scorecard = build_role_program_scorecard(storage, role_name="memory_curator")
                self.assertEqual(scorecard["execution_count"], 1)
                prompt_row = scorecard["by_prompt"][0]
                self.assertEqual(prompt_row["prompt_sha256"], "prompt-m")
                self.assertAlmostEqual(prompt_row["avg_structured_memory_count"], 2.0)
                self.assertAlmostEqual(prompt_row["avg_analog_count"], 1.0)
                self.assertAlmostEqual(prompt_row["avg_hypothesis_action_count"], 1.0)
            finally:
                storage.close()


if __name__ == "__main__":
    unittest.main()
