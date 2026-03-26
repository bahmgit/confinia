from pathlib import Path
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import jsonschema  # noqa: F401
except ModuleNotFoundError:
    jsonschema_stub = types.ModuleType("jsonschema")
    jsonschema_stub.validate = lambda *args, **kwargs: None
    jsonschema_stub.ValidationError = ValueError
    sys.modules.setdefault("jsonschema", jsonschema_stub)

try:
    import tomllib  # noqa: F401
except ModuleNotFoundError:
    try:
        import tomli  # noqa: F401
    except ModuleNotFoundError:
        toml_stub = types.ModuleType("tomli")
        toml_stub.loads = lambda *args, **kwargs: {}
        sys.modules.setdefault("tomli", toml_stub)
        sys.modules.setdefault("tomllib", toml_stub)

try:
    import psycopg  # noqa: F401
    import psycopg.rows  # noqa: F401
except ModuleNotFoundError:
    psycopg_stub = types.ModuleType("psycopg")
    psycopg_stub.Error = Exception
    psycopg_stub.Connection = object
    psycopg_stub.connect = lambda *args, **kwargs: None
    psycopg_rows_stub = types.ModuleType("psycopg.rows")
    psycopg_rows_stub.dict_row = object()
    sys.modules.setdefault("psycopg", psycopg_stub)
    sys.modules.setdefault("psycopg.rows", psycopg_rows_stub)

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    requests_stub = types.ModuleType("requests")
    requests_stub.get = lambda *args, **kwargs: None
    sys.modules.setdefault("requests", requests_stub)

from confinia.process_leases import (
    heartbeat_process_lease,
    load_process_leases,
    register_process_lease,
    reap_orphaned_process_leases,
)
from confinia.research_jobs import (
    _alpha_lab_subprocess_env,
    cancel_runtime_research_job,
    queue_lab_research_jobs,
    queue_case_analysis_jobs,
    research_job_runtime_payload,
    render_research_job_operator_text,
)
from confinia.storage import Storage


class _ProgramStub:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.runtime = {
            "artifact_root": "var/confinia",
        }
        self.analysis = {
            "enabled": True,
            "auto_run": True,
            "max_requests_per_case": 3,
        }
        self.research_jobs = {
            "enabled": True,
            "queue_analysis": True,
            "queue_lab_research": True,
            "job_subdir": "research_jobs",
            "max_lab_research_jobs": 4,
        }

    def resolve_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self.root / path


def _data_sources_stub():
    return types.SimpleNamespace(
        market_core={"dsn_env": "MARKET_CORE_DSN", "mode": "postgres", "symbol": "PRIMARY-USD"},
        market_indicator={"dsn_env": "MARKET_INDICATOR_DSN", "mode": "postgres", "symbol": "PRIMARY-USD"},
        macro={"dsn_env": "MACRO_DSN", "mode": "repo", "repo_root": "/tmp/macro", "overlay_json_path": None},
        options={"dsn_env": "OPTIONS_DSN", "mode": "repo", "repo_root": "/tmp/options", "health_json_path": None, "max_snapshot_age_ms": 60000, "max_expiries": 8},
        alpha_lab={"enabled": False},
        position_backend={"enabled": False, "base_url": None, "token_env": None},
    )


class ResearchJobsTests(unittest.TestCase):
    def test_reap_orphaned_process_leases_can_scope_to_research_jobs_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lease_root = root / "leases"
            run_dir = root / "run"
            run_dir.mkdir(parents=True)
            register_process_lease(
                lease_root=lease_root,
                owner_kind="run",
                owner_key="run-1",
                role_name="flow_scout",
                artifact_stem="flow",
                pid=0,
                cmd=["codex", "exec"],
                run_dir=run_dir,
            )
            register_process_lease(
                lease_root=lease_root,
                owner_kind="research_job",
                owner_key="job-1",
                role_name="analysis_worker",
                artifact_stem="analysis",
                pid=0,
                cmd=["codex", "exec"],
                run_dir=run_dir,
            )
            reaped = reap_orphaned_process_leases(
                lease_root,
                active_run_ids=[],
                active_job_keys=[],
                owner_kinds=("research_job",),
            )
            self.assertEqual(len(reaped), 1)
            self.assertEqual(reaped[0]["owner_kind"], "research_job")
            leases = {item["owner_kind"] for item in load_process_leases(lease_root)}
            self.assertEqual(leases, {"run"})

    def test_queue_lab_research_jobs_creates_queued_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _ProgramStub(root)
            storage = Storage(root / "state.sqlite")
            reports = {
                "research_editor": {
                    "analysis_requests": [
                        {
                            "title": "Failed auction benchmark",
                            "objective": "Adjudicate failed-auction probability with bounded walk-forward experiments.",
                            "hypothesis_key": "hypo-1",
                            "scope_markdown": "Compare feature profiles.",
                            "data_sources": ["market_core", "options_surface"],
                            "preferred_methods": ["alpha_lab_research"],
                            "preferred_deliverables": ["json"],
                            "priority": 4,
                            "cited_sources": [],
                            "experiment_spec": {
                                "target_kinds": ["failed_auction_probability"],
                                "horizons_hours": [12, 24],
                            },
                        }
                    ]
                }
            }
            rows, manifest = queue_lab_research_jobs(
                storage=storage,
                program=program,
                run_id="run-1",
                case_key="case-1",
                reports=reports,
                source_role="research_editor",
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["job_kind"], "lab_research")
            self.assertEqual(rows[0]["status"], "queued")
            self.assertEqual(manifest["execution_mode"], "queued")
            request = manifest["requests"][0]["request"]
            self.assertEqual(request["experiment_spec"]["target_kinds"], ["failed_auction_probability"])
            job_dir = Path(rows[0]["job_dir"])
            self.assertTrue((job_dir / "lab_research_request.json").exists())
            loaded = storage.load_research_job(rows[0]["job_key"])
            self.assertEqual(loaded["job_kind"], "lab_research")
            self.assertEqual(loaded["requested_by_roles"], ["research_editor"])
            storage.close()

    def test_queue_lab_research_jobs_honors_mandate_program_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _ProgramStub(root)
            storage = Storage(root / "state.sqlite")
            mandate_program_path = root / "macro_thesis.md"
            mandate_program_path.write_text(
                "+++\n"
                "program_kind = \"macro_thesis\"\n"
                "title = \"PRIMARY Macro Thesis\"\n"
                "objective = \"Test\"\n"
                "[research_jobs]\n"
                "max_lab_research_jobs = 1\n"
                "+++\n\n"
                "Test body.\n",
                encoding="utf-8",
            )
            storage.create_mandate(
                mandate_key="mandate-1",
                program_path=mandate_program_path,
                program_sha256="sha",
                program_kind="macro_thesis",
                title="PRIMARY Macro Thesis",
                objective="Test",
                request_payload={},
                status="running",
            )
            reports = {
                "research_editor": {
                    "analysis_requests": [
                        {
                            "title": "Experiment A",
                            "objective": "A",
                            "scope_markdown": "A",
                            "preferred_methods": ["alpha_lab_research"],
                            "priority": 2,
                            "experiment_spec": {"target_kinds": ["a"]},
                        },
                        {
                            "title": "Experiment B",
                            "objective": "B",
                            "scope_markdown": "B",
                            "preferred_methods": ["alpha_lab_research"],
                            "priority": 1,
                            "experiment_spec": {"target_kinds": ["b"]},
                        },
                    ]
                }
            }
            with mock.patch(
                "confinia.research_jobs.load_mandate_program",
                return_value=types.SimpleNamespace(research_jobs={"max_lab_research_jobs": 1}),
            ):
                rows, manifest = queue_lab_research_jobs(
                    storage=storage,
                    program=program,
                    run_id="run-1",
                    case_key="case-1",
                    reports=reports,
                    source_role="research_editor",
                    mandate_key="mandate-1",
                )
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(manifest["requests"]), 1)
            self.assertEqual(manifest["requests"][0]["request"]["title"], "Experiment A")
            storage.close()

    def test_alpha_lab_subprocess_env_supplies_runtime_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _ProgramStub(root)
            alpha_root = root / "alpha-lab"
            with mock.patch.dict(os.environ, {}, clear=True):
                env = _alpha_lab_subprocess_env(program)
            self.assertEqual(env["ALPHA_LAB_ROOT"], str(alpha_root.resolve()))
            self.assertEqual(env["ALPHA_LAB_CONFIG"], str((alpha_root / "config" / "alpha_lab.toml").resolve()))
            self.assertEqual(env["ALPHA_LAB_RUNTIME_ROOT"], str((alpha_root / "service_runtime").resolve()))
            self.assertTrue((alpha_root / "service_runtime" / "published").exists())
            self.assertTrue((alpha_root / "service_runtime" / "cache" / "huggingface").exists())

    def test_queue_case_analysis_jobs_uses_scenario_lab_for_scenario_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = _ProgramStub(root)
            storage = Storage(root / "state.sqlite")
            rows, manifest = queue_case_analysis_jobs(
                storage=storage,
                program=program,
                data_sources=_data_sources_stub(),
                policy={},
                run_id="run-scenario",
                case_key="case-1",
                run_dir=root / "run",
                packet={"context_summary_pack": {}},
                directive_text="Be disciplined.",
                forum_context="# Forum\n",
                scout_round1={
                    "frontier_explorer": {
                        "analysis_requests": [
                            {
                                "title": "Rates shock path tree",
                                "objective": "Map likely path dependence through a hawkish macro shock.",
                                "context_key": "case-1",
                                "scope_markdown": "Focus on PRIMARY and liquid derivatives.",
                                "data_sources": ["market_core"],
                                "preferred_methods": ["scenario_tree"],
                                "preferred_deliverables": ["markdown"],
                                "priority": 4,
                                "cited_sources": [],
                                "request_kind": "scenario_lab",
                                "scenario_spec": {
                                    "actors": ["macro_desk", "perp_momentum"],
                                    "shock_type": "hawkish_surprise",
                                },
                            }
                        ]
                    }
                },
                case_payload={"case_key": "case-1", "title": "PRIMARY macro spillover"},
                context_spine={"scope_kind": "case", "scope_key": "case-1", "nodes": [], "edges": [], "summary": {}},
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["job_kind"], "scenario_lab")
            self.assertEqual(manifest["requests"][0]["job"]["job_kind"], "scenario_lab")
            workspace_dir = Path(rows[0]["job_dir"]) / manifest["requests"][0]["request"]["request_key"]
            self.assertTrue((workspace_dir / "scenario_request.json").exists())
            self.assertTrue((workspace_dir / "scenario_world.json").exists())
            self.assertTrue((Path(rows[0]["job_dir"]) / "context_digest.md").exists())
            storage.close()

    def test_research_job_runtime_payload_includes_lease_and_excerpt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            job_dir = root / "research_jobs" / "job-1"
            job_dir.mkdir(parents=True)
            (job_dir / "worker.jsonl").write_text('{"type":"thread.started"}\n', encoding="utf-8")
            (job_dir / "worker.stderr.txt").write_text("line-1\nline-2\nline-3\n", encoding="utf-8")
            storage.ensure_research_job(
                job_key="job-1",
                source_run_id="run-1",
                source_case_key="case-1",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Acceptance audit",
                objective="Replay acceptance.",
                priority=3,
                requested_by_roles=["chief_strategist"],
                request_payload={},
                job_dir=job_dir,
            )
            claimed = storage.claim_next_research_job(worker_id="worker-1")
            self.assertIsNotNone(claimed)
            lease_root = root / "leases"
            lease_key = register_process_lease(
                lease_root=lease_root,
                owner_kind="research_job",
                owner_key="job-1",
                role_name="analysis_worker",
                artifact_stem="analysis_job",
                pid=1234,
                cmd=["codex", "exec"],
                run_dir=job_dir,
            )
            heartbeat_process_lease(
                lease_root,
                lease_key,
                extra={
                    "jsonl_live_path": str(job_dir / "worker.jsonl"),
                    "stderr_live_path": str(job_dir / "worker.stderr.txt"),
                    "primary_output_path": str(job_dir / "worker.jsonl"),
                },
            )
            payload = research_job_runtime_payload(storage, lease_root=lease_root, limit=5, tail_chars=120)
            self.assertEqual(payload["counts"]["running"], 1)
            self.assertEqual(len(payload["jobs"]), 1)
            self.assertEqual(payload["jobs"][0]["active_lease"]["pid"], 1234)
            self.assertIn("line-3", payload["jobs"][0]["recent_excerpt"])
            self.assertTrue(Path(payload["jobs"][0]["operator_view"]["primary_output_path"]).samefile(job_dir / "worker.jsonl"))
            inspect_paths = payload["jobs"][0]["operator_view"]["inspect_paths"]
            self.assertTrue(any(Path(item["path"]).samefile(job_dir / "worker.jsonl") for item in inspect_paths))
            rendered = render_research_job_operator_text(payload)
            self.assertIn("Primary Output", rendered)
            self.assertIn("worker.jsonl", rendered)
            storage.close()

    def test_cancel_runtime_research_job_cancels_job_and_reaps_lease(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            storage = Storage(root / "state.sqlite")
            job_dir = root / "research_jobs" / "job-1"
            job_dir.mkdir(parents=True)
            storage.ensure_research_job(
                job_key="job-1",
                source_run_id="run-1",
                source_case_key="case-1",
                source_hypothesis_key=None,
                job_kind="analysis",
                role_name="analysis_worker",
                title="Acceptance audit",
                objective="Replay acceptance.",
                priority=3,
                requested_by_roles=["chief_strategist"],
                request_payload={},
                job_dir=job_dir,
            )
            storage.claim_next_research_job(worker_id="worker-1")
            lease_root = root / "leases"
            register_process_lease(
                lease_root=lease_root,
                owner_kind="research_job",
                owner_key="job-1",
                role_name="analysis_worker",
                artifact_stem="analysis_job",
                pid=0,
                cmd=["codex", "exec"],
                run_dir=job_dir,
            )
            payload = cancel_runtime_research_job(storage, lease_root=lease_root, job_key="job-1", summary="Cancelled.")
            self.assertEqual(payload["status"], "cancelled")
            self.assertEqual(payload["job"]["status"], "cancelled")
            self.assertFalse(any(lease_root.glob("*.json")))
            storage.close()


if __name__ == "__main__":
    unittest.main()
