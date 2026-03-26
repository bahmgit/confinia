from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List

from .agent_runtime import run_agent_role
from .config import load_data_sources, load_program
from .mandate_program import load_mandate_program
from .cycle import (
    _forum_context_markdown,
    _load_policy,
    _prompt_artifact_access,
    _prompt_limits,
    _record_role_execution,
    _role_approval_policy,
    _role_fallback_models,
    _role_model,
    _role_packet_view,
    _role_reasoning_effort,
    _role_sandbox_mode,
    _role_timeout_sec,
    _source_policy,
    artifact_root,
    load_operator_directive,
    state_db_path,
    workspace_root,
)
from .governance import normalize_indicator_request_payload
from .publisher import publish_site
from .research_jobs import queue_case_analysis_jobs, queue_lab_research_jobs
from .storage import Storage
from .util import ensure_dir, hash_file, load_json, run_id, utc_timestamp, write_json, write_text


def _frontier_report_markdown(report: Dict[str, Any]) -> str:
    lines = [
        f"# Frontier Research Report {report['frontier_run_id']}",
        "",
        f"- Source run: {report['source_run_id']}",
        f"- Trigger classification: {report['trigger_classification']}",
        f"- Status: {report['status']}",
        f"- Summary: {report['summary']}",
        "",
        "## Body",
        report["body_markdown"],
        "",
        "## Proposal Candidates",
    ]
    if not report.get("proposal_candidates"):
        lines.append("- None.")
    for item in report.get("proposal_candidates", []):
        lines.append(
            f"- {item['title']} | {item['action']} {item['venue']} | conf={item['confidence']:.2f} nov={item['novelty_score']:.2f}"
        )
        lines.append(f"  {item['thesis']}")
    lines.extend(["", "## Candidate Hypotheses"])
    if not report.get("candidate_hypotheses"):
        lines.append("- None.")
    for item in report.get("candidate_hypotheses", []):
        lines.append(f"- {item['title']} | conf={item['confidence']:.2f} nov={item['novelty']:.2f}")
        lines.append(f"  {item['thesis']}")
    lines.extend(["", "## Publication Candidates"])
    if not report.get("publication_candidates"):
        lines.append("- None.")
    for item in report.get("publication_candidates", []):
        lines.append(f"- {item['title']} [{item['publication_target']}]")
        lines.append(f"  {item['summary']}")
    lines.extend(["", "## Indicator Requests"])
    if not report.get("indicator_requests"):
        lines.append("- None.")
    for item in report.get("indicator_requests", []):
        lines.append(f"- `{item['label_namespace']}` {item['title']}: {item['objective']}")
    lines.extend(["", "## Analysis Requests"])
    if not report.get("analysis_requests"):
        lines.append("- None.")
    for item in report.get("analysis_requests", []):
        lines.append(f"- {item['title']}: {item['objective']}")
    lines.extend(["", "## Operator Pings"])
    if not report.get("operator_pings"):
        lines.append("- None.")
    for item in report.get("operator_pings", []):
        lines.append(f"- [{item['severity']}] {item['title']}")
        lines.append(f"  {item['message']}")
    lines.extend(["", "## Open Questions"])
    if not report.get("open_questions"):
        lines.append("- None.")
    for item in report.get("open_questions", []):
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def _load_source_artifacts(run_dir: Path) -> Dict[str, Any]:
    def optional_json(name: str) -> Dict[str, Any] | None:
        path = run_dir / name
        return load_json(path) if path.exists() else None

    return {
        "packet": optional_json("research_packet.json"),
        "trigger_report": optional_json("trigger_report.json"),
        "chief": optional_json("chief_strategist.json"),
        "process_report": optional_json("process_report.json"),
        "run_manifest": optional_json("run_manifest.json"),
    }


def _apply_frontier_outputs(storage: Storage, *, source_run_id: str, frontier_run_id: str, output: Dict[str, Any], program) -> List[str]:
    hypothesis_keys: List[str] = []
    for candidate in output.get("candidate_hypotheses", []):
        hypothesis_key = storage.upsert_hypothesis(
            run_id=source_run_id,
            title=candidate["title"],
            thesis=candidate["thesis"],
            venue_scope=candidate.get("venue_scope", []),
            expression_preferences=candidate.get("expression_preferences", []),
            confidence=float(candidate.get("confidence", 0.0)),
            novelty=float(candidate.get("novelty", 0.0)),
            urgency=float(candidate.get("urgency", 0.0)),
            support=candidate.get("supporting_evidence", []),
            counter=candidate.get("counter_evidence", []),
            next_review_at_utc=candidate.get("next_review_at_utc"),
            status="proposal" if candidate.get("should_escalate_now") else "watch",
        )
        hypothesis_keys.append(hypothesis_key)
        storage.add_forum_post(
            run_id=source_run_id,
            round_name="frontier",
            role="frontier_explorer",
            post_type="frontier_hypothesis",
            hypothesis_key=hypothesis_key,
            title=candidate["title"],
            body_markdown=candidate["thesis"] + "\n\nWhy now: " + candidate["why_now"],
            confidence=candidate.get("confidence"),
            novelty=candidate.get("novelty"),
            urgency=candidate.get("urgency"),
            cited_sources=candidate.get("cited_sources", []),
            questions=candidate.get("follow_up_questions", []),
        )
    for proposal in output.get("proposal_candidates", []):
        storage.add_forum_post(
            run_id=source_run_id,
            round_name="frontier",
            role="frontier_explorer",
            post_type="frontier_proposal_candidate",
            hypothesis_key=proposal.get("hypothesis_key"),
            title=proposal["title"],
            body_markdown=proposal["thesis"] + "\n\nWhy now: " + proposal["why_now"],
            confidence=proposal.get("confidence"),
            novelty=proposal.get("novelty_score"),
            urgency=proposal.get("urgency"),
            cited_sources=proposal.get("cited_sources", []),
            questions=proposal.get("open_questions", []),
        )
        storage.record_event(
            run_id=source_run_id,
            event_type="frontier_proposal_candidate",
            severity="normal",
            title=proposal["title"],
            body_markdown=proposal["thesis"],
            payload={
                "frontier_run_id": frontier_run_id,
                "hypothesis_key": proposal.get("hypothesis_key"),
                "action": proposal.get("action"),
                "venue": proposal.get("venue"),
                "confidence": proposal.get("confidence"),
            },
        )
    for publication in output.get("publication_candidates", []):
        storage.record_event(
            run_id=source_run_id,
            event_type="frontier_publication_candidate",
            severity="normal",
            title=publication["title"],
            body_markdown=publication["summary"],
            payload={
                "frontier_run_id": frontier_run_id,
                "publication_target": publication.get("publication_target"),
                "tags": publication.get("tags", []),
            },
        )
    indicator_request_keys: List[str] = []
    for request in output.get("indicator_requests", []):
        normalized = normalize_indicator_request_payload(
            request=request,
            requester_role="frontier_explorer",
            program=program,
        )
        key = storage.create_indicator_request(
            run_id=source_run_id,
            requester_role="frontier_explorer",
            title=normalized["title"],
            objective=normalized["objective"],
            hypothesis_key=normalized.get("hypothesis_key"),
            owner_role=normalized.get("owner_role"),
            ownership_mode=normalized.get("ownership_mode"),
            label_namespace=normalized["label_namespace"],
            target_repo=normalized["target_repo"],
            scope_markdown=normalized["scope_markdown"],
            data_sources=normalized.get("data_sources", []),
            proposed_formula=normalized.get("proposed_formula"),
            backfill_window=normalized.get("backfill_window"),
            validation_notes=normalized.get("validation_notes"),
            validation_contract=normalized.get("validation_contract", []),
            request_contract=normalized.get("request_contract", {}),
            priority=int(normalized.get("priority", 3)),
        )
        indicator_request_keys.append(key)
        storage.add_forum_post(
            run_id=source_run_id,
            round_name="frontier",
            role="frontier_explorer",
            post_type="indicator_request",
            hypothesis_key=normalized.get("hypothesis_key"),
            title=normalized["title"],
            body_markdown=normalized["objective"] + "\n\nScope: " + normalized["scope_markdown"],
            confidence=request.get("confidence"),
            novelty=request.get("novelty"),
            urgency=request.get("urgency"),
            cited_sources=request.get("cited_sources", []),
            questions=request.get("questions", []),
        )
        storage.record_event(
            run_id=source_run_id,
            event_type="frontier_indicator_request",
            severity="normal",
            title=normalized["title"],
            body_markdown=normalized["objective"],
            payload={"frontier_run_id": frontier_run_id, "request_key": key},
        )
    for request in output.get("analysis_requests", []):
        storage.add_forum_post(
            run_id=source_run_id,
            round_name="frontier",
            role="frontier_explorer",
            post_type="analysis_request",
            hypothesis_key=request.get("hypothesis_key"),
            title=request["title"],
            body_markdown=request["objective"] + "\n\nScope: " + request["scope_markdown"],
            confidence=None,
            novelty=None,
            urgency=float(request.get("priority", 1)),
            cited_sources=request.get("cited_sources", []),
            questions=list(request.get("preferred_methods", [])),
        )
    for ping in output.get("operator_pings", []):
        storage.record_event(
            run_id=source_run_id,
            event_type="operator_ping",
            severity=ping["severity"],
            title=ping["title"],
            body_markdown=ping["message"],
            payload={
                "frontier_run_id": frontier_run_id,
                "why_operator_should_know": ping.get("why_operator_should_know"),
            },
        )
    return indicator_request_keys


def frontier_cycle(
    program_path: Path,
    data_sources_path: Path | None = None,
    source_run_id: str | None = None,
    run_id_prefix: str = "frontier",
    force: bool = False,
) -> Path | None:
    program = load_program(program_path)
    repo = workspace_root(program)
    resolved_data_sources_path = (
        data_sources_path or program.resolve_path("ops/confinia/config/data_sources.toml")
    ).resolve()
    data_sources = load_data_sources(resolved_data_sources_path)
    if not bool(program.frontier["enabled"]):
        return None
    policy_path = program.resolve_path(program.prompting["policy_path"])
    policy = _load_policy(policy_path)
    root = artifact_root(program)
    storage = Storage(state_db_path(program))
    try:
        trigger_classifications = tuple(str(item).strip() for item in program.frontier["trigger_classifications"] if str(item).strip()) or ("wake",)
        source_run = (
            storage.load_run(source_run_id)
            if source_run_id
            else storage.load_next_frontier_source_run(trigger_classifications=trigger_classifications)
        )
        if source_run is None:
            return None
        if not force and storage.has_frontier_report_for_source_run(source_run["run_id"]):
            return None
        source_run_dir = Path(str(source_run["run_dir"])).resolve()
        artifacts = _load_source_artifacts(source_run_dir)
        packet = artifacts["packet"]
        trigger_report = artifacts["trigger_report"] or {}
        mandate_payload: Dict[str, Any] = {}
        task_program_paths: tuple[Path, ...] = ()
        mandate_program_markdown = ""
        source_mandate_key = str(source_run.get("mandate_key") or "").strip() or None
        if source_mandate_key:
            mandate_row = storage.load_mandate(source_mandate_key)
            if mandate_row is not None:
                mandate_payload = mandate_row
                program_path = str(mandate_row.get("program_path") or "").strip()
                if program_path:
                    try:
                        mandate_program = load_mandate_program(Path(program_path))
                    except Exception:
                        mandate_program = None
                    if mandate_program is not None:
                        task_program_paths = (mandate_program.path,)
                        mandate_program_markdown = mandate_program.body_markdown
        if not mandate_payload and source_mandate_key:
            mandate_payload = {"mandate_key": source_mandate_key}
        if packet is None:
            raise RuntimeError(f"frontier source run is missing research_packet.json: {source_run['run_id']}")

        _, directive_text = load_operator_directive(program, None)
        role_prompt_paths = program.role_prompt_map()
        schema_paths = program.schema_map()
        research_program_path = program.constitution_prompt_path()
        system_prompt_path = program.resolve_path(program.prompting["system_prompt_path"])
        frontier_run_id = run_id(run_id_prefix)
        frontier_dir = ensure_dir(root / "frontier_runs" / frontier_run_id)

        snapshot = storage.load_memory_snapshot(
            max_hypotheses=int(program.memory["max_active_hypotheses"]),
            max_posts=int(program.forum["max_context_posts"]),
            max_notes=int(program.memory["max_memory_notes"]),
            max_docket=int(program.memory["max_docket_items"]),
            max_cases=int(program.cases["max_open_cases"]),
            max_frontier_reports=int(program.frontier["max_recent_reports"]),
            max_frontier_publications=int(program.frontier["max_recent_publications"]),
        )
        forum_context = _forum_context_markdown(snapshot)
        forum_context_path = frontier_dir / "forum_context.md"
        write_text(forum_context_path, forum_context)
        source_packet_path = source_run_dir / "research_packet.json"
        source_trigger_path = source_run_dir / "trigger_report.json"
        source_process_path = source_run_dir / "process_report.json"
        source_chief_path = source_run_dir / "chief_strategist.json"
        source_manifest_path = source_run_dir / "run_manifest.json"
        artifact_access = _prompt_artifact_access(
            run_dir=frontier_dir,
            packet_path=source_packet_path if source_packet_path.exists() else None,
            forum_context_path=forum_context_path,
            extra_artifacts={
                "source_trigger_report_json": source_trigger_path,
                "source_process_report_json": source_process_path,
                "source_chief_json": source_chief_path,
                "source_run_manifest_json": source_manifest_path,
            },
        )
        frontier_output, frontier_meta = run_agent_role(
            program=program,
            repo_root=repo,
            role_name="frontier_explorer",
            artifact_stem="frontier_explorer",
            system_prompt_path=system_prompt_path,
            role_prompt_path=role_prompt_paths["frontier_explorer"],
            research_program_path=research_program_path,
            task_program_paths=task_program_paths,
            schema_path=schema_paths["frontier"],
            model=_role_model(policy, "frontier_explorer"),
            fallback_models=_role_fallback_models(policy, "frontier_explorer"),
            reasoning_effort=_role_reasoning_effort(policy, "frontier_explorer"),
            approval_policy=_role_approval_policy(policy, "frontier_explorer"),
            sandbox_mode=_role_sandbox_mode(policy, "frontier_explorer"),
            web_search_enabled="frontier_explorer" in {
                item.strip()
                for item in str(policy.get("web_search_roles", "")).split(",")
                if item.strip()
            },
            js_repl_node_path=policy.get("js_repl_node_path"),
            run_dir=frontier_dir,
            context_sections=[
                ("MANDATE JSON", mandate_payload),
                (
                    "PHASE JSON",
                    {
                        "round": "frontier",
                        "role": "frontier_explorer",
                        "mode": "frontier_expedition",
                        "mission": "Deepen materially triggered research, surface publication-worthy findings, and emit candidate hypotheses or proposal ideas without execution authority.",
                    },
                ),
                ("OPERATOR DIRECTIVE", directive_text),
                ("SOURCE POLICY JSON", _source_policy(policy)),
                ("ARTIFACT ACCESS JSON", artifact_access),
                ("RESEARCH PACKET JSON", _role_packet_view(packet, "frontier_explorer")),
                ("FORUM CONTEXT MARKDOWN", forum_context),
                (
                    "CHIEF INPUT JSON",
                    {
                        "source_run": source_run,
                        "trigger_report": trigger_report,
                        "chief_output": artifacts.get("chief"),
                        "process_report": artifacts.get("process_report"),
                        "run_manifest": artifacts.get("run_manifest"),
                    },
                ),
                ("TRIGGER REPORT JSON", trigger_report),
            ],
            prompt_limits=_prompt_limits(
                policy,
                int(program.prompting.get("operator_directive_chars", 6000)),
                "frontier_explorer",
            ),
            timeout_sec=_role_timeout_sec(policy, "frontier_explorer"),
            lease_root=program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases")),
            process_owner={"kind": "run", "key": frontier_run_id},
        )
        frontier_output.setdefault("source_run_id", source_run["run_id"])
        frontier_output.setdefault("frontier_run_id", frontier_run_id)
        frontier_output.setdefault("trigger_classification", source_run.get("trigger_classification") or "wake")
        report_json_path = frontier_dir / "frontier_report.json"
        report_md_path = frontier_dir / "frontier_report.md"
        write_json(report_json_path, frontier_output)
        write_text(report_md_path, _frontier_report_markdown(frontier_output))
        write_json(frontier_dir / "frontier_explorer_meta.json", frontier_meta)
        _record_role_execution(
            storage=storage,
            run_id=source_run["run_id"],
            role_name="frontier_explorer",
            metadata=frontier_meta,
        )
        storage.record_artifact(
            run_id=source_run["run_id"],
            artifact_type="frontier_report_json",
            path=report_json_path,
            sha256=hash_file(report_json_path),
        )
        storage.record_artifact(
            run_id=source_run["run_id"],
            artifact_type="frontier_report_md",
            path=report_md_path,
            sha256=hash_file(report_md_path),
        )
        indicator_request_keys = _apply_frontier_outputs(
            storage,
            source_run_id=source_run["run_id"],
            frontier_run_id=frontier_run_id,
            output=frontier_output,
            program=program,
        )
        _queued_analysis_jobs, analysis_manifest = queue_case_analysis_jobs(
            storage=storage,
            program=program,
            data_sources=data_sources,
            policy=policy,
            run_id=source_run["run_id"],
            mandate_key=source_mandate_key,
            case_key=None,
            run_dir=frontier_dir,
            packet=packet,
            directive_text=directive_text,
            forum_context=forum_context,
            scout_round1={"frontier_explorer": frontier_output},
            case_payload={
                "source_run": source_run,
                "trigger_report": trigger_report,
                "chief_output": artifacts.get("chief"),
                "process_report": artifacts.get("process_report"),
                "run_manifest": artifacts.get("run_manifest"),
            },
            context_spine={
                "scope_kind": "memory_snapshot",
                "scope_key": source_run["run_id"],
                "nodes": list((snapshot.context_summary_pack or {}).get("featured_nodes", [])),
                "edges": [],
                "summary": snapshot.context_summary_pack,
            },
        )
        _queued_lab_research_jobs, lab_research_manifest = queue_lab_research_jobs(
            storage=storage,
            program=program,
            run_id=source_run["run_id"],
            mandate_key=source_mandate_key,
            case_key=None,
            reports={"frontier_explorer": frontier_output},
            source_role="frontier_explorer",
        )
        write_json(frontier_dir / "analysis_manifest.json", analysis_manifest)
        write_json(frontier_dir / "lab_research_manifest.json", lab_research_manifest)
        storage.record_frontier_report(
            mandate_key=source_mandate_key,
            source_run_id=source_run["run_id"],
            frontier_run_id=frontier_run_id,
            status=frontier_output["status"],
            trigger_classification=frontier_output["trigger_classification"],
            summary=frontier_output["summary"],
            body_markdown=frontier_output["body_markdown"],
            proposal_candidates=frontier_output.get("proposal_candidates", []),
            candidate_hypotheses=frontier_output.get("candidate_hypotheses", []),
            publication_candidates=frontier_output.get("publication_candidates", []),
            indicator_requests=frontier_output.get("indicator_requests", []),
            analysis_requests=frontier_output.get("analysis_requests", []),
            operator_pings=frontier_output.get("operator_pings", []),
            open_questions=frontier_output.get("open_questions", []),
            report_json_path=report_json_path,
            report_md_path=report_md_path,
        )
        storage.record_event(
            run_id=source_run["run_id"],
            event_type="frontier_report_written",
            severity="normal",
            title=f"Frontier report {frontier_run_id} written",
            body_markdown=frontier_output["summary"],
            payload={
                "frontier_run_id": frontier_run_id,
                "proposal_candidate_count": len(frontier_output.get("proposal_candidates", [])),
                "publication_candidate_count": len(frontier_output.get("publication_candidates", [])),
                "indicator_request_count": len(indicator_request_keys),
            },
        )
        publish_site(
            storage=storage,
            artifact_root=root,
            publishing_cfg=program.publishing,
            current_run_id=None,
            website_export_cfg=program.website_export,
            program=program,
            runtime_program_path=program_path,
        )
        return frontier_dir
    finally:
        storage.close()


def frontier_daemon(
    program_path: Path,
    *,
    data_sources_path: Path | None = None,
    run_id_prefix: str = "frontier",
    poll_sec: int | None = None,
    max_cycles: int | None = None,
    max_runtime_seconds: int | None = None,
) -> None:
    program = load_program(program_path)
    frontier_cfg = program.frontier
    health_path = program.resolve_path(frontier_cfg.get("health_path", "var/health/hl_confinia_frontier_health.json"))
    if not bool(frontier_cfg.get("enabled", False)):
        write_json(
            health_path,
            {
                "component": "confinia_frontier",
                "status": "stopped",
                "state": "disabled",
                "updated_at_utc": utc_timestamp(),
            },
        )
        return
    sleep_seconds = max(15, int(poll_sec if poll_sec is not None else frontier_cfg.get("poll_sec", 60)))
    health: Dict[str, Any] = {
        "component": "confinia_frontier",
        "status": "ok",
        "state": "starting",
        "last_frontier_run_id": None,
        "last_source_run_id": None,
        "last_run_dir": None,
        "last_error": None,
        "updated_at_utc": utc_timestamp(),
    }
    started = time.monotonic()
    cycles = 0

    def flush() -> None:
        health["updated_at_utc"] = utc_timestamp()
        write_json(health_path, health)

    flush()
    try:
        while True:
            if max_cycles is not None and cycles >= max_cycles:
                break
            if max_runtime_seconds is not None and (time.monotonic() - started) >= max_runtime_seconds:
                break
            health["state"] = "polling"
            flush()
            frontier_dir = frontier_cycle(
                program_path,
                data_sources_path=data_sources_path,
                run_id_prefix=run_id_prefix,
            )
            cycles += 1
            if frontier_dir is None:
                elapsed = time.monotonic() - started
                if max_runtime_seconds is not None and elapsed >= max_runtime_seconds:
                    break
                sleep_budget = sleep_seconds
                if max_runtime_seconds is not None:
                    sleep_budget = min(sleep_seconds, max(0.0, max_runtime_seconds - elapsed))
                if sleep_budget <= 0:
                    break
                time.sleep(sleep_budget)
                continue
            report = load_json(Path(frontier_dir) / "frontier_report.json")
            health["state"] = "idle"
            health["last_frontier_run_id"] = report.get("frontier_run_id")
            health["last_source_run_id"] = report.get("source_run_id")
            health["last_run_dir"] = str(frontier_dir)
            health["last_error"] = None
            flush()
            elapsed = time.monotonic() - started
            if max_runtime_seconds is not None and elapsed >= max_runtime_seconds:
                break
            sleep_budget = sleep_seconds
            if max_runtime_seconds is not None:
                sleep_budget = min(sleep_seconds, max(0.0, max_runtime_seconds - elapsed))
            if sleep_budget <= 0:
                break
            time.sleep(sleep_budget)
    except Exception as exc:
        health["status"] = "degraded"
        health["state"] = "failed"
        health["last_error"] = str(exc)
        flush()
        raise
    finally:
        if health.get("state") != "failed":
            health["state"] = "stopped"
            flush()
