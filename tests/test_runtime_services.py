from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confinia.runtime_services import data_source_probe_snapshot, guardian_service_snapshot, repair_stale_active_runs, stale_active_runs
from confinia.storage import Storage


class RuntimeServicesTests(unittest.TestCase):
    def test_guardian_service_snapshot_skips_disabled_services(self) -> None:
        class ProgramStub:
            def __init__(self) -> None:
                self.root = Path("/tmp")
                self.guardian = {
                    "services": [
                        {"name": "legacy", "enabled": False, "mode": "file_json", "health_path": "/tmp/unused"},
                        {"name": "active", "mode": "file_json", "health_path": "/tmp/active"},
                    ]
                }

        with patch("confinia.runtime_services._service_health", return_value=(True, {"ok": True}, "")):
            snapshot = guardian_service_snapshot(ProgramStub(), include_queue=False)
        self.assertEqual([row["name"] for row in snapshot["services"]], ["active"])

    def test_stale_active_runs_detect_and_repair_missing_leases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "var/confinia").mkdir(parents=True, exist_ok=True)
            run_dir = root / "var/confinia/runs/stale-run"
            run_dir.mkdir(parents=True, exist_ok=True)
            storage = Storage(root / "var/confinia/state.sqlite")
            try:
                storage.create_mandate(
                    mandate_key="mandate-1",
                    program_path=root / "program.md",
                    program_sha256="sha",
                    program_kind="decision_review",
                    title="Test mandate",
                    objective="Repair stale run state.",
                    request_payload={},
                    requested_by="test",
                    status="running",
                )
                storage.record_run_start(
                    run_id="stale-run",
                    mandate_key="mandate-1",
                    run_dir=run_dir,
                    packet_hash="packet",
                    trigger_report={"classification": "wake"},
                )
            finally:
                storage.close()
            old_ts = 946684800
            Path(run_dir).touch()
            import os
            os.utime(run_dir, (old_ts, old_ts))
            storage = Storage(root / "var/confinia/state.sqlite")
            try:
                storage._execute(
                    "update runs set started_at_utc = ? where run_id = ?",
                    ("2000-01-01T00:00:00Z", "stale-run"),
                )
                storage.conn.commit()
            finally:
                storage.close()
            class ProgramStub:
                def __init__(self, base: Path) -> None:
                    self.root = base
                    self.runtime = {
                        "state_db_path": "var/confinia/state.sqlite",
                        "process_lease_dir": "var/confinia/process_leases",
                    }
                    self.guardian = {"services": []}
                    self.research_jobs = {}

                def resolve_path(self, relative: str) -> Path:
                    return (self.root / relative).resolve()

            program = ProgramStub(root)
            program_path = root / "program.toml"
            with patch("confinia.runtime_services.load_program", return_value=program):
                stale = stale_active_runs(program_path, stale_after_sec=180)
                self.assertEqual(len(stale), 1)
                repaired = repair_stale_active_runs(program_path, stale_after_sec=180)
                self.assertEqual(len(repaired), 1)
            storage = Storage(root / "var/confinia/state.sqlite")
            try:
                run = storage.load_run("stale-run")
                mandate = storage.load_mandate("mandate-1")
                self.assertEqual(run["status"], "failed")
                self.assertEqual(mandate["status"], "blocked")
            finally:
                storage.close()

    def test_data_source_probe_snapshot_marks_optional_sources_without_failing_required_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshots = root / "snapshots"
            snapshots.mkdir(parents=True, exist_ok=True)
            (snapshots / "market.json").write_text("{}", encoding="utf-8")
            (snapshots / "indicator.json").write_text("{}", encoding="utf-8")
            data_sources_path = root / "data_sources.toml"
            data_sources_path.write_text(
                """
[market_core]
provider = "file_market"
snapshot_json_path = "snapshots/market.json"

[market_indicator]
provider = "file_indicator"
snapshot_json_path = "snapshots/indicator.json"

[macro]
provider = "postgres_macro"
enabled = false

[options]
provider = "postgres_options"
enabled = false

[web]
enabled = true

[alpha_lab]
provider = "file_alpha_lab"
enabled = true
latest_json_path = "missing/latest_lab.json"

[position_backend]
provider = "http_position_backend"
enabled = false
""".strip(),
                encoding="utf-8",
            )

            class ProgramStub:
                def __init__(self) -> None:
                    self.notifier = {"data_sources_path": str(data_sources_path)}
                    self.guardian = {"enabled": False, "services": []}

                def resolve_path(self, relative: str) -> Path:
                    return (root / relative).resolve()

            probes = data_source_probe_snapshot(ProgramStub())
            probe_by_name = {row["name"]: row for row in probes}
            self.assertEqual(probe_by_name["market_core"]["status"], "ready")
            self.assertEqual(probe_by_name["market_indicator"]["status"], "ready")
            self.assertEqual(probe_by_name["alpha_lab"]["status"], "missing")
            self.assertFalse(probe_by_name["alpha_lab"]["required"])
            self.assertEqual(probe_by_name["position_backend"]["status"], "disabled")
