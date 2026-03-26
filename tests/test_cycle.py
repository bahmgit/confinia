import json
import tempfile
import time as std_time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Optional
from unittest.mock import Mock, patch

from confinia.cycle import (
    _failure_backoff_seconds,
    _prompt_limits,
    _role_packet_view,
    _role_reasoning_effort,
    _role_timeout_sec,
    _run_analysis_lane,
    _state_issue_text,
    _validate_source_state,
    _write_failure_report,
    load_operator_directive,
)
from confinia.desk import _build_desk_process_report, daemon
from confinia.storage import Storage


class _ProgramStub:
    def __init__(self, supervisor):
        self.supervisor = supervisor
        self.runtime = {}

    def resolve_path(self, raw: str) -> Path:
        return Path(raw)


class _MandateProgramStub:
    def __init__(self, *, disable_prompt_limits: bool = False, disable_timeouts: bool = False) -> None:
        self._disable_prompt_limits = disable_prompt_limits
        self._disable_timeouts = disable_timeouts

    def execution_bool(self, key: str, default: bool = False) -> bool:
        if key == "disable_prompt_limits":
            return self._disable_prompt_limits
        if key == "disable_timeouts":
            return self._disable_timeouts
        return default


class _DaemonProgramStub:
    def __init__(self, root: Path, supervisor: Optional[Dict[str, object]] = None) -> None:
        self.root = root
        self.supervisor = supervisor or {
            "failure_backoff_sec": 1,
            "failure_backoff_multiplier": 2,
            "failure_backoff_max_sec": 5,
        }
        self.runtime = {
            "health_path": str(root / "health.json"),
            "health_heartbeat_sec": 30,
        }

    def resolve_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self.root / path


class _AnalysisProgramStub:
    def __init__(self) -> None:
        self.analysis = {
            "enabled": True,
            "auto_run": True,
            "max_requests_per_cycle": 1,
            "max_parallel_requests": 1,
            "workspace_subdir": "analysis",
        }
        self.runtime = {}
        self.prompting = {
            "system_prompt_path": "ops/system.md",
            "constitution_path": "ops/research.md",
        }

    def resolve_path(self, raw: str) -> Path:
        return Path(raw)

    def role_program_map(self) -> dict[str, tuple[Path, ...]]:
        return {}


class _DirectiveProgramStub:
    def __init__(self, root: Path, directive_path: Optional[str]) -> None:
        self.root = root
        self.operator = {"directive_path": directive_path} if directive_path is not None else {}

    def resolve_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self.root / path


class RolePacketViewTests(unittest.TestCase):
    def test_state_issue_text_normalizes_issue_lists(self) -> None:
        self.assertIsNone(_state_issue_text({}))
        self.assertEqual(_state_issue_text({"issues": [" issue_a ", "", "issue_b"]}), "issue_a; issue_b")

    def test_load_operator_directive_allows_missing_default_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            program = _DirectiveProgramStub(Path(tmp), "missing.md")
            path, text = load_operator_directive(program, None)
            self.assertEqual(path, Path(tmp) / "missing.md")
            self.assertEqual(text, "")

    def test_load_operator_directive_keeps_override_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            program = _DirectiveProgramStub(Path(tmp), "missing.md")
            with self.assertRaises(FileNotFoundError):
                load_operator_directive(program, str(Path(tmp) / "override.md"))

    def test_validate_source_state_respects_required_flag(self) -> None:
        issue_text = _validate_source_state("macro", {"issues": ["fred_502"]}, required=False)
        self.assertEqual(issue_text, "fred_502")
        with self.assertRaisesRegex(RuntimeError, "required macro source unhealthy: fred_502"):
            _validate_source_state("macro", {"issues": ["fred_502"]}, required=True)

    def test_role_reasoning_override(self) -> None:
        policy = {"default_reasoning_effort": "xhigh", "role_overrides": {"regime_scout": {"reasoning_effort": "high"}}}
        self.assertEqual(_role_reasoning_effort(policy, "regime_scout"), "high")
        self.assertEqual(_role_reasoning_effort(policy, "chief_strategist"), "xhigh")

    def test_regime_view_is_broader_and_role_aware(self) -> None:
        packet = {
            "generated_at_utc": "2026-03-10T00:00:00Z",
            "symbol": "PRIMARY-USD",
            "venue_scope": ["primary_perp", "primary_options"],
            "freshness_and_lineage": {
                "packet_timestamp_ms": 1,
                "research_packet_hash": "hash",
                "prompt_bundle_hash": "bundle",
                "policy_hash": "policy",
                "program_hash": "program",
                "data_sources_hash": "data",
            },
            "market_regime_pack": {
                "latest_trade": {"price": 70000.0},
                "trade_windows": [{"label": "1h"}],
                "trade_bars": [{"bucket_ms": i, "close": i} for i in range(20)],
            },
            "flow_microstructure_pack": {
                "latest_orderbook": {"spread_bps": 1},
                "microstructure_windows": [{"label": "5m"}],
                "spread_bars": [{"bucket_ms": i} for i in range(20)],
            },
            "indicator_pack": {
                "levels": [{"level_id": f"lvl-{i}", "indicator_type": "x", "timeframe": "1d", "price": 70000 + i, "status": "live", "naked": True, "touched_at_ms": None} for i in range(30)],
                "state": [{"component": "indicator_engine"}],
            },
            "options_surface_pack": {"issues": [], "underlying_price": 70000, "expiries": [{"expiry": f"e{i}"} for i in range(5)]},
            "macro_pack": {"macro_db": {"insights": [{"group_name": f"g{i}", "status": "neutral", "score": i, "metadata": {"component_ids": [1,2,3], "probabilities": {}, "status_candidates": {}}} for i in range(12)]}, "macro_overlay": {"ok": True}},
            "alpha_lab_pack": {
                "status": "ok",
                "issues": [],
                "as_of_utc": "2026-03-10T00:00:00Z",
                "lab_run_key": "lab-1",
                "evidence_mode": "empirical_policy",
                "actionability": "event_driven_monitoring",
                "validation_state": "calibrating",
                "engine": {"kind": "event_conditioned_policy_engine"},
                "evaluation_contract": {"mechanism": "event_conditioned_policy"},
                "manifest": {"manifest_id": "manifest-1"},
                "summary": {"family_count": 1},
                "current_price": 70000.0,
                "current_context": {"flow_context_score": 0.5},
                "focus": [{"attention_key": "focus-1", "candidate_id": "cand-1", "level_id": "lvl-1", "indicator_type": "moving_anchor", "timeframe": "1h", "trigger_state": "setup", "significance_band": "high", "promotion_state": "challenger", "proximity_bps": 15.0, "rationale": ["test"]}],
                "attention": [{"attention_key": "focus-1", "candidate_id": "cand-1", "trigger_state": "setup", "significance_band": "high"}],
                "sleeves": [{"sleeve_id": "sleeve-1", "candidate_id": "cand-1", "promotion_state": "challenger", "active_expression": {"indicator_type": "moving_anchor", "timeframe": "1h", "approach_side": "from_above"}, "risk_envelope": {"stop_distance_pct": 1.0, "holding_hours": 6, "tail_10_bps": -20.0}}],
                "data_quality_snapshot": {"data_confidence_score": 0.9},
            },
            "deployment_preview_pack": {"deployment_mode": "monitor", "inventory_targets": {"fresh_add_allowed": False}},
            "position_awareness_pack": {"aggregate": {"ready": True}, "position_backend": {"available": True, "enabled": True, "summary": {"net_delta": -1}, "position": {"size": -1}, "orders": {"count": 0}, "health": {"ok": True, "halted": False, "degraded": {"active": False}, "readiness": {"ready": True}}, "state_hash": "abc"}},
            "research_memory_pack": {"recent_forum_posts": [1,2,3]},
        }

        view = _role_packet_view(packet, "regime_scout")

        self.assertIn("cross_context_signal_pack", view)
        self.assertNotIn("flow_microstructure_pack", view)
        self.assertNotIn("research_memory_pack", view)
        self.assertEqual(len(view["market_regime_pack"]["trade_bars"]), 10)
        self.assertLessEqual(len(view["indicator_pack"]["nearby_levels"]), 8)
        self.assertEqual(view["position_awareness_pack"]["aggregate"], {"ready": True})
        self.assertEqual(view["alpha_lab_pack"]["status"], "ok")
        self.assertEqual(view["alpha_lab_pack"]["lab_run_key"], "lab-1")
        self.assertNotIn("candidates", view["alpha_lab_pack"])
        self.assertNotIn("deployment_preview_pack", view["alpha_lab_pack"])
        self.assertEqual(view["alpha_lab_pack"]["sleeves"][0]["active_expression"]["indicator_type"], "moving_anchor")
        self.assertEqual(view["role_focus"]["role"], "regime_scout")

    def test_prompt_limit_role_override(self) -> None:
        policy = {
            "prompt_max_research_packet_chars": 32000,
            "prompt_max_case_chief_briefing_chars": 22000,
            "prompt_max_desk_chief_briefing_chars": 26000,
            "prompt_max_case_dossier_chars": 12000,
            "prompt_max_research_job_summary_chars": 6000,
            "role_overrides": {
                "chief_strategist": {
                    "prompt_max_case_chief_briefing_chars": 18000,
                    "prompt_max_desk_chief_briefing_chars": 21000,
                    "prompt_max_research_packet_chars": 24000,
                    "prompt_max_case_dossier_chars": 9000,
                    "prompt_max_research_job_summary_chars": 3000,
                    "prompt_max_chief_input_chars": 10000,
                }
            },
        }
        limits = _prompt_limits(policy, 6000, "chief_strategist")
        self.assertEqual(limits["RESEARCH PACKET JSON"], 24000)
        self.assertEqual(limits["CASE CHIEF BRIEFING JSON"], 18000)
        self.assertEqual(limits["DESK CHIEF BRIEFING JSON"], 21000)
        self.assertEqual(limits["CASE DOSSIER JSON"], 9000)
        self.assertEqual(limits["RESEARCH JOB SUMMARY JSON"], 3000)
        self.assertEqual(limits["CHIEF INPUT JSON"], 10000)
        self.assertEqual(limits["OPERATOR DIRECTIVE"], 6000)

    def test_prompt_limits_can_be_disabled_by_mandate_program(self) -> None:
        policy = {
            "prompt_max_research_packet_chars": 32000,
            "prompt_max_case_dossier_chars": 12000,
            "role_overrides": {
                "chief_strategist": {
                    "prompt_max_research_packet_chars": 24000,
                    "prompt_max_case_dossier_chars": 9000,
                }
            },
        }
        mandate_program = _MandateProgramStub(disable_prompt_limits=True)
        limits = _prompt_limits(policy, 6000, "chief_strategist", mandate_program)
        self.assertTrue(limits)
        self.assertTrue(all(value == 0 for value in limits.values()))

    def test_role_timeout_can_be_disabled_by_mandate_program(self) -> None:
        policy = {
            "role_timeout_sec": 900,
            "role_overrides": {"chief_strategist": {"timeout_sec": 1800}},
        }
        mandate_program = _MandateProgramStub(disable_timeouts=True)
        self.assertEqual(_role_timeout_sec(policy, "chief_strategist", mandate_program), 0)

    def test_review_only_trigger_classification(self) -> None:
        from confinia.packet import evaluate_triggers

        decision = evaluate_triggers(
            journal_events=[
                {
                    "event_type": "hypothesis_review_due",
                    "materiality": "review",
                    "title": "2 hypotheses due for review",
                    "payload": {"due_hypotheses": 2},
                }
            ],
            active_hypotheses=3,
            supervisor_cfg={"active_sleep_sec": 1800, "review_sleep_sec": 900},
        )
        self.assertTrue(decision.run_full_cycle)
        self.assertEqual(decision.classification, "review")
        self.assertFalse(decision.material_wake)
        self.assertEqual(decision.review_event_types, ["hypothesis_review_due"])

    def test_failure_backoff_respects_caps(self) -> None:
        program = _ProgramStub({"failure_backoff_sec": 60, "failure_backoff_multiplier": 2, "failure_backoff_max_sec": 300})
        self.assertEqual(_failure_backoff_seconds(program, 1), 60)
        self.assertEqual(_failure_backoff_seconds(program, 2), 120)
        self.assertEqual(_failure_backoff_seconds(program, 4), 300)

    def test_write_failure_report_records_role_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / 'state.sqlite')
            run_dir = root / 'run_fail'
            run_dir.mkdir()
            storage.record_run_bootstrap('run_fail', run_dir)
            for name in [
                'round1__regime_scout_prompt.txt',
                'round1__regime_scout.jsonl',
                'round1__regime_scout.stderr.txt',
                'round1__regime_scout.trace_events.json',
                'round1__regime_scout.json',
            ]:
                (run_dir / name).write_text('x', encoding='utf-8')
            _write_failure_report(
                storage=storage,
                run_id='run_fail',
                run_dir=run_dir,
                stage='scout_round1',
                error=RuntimeError('provider timeout'),
            )
            rows = storage._execute('select artifact_type from artifacts where run_id = ? order by artifact_type', ('run_fail',)).fetchall()
            artifact_types = [row['artifact_type'] for row in rows]
            self.assertIn('error_report', artifact_types)
            self.assertIn('failed_role_prompt_txt', artifact_types)
            self.assertIn('failed_role_trace_jsonl', artifact_types)
            self.assertIn('failed_role_stderr_txt', artifact_types)
            self.assertIn('failed_role_trace_events_json', artifact_types)
            self.assertIn('failed_role_output_json', artifact_types)
            storage.close()

    def test_build_desk_process_report_normalizes_chief_process_finding_source_role(self) -> None:
        report = _build_desk_process_report(
            run_id='run-123',
            final_chief_output={
                'cycle_decision': 'sleep',
                'executive_summary': 'No action.',
                'process_findings': [
                    {
                        'title': 'Desk finding',
                        'finding': 'Keep it scarce.',
                        'evidence': ['desk context'],
                        'recommended_action': 'keep',
                        'publication_candidate': False,
                    }
                ],
                'adjudications': [],
                'forecast_contracts': [],
                'role_assessments': [],
            },
            final_chief_meta={},
            memory_meta={},
            case_manifests=[],
            all_analysis_reports=[],
            engineering_manifest=None,
            indicator_request_keys=[],
            cycle_duration_sec=1.0,
        )
        self.assertEqual(report['process_findings'][0]['source_role'], 'chief_strategist')

    def test_build_desk_process_report_includes_chief_ensemble_metrics(self) -> None:
        report = _build_desk_process_report(
            run_id='run-123',
            final_chief_output={
                'cycle_decision': 'monitor',
                'executive_summary': 'Base case intact.',
                'process_findings': [],
                'adjudications': [],
                'forecast_contracts': [],
                'role_assessments': [],
                'ranked_proposals': [],
            },
            final_chief_meta={
                'duration_sec': 10.0,
                'prompt_chars': 12000,
                'ensemble_candidate_count': 3,
                'ensemble_candidate_total_duration_sec': 25.5,
                'ensemble_candidate_total_prompt_chars': 54000,
            },
            memory_meta={},
            case_manifests=[],
            all_analysis_reports=[],
            engineering_manifest=None,
            indicator_request_keys=[],
            cycle_duration_sec=1.0,
        )
        self.assertEqual(report['metrics']['desk_chief_ensemble_candidate_count'], 3)
        self.assertEqual(report['metrics']['role_duration_sec']['desk_chief_candidates_total'], 25.5)
        self.assertEqual(report['metrics']['role_prompt_chars']['desk_chief_candidates_total'], 54000)

    def test_analysis_lane_uses_run_id_and_stays_on_owner_thread_for_storage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            run_dir = root / "run-123"
            run_dir.mkdir()
            program = _AnalysisProgramStub()
            data_sources = SimpleNamespace(
                market_core={"dsn_env": "MARKET_DSN", "mode": "read_only", "symbol": "PRIMARY-USD"},
                market_indicator={"dsn_env": "INDICATOR_DSN", "mode": "read_only", "symbol": "PRIMARY-USD"},
                macro={"dsn_env": "MACRO_DSN", "mode": "read_only", "repo_root": "/tmp", "overlay_json_path": ""},
                options={"dsn_env": "OPTIONS_DSN", "mode": "read_only", "repo_root": "/tmp", "health_json_path": "", "max_snapshot_age_ms": 300000, "max_expiries": 5},
                position_backend={"enabled": False, "base_url": "http://127.0.0.1:8080"},
            )
            policy = {
                "default_model": "gpt-5",
                "default_reasoning_effort": "high",
                "approval_policy": "never",
                "sandbox_mode": "workspace-write",
            }
            request = {
                "request_key": "analysis-123",
                "title": "Read-only market check",
                "request_title": "Read-only market check",
                "objective": "Summarize the packet.",
                "scope_markdown": "Use only the provided packet.",
                "hypothesis_key": "hypo-1",
                "priority": 2,
                "requested_by_roles": ["portfolio_scout"],
                "preferred_methods": [],
                "preferred_deliverables": [],
                "data_sources": ["market_core"],
                "cited_sources": [],
            }
            packet = {
                "generated_at_utc": "2026-03-11T00:00:00Z",
                "symbol": "PRIMARY",
                "venue_scope": ["primary_perp"],
                "freshness_and_lineage": {
                    "packet_timestamp_ms": 1,
                    "research_packet_hash": "packet-hash",
                    "prompt_bundle_hash": "bundle-hash",
                    "policy_hash": "policy-hash",
                    "program_hash": "program-hash",
                    "data_sources_hash": "data-hash",
                },
                "market_regime_pack": {},
                "flow_microstructure_pack": {},
                "indicator_pack": {"levels": [], "state": []},
                "options_surface_pack": {"issues": [], "expiries": []},
                "macro_pack": {"macro_db": {"insights": []}, "macro_overlay": None},
                "position_awareness_pack": {"aggregate": {}, "position_backend": {}},
                "event_context_pack": {"recent_events": []},
                "indicator_request_pack": {"open_requests": []},
            }

            def fake_prepare_analysis_workspace(**kwargs):
                workspace_dir = kwargs["analysis_root"] / kwargs["request"]["request_key"]
                workspace_dir.mkdir(parents=True, exist_ok=True)
                return workspace_dir

            def fake_run_codex_role(**kwargs):
                artifact_stem = kwargs["artifact_stem"]
                prompt_path = kwargs["run_dir"] / f"{artifact_stem}_prompt.txt"
                output_path = kwargs["run_dir"] / f"{artifact_stem}.json"
                jsonl_path = kwargs["run_dir"] / f"{artifact_stem}.jsonl"
                stderr_path = kwargs["run_dir"] / f"{artifact_stem}.stderr.txt"
                trace_events_path = kwargs["run_dir"] / f"{artifact_stem}.trace_events.json"
                prompt_path.write_text("prompt", encoding="utf-8")
                output_payload = {
                    "request_key": request["request_key"],
                    "request_title": request["title"],
                    "hypothesis_key": request["hypothesis_key"],
                    "status": "completed",
                    "summary": "Analysis completed cleanly.",
                    "methodology": ["read packet"],
                    "key_findings": ["No mutation occurred."],
                    "follow_up_questions": [],
                    "cited_sources": [],
                    "created_artifacts": [],
                }
                output_path.write_text("{}", encoding="utf-8")
                jsonl_path.write_text("", encoding="utf-8")
                stderr_path.write_text("", encoding="utf-8")
                trace_events_path.write_text("[]", encoding="utf-8")
                return output_payload, {
                    "artifact_stem": artifact_stem,
                    "model": "gpt-5",
                    "reasoning_effort": "high",
                    "approval_policy": "never",
                    "sandbox_mode": "workspace-write",
                    "web_search_enabled": False,
                    "duration_sec": 0.1,
                    "prompt_chars": 10,
                    "jsonl_chars": 0,
                    "stderr_chars": 0,
                    "trace_event_count": 0,
                    "command_count": 0,
                    "web_search_count": 0,
                    "agent_message_count": 1,
                    "thread_id": "thread-1",
                    "trace_sha256": "trace-sha",
                    "prompt_sha256": "prompt-sha",
                    "output_sha256": "output-sha",
                    "schema_path": str(kwargs["schema_path"]),
                    "artifacts": {
                        "prompt_path": str(prompt_path),
                        "output_path": str(output_path),
                        "jsonl_path": str(jsonl_path),
                        "stderr_path": str(stderr_path),
                        "trace_events_path": str(trace_events_path),
                        "prompt_sha256": "prompt-artifact-sha",
                        "output_sha256": "output-artifact-sha",
                        "jsonl_sha256": "jsonl-artifact-sha",
                        "stderr_sha256": "stderr-artifact-sha",
                        "trace_events_sha256": "trace-events-artifact-sha",
                    },
                    "trace_events": [],
                }

            with patch("confinia.cycle.collect_analysis_requests", return_value=[request]), \
                 patch("confinia.cycle.prepare_analysis_workspace", side_effect=fake_prepare_analysis_workspace), \
                 patch("confinia.cycle.run_agent_role", side_effect=fake_run_codex_role), \
                 patch("confinia.cycle.verify_created_artifacts", return_value=[]):
                reports, manifest = _run_analysis_lane(
                    storage=storage,
                    repo=root,
                    program=program,
                    data_sources=data_sources,
                    policy=policy,
                    role_prompt_paths={"analysis_worker": root / "analysis_worker.md"},
                    schema_paths={"analysis": root / "analysis.schema.json"},
                    run_id="run-123",
                    run_dir=run_dir,
                    packet=packet,
                    directive_text="stay read-only",
                    forum_context="# Forum\n\nNo context.",
                    prompt_limits=_prompt_limits(policy, 6000, "analysis_worker"),
                    web_roles=set(),
                    scout_round1={"portfolio_scout": {"analysis_requests": [request]}},
                    case_key="case-123",
                    workspace_root=run_dir,
                )

            self.assertEqual(len(reports), 1)
            self.assertEqual(manifest["requests"][0]["report"]["request_key"], "analysis-123")
            analysis_row = storage._execute("select run_id, case_key from analysis_reports limit 1").fetchone()
            self.assertEqual(analysis_row["run_id"], "run-123")
            self.assertEqual(analysis_row["case_key"], "case-123")
            role_row = storage._execute("select run_id, case_key from role_executions where role_name = 'analysis_worker' limit 1").fetchone()
            self.assertEqual(role_row["run_id"], "run-123")
            self.assertEqual(role_row["case_key"], "case-123")
            event_count = storage._execute("select count(*) as n from event_log where event_type = 'analysis_failed'").fetchone()
            self.assertEqual(event_count["n"], 0)
            storage.close()

    def test_analysis_lane_uses_unique_artifact_stems_for_same_prefix_request_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            run_dir = root / "run-unique"
            run_dir.mkdir()
            program = _AnalysisProgramStub()
            program.analysis["max_parallel_requests"] = 2
            data_sources = SimpleNamespace(
                market_core={"dsn_env": "MARKET_DSN", "mode": "read_only", "symbol": "PRIMARY-USD"},
                market_indicator={"dsn_env": "INDICATOR_DSN", "mode": "read_only", "symbol": "PRIMARY-USD"},
                macro={"dsn_env": "MACRO_DSN", "mode": "read_only", "repo_root": "/tmp", "overlay_json_path": ""},
                options={"dsn_env": "OPTIONS_DSN", "mode": "read_only", "repo_root": "/tmp", "health_json_path": "", "max_snapshot_age_ms": 300000, "max_expiries": 5},
                position_backend={"enabled": False, "base_url": "http://127.0.0.1:8080"},
            )
            policy = {
                "default_model": "gpt-5",
                "default_reasoning_effort": "high",
                "approval_policy": "never",
                "sandbox_mode": "workspace-write",
            }
            requests = [
                {
                    "request_key": "same-prefix-request-alpha-1234567890",
                    "title": "Alpha request",
                    "request_title": "Alpha request",
                    "objective": "Summarize alpha.",
                    "scope_markdown": "alpha scope",
                    "hypothesis_key": "hypo-alpha",
                    "priority": 2,
                    "requested_by_roles": ["portfolio_scout"],
                    "preferred_methods": [],
                    "preferred_deliverables": [],
                    "data_sources": ["market_core"],
                    "cited_sources": [],
                },
                {
                    "request_key": "same-prefix-request-beta-1234567890",
                    "title": "Beta request",
                    "request_title": "Beta request",
                    "objective": "Summarize beta.",
                    "scope_markdown": "beta scope",
                    "hypothesis_key": "hypo-beta",
                    "priority": 2,
                    "requested_by_roles": ["regime_scout"],
                    "preferred_methods": [],
                    "preferred_deliverables": [],
                    "data_sources": ["market_core"],
                    "cited_sources": [],
                },
            ]
            packet = {
                "generated_at_utc": "2026-03-11T00:00:00Z",
                "symbol": "PRIMARY",
                "venue_scope": ["primary_perp"],
                "freshness_and_lineage": {
                    "packet_timestamp_ms": 1,
                    "research_packet_hash": "packet-hash",
                    "prompt_bundle_hash": "bundle-hash",
                    "policy_hash": "policy-hash",
                    "program_hash": "program-hash",
                    "data_sources_hash": "data-hash",
                },
                "market_regime_pack": {},
                "flow_microstructure_pack": {},
                "indicator_pack": {"levels": [], "state": []},
                "options_surface_pack": {"issues": [], "expiries": []},
                "macro_pack": {"macro_db": {"insights": []}, "macro_overlay": None},
                "position_awareness_pack": {"aggregate": {}, "position_backend": {}},
                "event_context_pack": {"recent_events": []},
                "indicator_request_pack": {"open_requests": []},
            }
            stems: list[str] = []

            def fake_prepare_analysis_workspace(**kwargs):
                workspace_dir = kwargs["analysis_root"] / kwargs["request"]["request_key"]
                workspace_dir.mkdir(parents=True, exist_ok=True)
                return workspace_dir

            def fake_run_codex_role(**kwargs):
                artifact_stem = kwargs["artifact_stem"]
                stems.append(artifact_stem)
                prompt_path = kwargs["run_dir"] / f"{artifact_stem}_prompt.txt"
                output_path = kwargs["run_dir"] / f"{artifact_stem}.json"
                jsonl_path = kwargs["run_dir"] / f"{artifact_stem}.jsonl"
                stderr_path = kwargs["run_dir"] / f"{artifact_stem}.stderr.txt"
                trace_events_path = kwargs["run_dir"] / f"{artifact_stem}.trace_events.json"
                prompt_path.write_text("prompt", encoding="utf-8")
                output_path.write_text("{}", encoding="utf-8")
                jsonl_path.write_text("", encoding="utf-8")
                stderr_path.write_text("", encoding="utf-8")
                trace_events_path.write_text("[]", encoding="utf-8")
                return {
                    "request_key": kwargs["artifact_stem"].removeprefix("analysis__"),
                    "request_title": kwargs["artifact_stem"],
                    "hypothesis_key": None,
                    "status": "completed",
                    "summary": "ok",
                    "methodology": [],
                    "key_findings": [],
                    "follow_up_questions": [],
                    "cited_sources": [],
                    "created_artifacts": [],
                }, {
                    "artifact_stem": artifact_stem,
                    "model": "gpt-5",
                    "reasoning_effort": "high",
                    "approval_policy": "never",
                    "sandbox_mode": "workspace-write",
                    "web_search_enabled": False,
                    "duration_sec": 0.1,
                    "prompt_chars": 10,
                    "jsonl_chars": 0,
                    "stderr_chars": 0,
                    "trace_event_count": 0,
                    "command_count": 0,
                    "web_search_count": 0,
                    "agent_message_count": 1,
                    "thread_id": "thread-1",
                    "trace_sha256": artifact_stem,
                    "prompt_sha256": "prompt-sha",
                    "output_sha256": "output-sha",
                    "schema_path": str(kwargs["schema_path"]),
                    "artifacts": {
                        "prompt_path": str(prompt_path),
                        "output_path": str(output_path),
                        "jsonl_path": str(jsonl_path),
                        "stderr_path": str(stderr_path),
                        "trace_events_path": str(trace_events_path),
                        "prompt_sha256": "prompt-artifact-sha",
                        "output_sha256": "output-artifact-sha",
                        "jsonl_sha256": "jsonl-artifact-sha",
                        "stderr_sha256": "stderr-artifact-sha",
                        "trace_events_sha256": "trace-events-artifact-sha",
                    },
                    "trace_events": [],
                }

            with patch("confinia.cycle.collect_analysis_requests", return_value=requests), \
                 patch("confinia.cycle.prepare_analysis_workspace", side_effect=fake_prepare_analysis_workspace), \
                 patch("confinia.cycle.run_agent_role", side_effect=fake_run_codex_role), \
                 patch("confinia.cycle.verify_created_artifacts", return_value=[]):
                _run_analysis_lane(
                    storage=storage,
                    repo=root,
                    program=program,
                    data_sources=data_sources,
                    policy=policy,
                    role_prompt_paths={"analysis_worker": root / "analysis_worker.md"},
                    schema_paths={"analysis": root / "analysis.schema.json"},
                    run_id="run-unique",
                    run_dir=run_dir,
                    packet=packet,
                    directive_text="stay read-only",
                    forum_context="# Forum\n\nNo context.",
                    prompt_limits=_prompt_limits(policy, 6000, "analysis_worker"),
                    web_roles=set(),
                    scout_round1={"portfolio_scout": {"analysis_requests": requests}},
                    case_key="case-unique",
                    workspace_root=run_dir,
                )

            self.assertEqual(len(stems), 2)
            self.assertEqual(len(set(stems)), 2)
            self.assertIn("analysis__same-prefix-request-alpha-1234567890", stems)
            self.assertIn("analysis__same-prefix-request-beta-1234567890", stems)
            storage.close()


    def test_daemon_recovers_after_failure(self) -> None:
        run_dir = Path('/tmp/confinia-daemon-test-run')
        scheduler_storage = Mock()
        scheduler_storage.load_next_scheduler_deadline.return_value = None
        with patch('confinia.desk.load_program', return_value=_ProgramStub({"failure_backoff_sec": 1, "failure_backoff_multiplier": 2, "failure_backoff_max_sec": 5})), \
             patch('confinia.desk._scheduler_probe', side_effect=[{"run_full_cycle": True, "wait_seconds": 1, "trigger_report": {}}, {"run_full_cycle": True, "wait_seconds": 1, "trigger_report": {}}]), \
             patch('confinia.desk.Storage', return_value=scheduler_storage), \
             patch('confinia.desk.time.sleep', side_effect=std_time.sleep) as sleep_mock, \
             patch('confinia.desk.cycle', side_effect=[RuntimeError('boom'), run_dir]) as cycle_mock, \
             patch('confinia.desk.load_json', return_value={"recommended_sleep_seconds": 2}), \
             patch.object(Path, 'exists', return_value=True):
            daemon(Path('program.toml'), Path('data_sources.toml'), None, 'daemon', max_cycles=2, force=False, max_runtime_seconds=30)

        self.assertEqual(cycle_mock.call_count, 2)
        self.assertAlmostEqual(sleep_mock.call_args_list[0].args[0], 1, places=3)
        self.assertEqual(len(sleep_mock.call_args_list), 1)

    def test_daemon_flushes_health_while_cycle_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _DaemonProgramStub(root)
            run_dir = root / "runs" / "daemon_20260311T000000Z"
            run_dir.mkdir(parents=True)
            (run_dir / "sleep_report.json").write_text(
                json.dumps({"recommended_sleep_seconds": 2, "cycle_decision": "sleep"}),
                encoding="utf-8",
            )
            writes: list[dict[str, object]] = []

            def fake_write_json(path: Path, payload: dict[str, object]) -> None:
                writes.append(dict(payload))

            def fake_cycle(*args, **kwargs):
                progress_hook = kwargs.get("progress_hook")
                if progress_hook is not None:
                    progress_hook(
                        {
                            "run_id": run_dir.name,
                            "stage": "packet",
                            "run_dir": str(run_dir),
                            "updated_at_utc": "2026-03-11T00:00:00Z",
                            "selected_case_count": 2,
                            "completed_case_count": 0,
                        }
                    )
                std_time.sleep(1.2)
                if progress_hook is not None:
                    progress_hook(
                        {
                            "run_id": run_dir.name,
                            "stage": "process_report",
                            "run_dir": str(run_dir),
                            "updated_at_utc": "2026-03-11T00:00:01Z",
                            "selected_case_count": 2,
                            "completed_case_count": 2,
                        }
                    )
                return run_dir

            scheduler_storage = Mock()
            scheduler_storage.load_next_scheduler_deadline.return_value = None
            with patch("confinia.desk.load_program", return_value=program), \
                 patch("confinia.desk._scheduler_probe", return_value={"run_full_cycle": True, "wait_seconds": 1, "trigger_report": {}}), \
                 patch("confinia.desk.Storage", return_value=scheduler_storage), \
                 patch("confinia.desk.cycle", side_effect=fake_cycle), \
                 patch("confinia.desk.write_json", side_effect=fake_write_json), \
                 patch.object(Path, "exists", return_value=False):
                daemon(
                    Path("program.toml"),
                    Path("data_sources.toml"),
                    None,
                    "daemon",
                    max_cycles=1,
                    force=False,
                    max_runtime_seconds=30,
                )

            running = [payload for payload in writes if payload.get("state") == "running_cycle"]
            self.assertGreaterEqual(len(running), 2)
            self.assertTrue(any(payload.get("current_stage") == "packet" for payload in running))
            self.assertEqual(writes[-1]["state"], "stopped")
            self.assertEqual(writes[-1]["last_success_run_id"], run_dir.name)


if __name__ == "__main__":
    unittest.main()
