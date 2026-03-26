from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .audit_pack import build_audit_packs
from .config import load_data_sources, load_program
from .cycle import artifact_root, state_db_path
from .publisher import publish_site
from .render import render_markdown_brief, render_process_report
from .storage import Storage
from .truth_intelligence import compact_truth_scorecard
from .truth_scoring import reconcile_truth_scoring
from .util import excerpt, load_json, utc_timestamp, write_json, write_text


def _job_status_counts(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {"queued": 0, "running": 0, "completed": 0, "failed": 0, "cancelled": 0}
    for row in rows:
        status = str(row.get("status") or "")
        if status in counts:
            counts[status] += 1
    return counts


def _async_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = _job_status_counts(rows)
    completed = [row for row in rows if str(row.get("status") or "") == "completed"]
    failed = [row for row in rows if str(row.get("status") or "") in {"failed", "cancelled"}]
    by_kind: Dict[str, int] = {}
    for row in completed:
        kind = str(row.get("job_kind") or "job")
        by_kind[kind] = by_kind.get(kind, 0) + 1
    fragments = []
    for kind, count in sorted(by_kind.items()):
        fragments.append(f"{count} {kind.replace('_', ' ')}")
    headline = "No async research completed."
    if completed:
        headline = f"Async corroboration settled with {len(completed)} completed jobs"
        if fragments:
            headline += f" ({', '.join(fragments)})"
        headline += "."
    if failed:
        headline += f" {len(failed)} jobs ended failed/cancelled."
    notable = [
        {
            "job_key": row.get("job_key"),
            "job_kind": row.get("job_kind"),
            "title": row.get("title"),
            "status": row.get("status"),
            "summary": row.get("summary"),
            "report_json_path": row.get("report_json_path"),
            "report_md_path": row.get("report_md_path"),
        }
        for row in completed[:8]
    ]
    failures = [
        {
            "job_key": row.get("job_key"),
            "job_kind": row.get("job_kind"),
            "title": row.get("title"),
            "status": row.get("status"),
            "summary": row.get("summary"),
            "error_text": row.get("error_text"),
        }
        for row in failed[:8]
    ]
    top_lines = [excerpt(str(row.get("summary") or ""), 220) for row in completed if str(row.get("summary") or "").strip()]
    return {
        "generated_at_utc": utc_timestamp(),
        "counts": counts,
        "summary": headline if not top_lines else f"{headline} Main additions: {' | '.join(top_lines[:3])}",
        "completed_jobs": notable,
        "failed_jobs": failures,
    }


def _load_toml(path: Path) -> Dict[str, Any]:
    try:
        import tomllib  # type: ignore[attr-defined]
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    return tomllib.loads(path.read_text(encoding="utf-8"))


def reconcile_run_after_async(
    *,
    runtime_program_path: Path,
    run_id: str,
    force: bool = False,
) -> Dict[str, Any] | None:
    program = load_program(runtime_program_path)
    storage = Storage(state_db_path(program))
    try:
        run_row = storage.load_run(run_id)
        if run_row is None:
            return None
        run_dir = Path(str(run_row.get("run_dir") or "")).resolve()
        if not run_dir.exists():
            return None
        research_jobs = storage.load_run_research_jobs(run_id)
        async_summary = _async_summary(research_jobs)
        counts = async_summary["counts"]
        if not force and (counts["queued"] > 0 or counts["running"] > 0):
            return {
                "run_id": run_id,
                "status": "pending_async",
                "run_dir": str(run_dir),
                "async_summary": async_summary,
            }

        chief_path = run_dir / "chief_strategist.json"
        if not chief_path.exists():
            return None
        chief_output = load_json(chief_path)
        chief_output = chief_output if isinstance(chief_output, dict) else {}
        existing_manifest = load_json(run_dir / "run_manifest.json") if (run_dir / "run_manifest.json").exists() else {}
        existing_manifest = existing_manifest if isinstance(existing_manifest, dict) else {}
        case_reports = list(existing_manifest.get("case_manifests") or [])
        analysis_reports = storage.load_run_analysis_reports(run_id)
        initial_process = load_json(run_dir / "process_report.json") if (run_dir / "process_report.json").exists() else {}
        process_report = dict(initial_process) if isinstance(initial_process, dict) else {}
        process_report.setdefault("run_id", run_id)
        process_report.setdefault("generated_at_utc", utc_timestamp())
        process_report.setdefault("cycle_decision", chief_output.get("cycle_decision"))
        process_report.setdefault("summary", chief_output.get("executive_summary") or run_row.get("summary") or "")
        process_report.setdefault("provisional_truth_summary", chief_output.get("provisional_truth_summary"))
        process_report.setdefault("adjudications", chief_output.get("adjudications", []))
        process_report.setdefault("forecast_contracts", chief_output.get("forecast_contracts", []))
        process_report.setdefault("flaw_assessments", storage.load_run_flaw_assessments(run_id))
        process_report.setdefault("role_assessments", storage.load_run_role_assessments(run_id))
        process_report.setdefault("process_findings", chief_output.get("process_findings", []))
        process_report["analysis_reports"] = analysis_reports
        process_report["async_settlement"] = async_summary
        metrics = dict(process_report.get("metrics") or {})
        metrics.update(
            {
                "async_queued_job_count": counts["queued"],
                "async_running_job_count": counts["running"],
                "async_completed_job_count": counts["completed"],
                "async_failed_job_count": counts["failed"],
                "async_cancelled_job_count": counts["cancelled"],
                "async_settled_at_utc": utc_timestamp(),
            }
        )
        process_report["metrics"] = metrics

        brief_payload = {
            **chief_output,
            "analysis_reports": analysis_reports,
            "case_reports": case_reports,
            "settlement_status": "settled",
            "settlement_summary": async_summary["summary"],
            "async_research_jobs": async_summary["completed_jobs"],
            "async_failed_jobs": async_summary["failed_jobs"],
        }
        write_json(run_dir / "async_research_settlement.json", async_summary)
        settlement_md = [
            f"# Async Research Settlement {run_id}",
            "",
            f"- Summary: {async_summary['summary']}",
            f"- Completed: {counts['completed']}",
            f"- Failed: {counts['failed']}",
            f"- Cancelled: {counts['cancelled']}",
            "",
            "## Completed Jobs",
        ]
        if not async_summary["completed_jobs"]:
            settlement_md.append("- None.")
        for row in async_summary["completed_jobs"]:
            settlement_md.append(f"- {row['job_kind']} {row['title']}: {row.get('summary') or ''}")
        settlement_md.extend(["", "## Failed Jobs"])
        if not async_summary["failed_jobs"]:
            settlement_md.append("- None.")
        for row in async_summary["failed_jobs"]:
            settlement_md.append(f"- {row['job_kind']} {row['title']}: {row.get('error_text') or row.get('summary') or ''}")
        write_text(run_dir / "async_research_settlement.md", "\n".join(settlement_md) + "\n")

        write_text(run_dir / "brief.md", render_markdown_brief(brief_payload))
        write_json(run_dir / "process_report.json", process_report)
        write_text(run_dir / "process_report.md", render_process_report(process_report))

        mandate_eval = load_json(run_dir / "mandate_evaluation.json") if (run_dir / "mandate_evaluation.json").exists() else {}
        mandate_eval = dict(mandate_eval) if isinstance(mandate_eval, dict) else {}
        mandate_eval["completion_state"] = "completed"
        mandate_eval["queued_research_job_count"] = counts["queued"]
        mandate_eval["running_research_job_count"] = counts["running"]
        mandate_eval["completed_research_job_count"] = counts["completed"]
        mandate_eval["failed_research_job_count"] = counts["failed"]
        mandate_eval["cancelled_research_job_count"] = counts["cancelled"]
        mandate_eval["settlement_status"] = "settled"
        mandate_eval["settlement_summary"] = async_summary["summary"]

        chief_decision = str(chief_output.get("cycle_decision") or run_row.get("chief_decision") or "monitor")
        recommended_sleep = int(chief_output.get("recommended_sleep_seconds") or run_row.get("recommended_sleep_seconds") or 0)
        settled_summary = str(async_summary["summary"] or chief_output.get("executive_summary") or run_row.get("summary") or "")
        storage.record_run_complete(
            run_id,
            "completed",
            chief_decision,
            recommended_sleep,
            settled_summary,
            truth_anchor=run_row.get("truth_anchor"),
        )
        if run_row.get("mandate_key"):
            storage.update_mandate_status(str(run_row["mandate_key"]), status="completed", summary=settled_summary, completed=True)

        policy = {}
        if getattr(program, "prompting", None):
            policy_path = program.resolve_path(program.prompting.get("policy_path", ""))
            if str(policy_path).strip() and Path(policy_path).exists():
                policy = _load_toml(Path(policy_path))
        data_sources = None
        if getattr(program, "notifier", None):
            data_sources_path = program.resolve_path(program.notifier.get("data_sources_path", ""))
            if str(data_sources_path).strip() and Path(data_sources_path).exists():
                data_sources = load_data_sources(Path(data_sources_path))
        truth_scoring_manifest = reconcile_truth_scoring(
            storage=storage,
            program=program,
            policy=policy,
            data_sources=data_sources,
            run_id=run_id,
            run_dir=run_dir,
        )
        truth_scorecard_pack = compact_truth_scorecard(truth_scoring_manifest.get("truth_scorecard") or {})
        brief_payload["settlement_status"] = "truth_scored"
        brief_payload["settlement_summary"] = (
            f"{(truth_scoring_manifest.get('settlement_summary') or {}).get('settled_count', 0)} forecast contracts settled, "
            f"{(truth_scoring_manifest.get('settlement_summary') or {}).get('expired_count', 0)} expired."
        )
        brief_payload["truth_scorecard"] = truth_scorecard_pack
        write_text(run_dir / "brief.md", render_markdown_brief(brief_payload))
        process_report["truth_settlement"] = {
            "settlement_summary": truth_scoring_manifest.get("settlement_summary") or {},
            "truth_scorecard_path": truth_scoring_manifest.get("truth_scorecard_path"),
            "policy_adjustment_candidates": [
                {
                    "title": item.get("title"),
                    "priority": item.get("priority"),
                    "target_surface": item.get("target_surface"),
                }
                for item in list(truth_scoring_manifest.get("policy_adjustment_candidates") or [])[:4]
            ],
        }
        process_report["truth_scorecard"] = truth_scorecard_pack
        process_report["metrics"] = {
            **dict(process_report.get("metrics") or {}),
            "truth_contract_count": int(truth_scorecard_pack.get("contract_count") or 0),
            "truth_open_contract_count": int(truth_scorecard_pack.get("open_count") or 0),
            "truth_accuracy": (truth_scorecard_pack.get("overall") or {}).get("accuracy"),
            "chief_truth_accuracy": (truth_scorecard_pack.get("chief_accuracy") or {}).get("accuracy"),
            "abstention_precision": (truth_scorecard_pack.get("abstention_precision") or {}).get("accuracy"),
            "skeptic_rescue_rate": (truth_scorecard_pack.get("skeptic_rescue") or {}).get("rescue_rate"),
        }
        write_json(run_dir / "process_report.json", process_report)
        write_text(run_dir / "process_report.md", render_process_report(process_report))
        mandate_eval["truth_settlement"] = truth_scoring_manifest.get("settlement_summary") or {}
        mandate_eval["truth_scorecard"] = truth_scorecard_pack
        write_json(run_dir / "mandate_evaluation.json", mandate_eval)

        audit_pack_manifest = build_audit_packs(
            storage=storage,
            run_id=run_id,
            run_dir=run_dir,
            packet=load_json(run_dir / "research_packet.json") if (run_dir / "research_packet.json").exists() else {},
            chief_output=chief_output,
            process_report=process_report,
        )
        site_manifest = publish_site(
            storage=storage,
            artifact_root=artifact_root(program),
            publishing_cfg=program.publishing,
            current_run_id=run_id,
            website_export_cfg=program.website_export,
            program=program,
            runtime_program_path=runtime_program_path,
        )
        manifest = dict(existing_manifest)
        manifest.update(
            {
                "run_id": run_id,
                "generated_at_utc": utc_timestamp(),
                "mandate_evaluation": mandate_eval,
                "async_settlement": async_summary,
                "truth_scoring_manifest": truth_scoring_manifest,
                "audit_pack_manifest": audit_pack_manifest,
                "site_manifest": site_manifest,
            }
        )
        write_json(run_dir / "run_manifest.json", manifest)
        storage.record_event(
            run_id=run_id,
            event_type="run_async_settled",
            severity="normal",
            title="Async research settled",
            body_markdown=async_summary["summary"],
            payload={"counts": counts},
        )
        return {
            "run_id": run_id,
            "status": "completed",
            "run_dir": str(run_dir),
            "async_summary": async_summary,
        }
    finally:
        storage.close()
