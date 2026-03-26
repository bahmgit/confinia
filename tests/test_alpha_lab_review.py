from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from confinia.alpha_lab_state import load_current_alpha_lab_review_rows, resolve_current_alpha_lab_sleeve
from confinia.cli import main
from confinia.storage import Storage


def _seed_alpha_lab_runtime(root: Path) -> None:
    published = root / "published"
    state_dir = root / "state"
    published.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "alpha_lab.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            create table candidates (
                run_key text not null,
                candidate_id text not null,
                family_id text not null,
                generator text not null,
                mechanism text not null,
                promotion_state text,
                summary_json text not null,
                primary key (run_key, candidate_id)
            );
            create table sleeves (
                run_key text not null,
                sleeve_id text not null,
                candidate_id text not null,
                promotion_state text not null,
                summary_json text not null,
                updated_at_utc text not null,
                primary key (run_key, sleeve_id)
            );
            create index sleeves_candidate_idx on sleeves(candidate_id, updated_at_utc desc);
            create table current_sleeve_states (
                candidate_id text primary key,
                promotion_state text not null,
                updated_at_utc text not null
            );
            """
        )
        rows = [
            {
                "run_key": "run-1",
                "sleeve_id": "sleeve-a",
                "candidate_id": "cand-a",
                "promotion_state": "promoted",
                "updated_at_utc": "2026-03-26T09:00:00Z",
                "summary_json": json.dumps(
                    {
                        "sleeve_id": "sleeve-a",
                        "candidate_id": "cand-a",
                        "promotion_state": "promoted",
                        "active_expression": {
                            "indicator_type": "window_a_event_zone",
                            "timeframe": "window_a",
                            "approach_side": "from_above",
                            "predicate_summary": "macro_regime_bucket in [26.15, 26.95]",
                            "holding_hours": 24,
                            "stop_distance_pct": 3.0,
                        },
                        "monitoring_contract": {
                            "event_count": 180,
                            "expectancy_bps": 150.5,
                            "recent_expectancy_bps": 200.2,
                            "significance_score": 1.22,
                            "win_rate": 0.59,
                            "edge_lift_bps": 42.0,
                            "controller_score": 0.91,
                        },
                        "risk_envelope": {"tail_10_bps": 55.2, "support_ratio": 0.64},
                    },
                    sort_keys=True,
                ),
                "candidate_summary_json": json.dumps(
                    {
                        "candidate_id": "cand-a",
                        "event_count": 180,
                        "expectancy_bps": 150.5,
                        "recent_expectancy_bps": 200.2,
                        "significance_score": 1.22,
                        "tail_10_bps": 55.2,
                        "win_rate": 0.59,
                        "edge_lift_bps": 42.0,
                        "controller_score": 0.91,
                        "support_ratio": 0.64,
                    },
                    sort_keys=True,
                ),
            },
            {
                "run_key": "run-1",
                "sleeve_id": "sleeve-b",
                "candidate_id": "cand-b",
                "promotion_state": "challenger",
                "updated_at_utc": "2026-03-26T09:01:00Z",
                "summary_json": json.dumps(
                    {
                        "sleeve_id": "sleeve-b",
                        "candidate_id": "cand-b",
                        "promotion_state": "challenger",
                        "active_expression": {
                            "indicator_type": "window_a_event_zone",
                            "timeframe": "window_a",
                            "approach_side": "from_above",
                            "predicate_summary": "meta_bucket_count in [1, 10.5]",
                            "holding_hours": 12,
                            "stop_distance_pct": 2.0,
                        },
                        "monitoring_contract": {
                            "event_count": 160,
                            "expectancy_bps": 120.0,
                            "recent_expectancy_bps": 180.0,
                            "significance_score": 1.05,
                            "win_rate": 0.57,
                            "edge_lift_bps": 22.0,
                            "controller_score": 0.66,
                        },
                        "risk_envelope": {"tail_10_bps": 18.0, "support_ratio": 0.58},
                    },
                    sort_keys=True,
                ),
                "candidate_summary_json": json.dumps(
                    {
                        "candidate_id": "cand-b",
                        "event_count": 160,
                        "expectancy_bps": 120.0,
                        "recent_expectancy_bps": 180.0,
                        "significance_score": 1.05,
                        "tail_10_bps": 18.0,
                        "win_rate": 0.57,
                        "edge_lift_bps": 22.0,
                        "controller_score": 0.66,
                        "support_ratio": 0.58,
                    },
                    sort_keys=True,
                ),
            },
            {
                "run_key": "run-1",
                "sleeve_id": "sleeve-c",
                "candidate_id": "cand-c",
                "promotion_state": "shadow",
                "updated_at_utc": "2026-03-26T09:02:00Z",
                "summary_json": json.dumps(
                    {
                        "sleeve_id": "sleeve-c",
                        "candidate_id": "cand-c",
                        "promotion_state": "shadow",
                        "active_expression": {
                            "indicator_type": "window_b_event",
                            "timeframe": "window_b",
                            "approach_side": "from_below",
                            "predicate_summary": "unconditional",
                            "holding_hours": 6,
                            "stop_distance_pct": 3.0,
                        },
                        "monitoring_contract": {"event_count": 110, "expectancy_bps": 88.0},
                        "risk_envelope": {"tail_10_bps": -8.0},
                    },
                    sort_keys=True,
                ),
                "candidate_summary_json": json.dumps(
                    {
                        "candidate_id": "cand-c",
                        "event_count": 110,
                        "expectancy_bps": 88.0,
                        "tail_10_bps": -8.0,
                    },
                    sort_keys=True,
                ),
            },
            {
                "run_key": "run-1",
                "sleeve_id": "sleeve-d",
                "candidate_id": "cand-d",
                "promotion_state": "research",
                "updated_at_utc": "2026-03-26T09:03:00Z",
                "summary_json": json.dumps(
                    {
                        "sleeve_id": "sleeve-d",
                        "candidate_id": "cand-d",
                        "promotion_state": "research",
                        "active_expression": {
                            "indicator_type": "window_c_event",
                            "timeframe": "window_c",
                            "approach_side": "from_above",
                            "predicate_summary": "funding_regime low",
                            "holding_hours": 24,
                            "stop_distance_pct": 2.0,
                        },
                        "monitoring_contract": {"event_count": 90, "expectancy_bps": 70.0},
                        "risk_envelope": {"tail_10_bps": 5.0},
                    },
                    sort_keys=True,
                ),
                "candidate_summary_json": json.dumps(
                    {
                        "candidate_id": "cand-d",
                        "event_count": 90,
                        "expectancy_bps": 70.0,
                        "tail_10_bps": 5.0,
                    },
                    sort_keys=True,
                ),
            },
        ]
        for row in rows:
            conn.execute(
                """
                insert into candidates(run_key, candidate_id, family_id, generator, mechanism, promotion_state, summary_json)
                values (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["run_key"],
                    row["candidate_id"],
                    f"family-{row['candidate_id']}",
                    "test",
                    "event_conditioned_policy",
                    row["promotion_state"],
                    row["candidate_summary_json"],
                ),
            )
            conn.execute(
                """
                insert into sleeves(run_key, sleeve_id, candidate_id, promotion_state, summary_json, updated_at_utc)
                values (?, ?, ?, ?, ?, ?)
                """,
                (
                    row["run_key"],
                    row["sleeve_id"],
                    row["candidate_id"],
                    row["promotion_state"],
                    row["summary_json"],
                    row["updated_at_utc"],
                ),
            )
            conn.execute(
                """
                insert into current_sleeve_states(candidate_id, promotion_state, updated_at_utc)
                values (?, ?, ?)
                """,
                (row["candidate_id"], row["promotion_state"], row["updated_at_utc"]),
            )
        conn.commit()
    finally:
        conn.close()
    (published / "latest_research.json").write_text(
        json.dumps(
            {
                "promotions": [
                    {"candidate_key": "cand-a"},
                ]
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


class _ProgramStub:
    def __init__(self, alpha_lab_root: Path) -> None:
        self.research_jobs = {"alpha_lab_runtime_root": str(alpha_lab_root)}


class AlphaLabStateTests(unittest.TestCase):
    def test_load_current_alpha_lab_review_rows_reports_full_counts_and_latest_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "alpha-lab"
            _seed_alpha_lab_runtime(runtime_root)
            program = _ProgramStub(runtime_root)
            payload = load_current_alpha_lab_review_rows(program, limit=0)
            summary = dict(payload["summary"])
            self.assertEqual(summary["current_counts"]["total"], 4)
            self.assertEqual(summary["current_counts"]["promoted"], 1)
            self.assertEqual(summary["current_counts"]["challenger"], 1)
            self.assertEqual(summary["current_counts"]["shadow"], 1)
            self.assertEqual(summary["current_counts"]["research"], 1)
            self.assertEqual(summary["filtered_counts"]["total"], 2)
            self.assertEqual(summary["latest_batch_promotions"], 1)
            self.assertEqual(summary["rows_available"], 2)
            self.assertEqual([row["candidate_id"] for row in payload["rows"]], ["cand-a", "cand-b"])
            latest_only = load_current_alpha_lab_review_rows(program, latest_batch_only=True, limit=0)
            self.assertEqual([row["candidate_id"] for row in latest_only["rows"]], ["cand-a"])

    def test_resolve_current_alpha_lab_sleeve_looks_up_candidate_across_current_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "alpha-lab"
            _seed_alpha_lab_runtime(runtime_root)
            program = _ProgramStub(runtime_root)
            row = resolve_current_alpha_lab_sleeve(program, candidate_id="cand-c")
            self.assertIsNotNone(row)
            self.assertEqual(row["sleeve_id"], "sleeve-c")
            self.assertEqual(row["promotion_state"], "shadow")


class AlphaLabReviewCliTests(unittest.TestCase):
    def test_review_act_can_approve_alpha_lab_candidate_from_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime_root = root / "alpha-lab"
            _seed_alpha_lab_runtime(runtime_root)
            program = _ProgramStub(runtime_root)
            program_path = root / "program.toml"
            program_path.write_text("", encoding="utf-8")
            state_db = root / "state.sqlite"
            storage = Storage(state_db)
            try:
                storage.record_operator_review_required(
                    run_id="run-1",
                    title="Alpha Lab Promotions Need Review",
                    body_markdown="Review current promoted sleeves.",
                    review_kind="alpha_lab_promotion_review",
                    payload={
                        "research_key": "research-1",
                        "promotion_count": 2,
                        "candidate_ids": ["cand-a", "cand-b"],
                    },
                )
                queue_key = str(storage.load_operator_review_queue(limit=1)[0]["queue_key"])
            finally:
                storage.close()

            buf = io.StringIO()
            argv = [
                "confinia",
                "review",
                "act",
                "--program",
                str(program_path),
                "--queue-key",
                queue_key,
                "--candidate-id",
                "cand-a",
                "--status",
                "approved",
                "--approved-by",
                "maintainer",
            ]
            with patch("confinia.cli.load_program", return_value=program), \
                patch("confinia.cli._maybe_bootstrap_runtime_env", return_value=None), \
                patch("confinia.cli.state_db_path", return_value=state_db), \
                patch.object(sys, "argv", argv), \
                redirect_stdout(buf):
                main()

            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["result"]["action"], "approved")
            self.assertIn("Approved candidate cand-a into deployment sleeve sleeve-a.", payload["result"]["message"])
            self.assertEqual(payload["result"]["approved_count"], 1)
            self.assertEqual(payload["result"]["total_count"], 2)
            self.assertEqual(payload["result"]["remaining_count"], 1)
            self.assertEqual(payload["result"]["next_candidate_id"], "cand-b")
            self.assertFalse(payload["result"]["fully_approved"])
            self.assertEqual(payload["approval_progress"]["approved_candidate_ids"], ["cand-a"])
            self.assertEqual(payload["approval_progress"]["pending_candidate_ids"], ["cand-b"])
            self.assertEqual(payload["deployment_sleeve"]["candidate_id"], "cand-a")
            self.assertEqual(payload["deployment_sleeve"]["status"], "approved")
            storage = Storage(state_db)
            try:
                book_row = storage.load_deployment_sleeve("sleeve-a")
                self.assertIsNotNone(book_row)
                self.assertEqual(book_row["candidate_id"], "cand-a")
                self.assertEqual(book_row["status"], "approved")
            finally:
                storage.close()

            show_buf = io.StringIO()
            show_argv = [
                "confinia",
                "review",
                "show",
                "--program",
                str(program_path),
                "--queue-key",
                queue_key,
                "--format",
                "json",
            ]
            with patch("confinia.cli.load_program", return_value=program), \
                patch("confinia.cli._maybe_bootstrap_runtime_env", return_value=None), \
                patch("confinia.cli.state_db_path", return_value=state_db), \
                patch.object(sys, "argv", show_argv), \
                redirect_stdout(show_buf):
                main()

            show_payload = json.loads(show_buf.getvalue())
            self.assertEqual(show_payload["approval_progress"]["approved_count"], 1)
            self.assertEqual(show_payload["approval_progress"]["remaining_count"], 1)
            self.assertEqual(show_payload["approval_progress"]["next_candidate_id"], "cand-b")
            self.assertIn(
                f"confinia review act --queue-key {queue_key} --candidate-id cand-b --status approved --approved-by <name>",
                show_payload["recommended_commands"],
            )
