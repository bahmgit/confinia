from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .alpha_lab_state import load_current_alpha_lab_review_rows, resolve_current_alpha_lab_sleeve
from .agent_runtime import runtime_health, runtime_routing_rows
from .config import load_program
from .control_plane import open_control_plane
from .desk import artifact_root, daemon, preflight, state_db_path
from .frontier import frontier_cycle, frontier_daemon
from .guardian import guardian_daemon
from .governance import validate_indicator_approval
from .home import _upsert_runtime_env, ensure_home_dirs, resolve_home, resolve_source_root, seed_runtime_assets, seed_runtime_tree
from .installation import update_managed_install
from .mandates import list_mandates, load_run_roles, load_run_status, resume_mandate, run_mandate
from .mandate_batch import run_mandate_batch
from .notifier import notifier_daemon
from .onboarding import OnboardingCancelledError, render_onboarding_summary, run_onboarding_wizard
from .program_scorecard import build_role_program_scorecard, scorecard_rows
from .profiles import available_profiles, materialize_profile
from .publisher import publish_site
from .research_jobs import (
    cancel_runtime_research_job,
    research_job_daemon,
    research_job_runtime_payload,
    render_research_job_operator_text,
)
from .runtime_services import doctor_snapshot, guardian_service_snapshot, research_worker_status
from .service_manager import install_services, start_services, stop_services, uninstall_services
from .storage import Storage
from .util import load_json, sha256_text, write_text


_PUBLIC_TOP_LEVEL_COMMANDS = (
    "onboard",
    "preflight",
    "run",
    "services",
    "doctor",
    "update",
    "models",
    "review",
    "control",
    "context",
    "jobs",
    "indicators",
    "sleeves",
    "scorecard",
    "publish",
    "profiles",
)
_LEGACY_TOP_LEVEL_COMMANDS = {
    "cycle",
    "run-mandate",
    "resume-mandate",
    "list-mandates",
    "batch-mandates",
    "frontier-cycle",
}


def _load_toml(path: Path) -> dict:
    try:
        import tomllib  # type: ignore[attr-defined]
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _source_env_file(path: Path) -> bool:
    proc = subprocess.run(
        ["zsh", "-lc", f"source {path} >/dev/null 2>&1 && env -0"],
        capture_output=True,
        text=False,
        check=False,
        cwd=str(path.parent),
    )
    if proc.returncode != 0 or not proc.stdout:
        return False
    for chunk in proc.stdout.split(b"\0"):
        if not chunk or b"=" not in chunk:
            continue
        key, value = chunk.split(b"=", 1)
        os.environ[key.decode("utf-8", errors="ignore")] = value.decode("utf-8", errors="ignore")
    os.environ["CONFINIA_ENV_READY"] = "1"
    return True


def _maybe_bootstrap_runtime_env(runtime_program_path: Path) -> None:
    if os.environ.get("CONFINIA_ENV_READY") == "1":
        return
    shared_env = resolve_home().shared_env_path
    if shared_env.exists() and _source_env_file(shared_env):
        return
    sibling_env = runtime_program_path.parent / "runtime.env"
    if sibling_env.exists() and _source_env_file(sibling_env):
        return
    for parent in (runtime_program_path.parent, *runtime_program_path.parents):
        env_script = parent / "scripts" / "confinia_env.sh"
        if not env_script.exists():
            continue
        if _source_env_file(env_script):
            return


def _materialize_directive(runtime_program_path: Path, text: str) -> str:
    program = load_program(runtime_program_path)
    runtime_dir = program.resolve_path("var/confinia/runtime_directives")
    runtime_dir.mkdir(parents=True, exist_ok=True)
    token = sha256_text(text)[:12]
    path = runtime_dir / f"directive_{int(time.time())}_{token}.md"
    write_text(path, text.rstrip() + "\n")
    return str(path)


def _resolve_directive_override(args: argparse.Namespace, *, runtime_program_path: Path) -> str | None:
    if getattr(args, "directive_file", None):
        return str(Path(args.directive_file).resolve())
    if getattr(args, "directive_text", None):
        return _materialize_directive(runtime_program_path, str(args.directive_text))
    raw = getattr(args, "directive", None)
    if raw is None:
        return None
    candidate = Path(str(raw)).expanduser()
    if candidate.exists():
        return str(candidate.resolve())
    return _materialize_directive(runtime_program_path, str(raw))


def _load_json_arg(raw: str | None) -> dict:
    if raw in (None, ""):
        return {}
    candidate = Path(str(raw)).expanduser()
    if candidate.exists():
        payload = load_json(candidate.resolve())
    else:
        payload = json.loads(str(raw))
    if not isinstance(payload, dict):
        raise RuntimeError("expected JSON object")
    return payload


def _default_sleeve_approval_class(status: str) -> str:
    normalized = str(status or "").strip().lower()
    if normalized == "approved":
        return "watch_only"
    if normalized == "shadow_active":
        return "shadow_supervision"
    if normalized == "paper_risk":
        return "paper_risk_supervision"
    if normalized == "active":
        return "active_supervision"
    if normalized == "retired":
        return "retired"
    return "watch_only"


def _render_sleeve_review_text(summary: dict, rows: list[dict]) -> str:
    counts = dict(summary.get("current_counts") or {})
    filtered_counts = dict(summary.get("filtered_counts") or {})
    promotion_states = ", ".join(str(item) for item in list(summary.get("promotion_states") or [])) or "-"
    lines = [
        "Alpha Lab Sleeve Review",
        "",
        (
            f"Current: promoted={int(counts.get('promoted', 0))} "
            f"challenger={int(counts.get('challenger', 0))} "
            f"shadow={int(counts.get('shadow', 0))} "
            f"research={int(counts.get('research', 0))} "
            f"retired={int(counts.get('retired', 0))}"
        ),
        (
            f"Filtered states: {promotion_states} "
            f"| matching={int(filtered_counts.get('total', 0))} "
            f"| latest_batch_promotions={int(summary.get('latest_batch_promotions') or 0)}"
        ),
        (
            f"Showing {int(summary.get('rows_returned') or len(rows))} "
            f"of {int(summary.get('rows_available') or len(rows))} matching rows"
        ),
        "",
    ]
    for row in rows:
        lines.extend(
            [
                f"- {row.get('sleeve_id')} [{row.get('promotion_state')}] book={row.get('deployment_status') or '-'} latest_batch={'yes' if row.get('latest_batch') else 'no'}",
                f"  candidate: {row.get('candidate_id') or '-'}",
                (
                    f"  expression: {row.get('indicator_type') or '-'} {row.get('timeframe') or '-'} "
                    f"{row.get('approach_side') or '-'} | {row.get('predicate_summary') or 'unconditional'}"
                ),
                (
                    f"  risk: hold={row.get('holding_hours') or '-'}h "
                    f"stop={row.get('stop_distance_pct') or '-'} "
                    f"support={row.get('support_ratio') or '-'}"
                ),
                (
                    f"  score: events={row.get('event_count') or '-'} exp={row.get('expectancy_bps') or '-'} "
                    f"recent={row.get('recent_expectancy_bps') or '-'} sig={row.get('significance_score') or '-'} "
                    f"tail10={row.get('tail_10_bps') or '-'} win={row.get('win_rate') or '-'} "
                    f"lift={row.get('edge_lift_bps') or '-'}"
                ),
                (
                    f"  approve: confinia sleeves set-stage --candidate-id {row.get('candidate_id')} "
                    f"--status approved --approved-by <name>"
                ),
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def _default_program_path() -> Path:
    return resolve_home().program_path.resolve()


def _default_data_sources_path() -> Path:
    return resolve_home().data_sources_path.resolve()


def _resolve_program_path(raw: str | None, *, require_exists: bool = True) -> Path:
    path = Path(str(raw)).expanduser().resolve() if raw not in (None, "") else _default_program_path()
    if require_exists and not path.exists():
        raise SystemExit(
            f"Confinia runtime config is missing at {path}. "
            f"Edit {resolve_home().program_path} and {resolve_home().data_sources_path}, then run `confinia doctor`."
        )
    return path


def _resolve_data_sources_path(raw: str | None, *, require_exists: bool = True) -> Path:
    path = Path(str(raw)).expanduser().resolve() if raw not in (None, "") else _default_data_sources_path()
    if require_exists and not path.exists():
        raise SystemExit(
            f"Confinia data-source config is missing at {path}. "
            f"Edit {resolve_home().program_path} and {resolve_home().data_sources_path}, then run `confinia doctor`."
        )
    return path


def _overview_text() -> str:
    home = resolve_home()
    lines = ["Confinia", ""]
    if not home.program_path.exists() or not home.data_sources_path.exists():
        lines.extend(
            [
                "Managed runtime is not configured yet.",
                "",
                f"Program config: {home.program_path}",
                f"Data sources:   {home.data_sources_path}",
                "",
                "Next:",
                "  1. Run `confinia onboard`",
                "  2. Authenticate the runtime profile if needed (for Codex: `codex login`)",
                "  3. Run `confinia doctor`",
                "  4. Run `confinia preflight`",
            ]
        )
        return "\n".join(lines)
    try:
        _maybe_bootstrap_runtime_env(home.program_path)
        program = load_program(home.program_path)
        doctor = doctor_snapshot(home.program_path)
        services = guardian_service_snapshot(program, include_queue=True)
        worker = research_worker_status(program, runtime_program_path=home.program_path)
        review_count = 0
        storage = Storage(state_db_path(program))
        try:
            review_count = len(storage.load_operator_review_queue(limit=8))
        finally:
            storage.close()
        runtime = runtime_health(program)
        live_runs = list(doctor.get("live_runs") or [])
    except Exception as exc:
        lines.extend(
            [
                "Runtime bootstrap is configured but not yet healthy.",
                "",
                f"Program config: {home.program_path}",
                f"Data sources:   {home.data_sources_path}",
                f"Error: {exc}",
                "",
                "Next:",
                "  1. Run `confinia doctor`",
                "  2. Review the reported issues",
            ]
        )
        return "\n".join(lines)

    service_rows = list(services.get("services", []) or [])
    service_ok = sum(1 for row in service_rows if row.get("ok"))
    service_total = len(service_rows)
    runtime_profiles = list(runtime.get("profiles", []) or [])
    runtime_ok = sum(1 for row in runtime_profiles if row.get("ok"))
    queue_counts = ((worker.get("queue") or {}).get("counts") or {})
    lines.extend(
        [
            f"Health: {'ok' if doctor.get('ok') else 'issues'}",
            f"Services: {service_ok}/{service_total} healthy",
            f"Runtime profiles: {runtime_ok}/{len(runtime_profiles)} ready",
            f"Pending review items: {review_count}",
            f"Research jobs: queued={queue_counts.get('queued', 0)} running={queue_counts.get('running', 0)}",
        ]
    )
    if live_runs:
        first_live = live_runs[0]
        lines.append(
            f"Active runs: {len(live_runs)} ({first_live.get('run_id')}:{first_live.get('current_role_name') or 'waiting'})"
        )
    if doctor.get("issues"):
        lines.extend(["", "Open issues:"])
        for item in list(doctor.get("issues", []))[:6]:
            lines.append(f"  - {item}")
    elif doctor.get("notes"):
        lines.extend(["", "Notes:"])
        for item in list(doctor.get("notes", []))[:4]:
            lines.append(f"  - {item}")
    lines.extend(
        [
            "",
            "Next:",
            "  confinia doctor",
            "  confinia services status --format tsv",
            "  confinia review --format text",
            "  confinia control --open",
        ]
    )
    if live_runs:
        lines.append(f"  confinia run status --run-id {first_live.get('run_id')}")
    return "\n".join(lines)


def _render_run_status_text(payload: dict, *, heading: str | None = None) -> str:
    def render_summary(value: object) -> str:
        text = str(value or "").strip()
        if not text:
            return "-"
        if text.startswith("{") and text.endswith("}"):
            try:
                summary_payload = json.loads(text)
            except json.JSONDecodeError:
                return text
            if isinstance(summary_payload, dict):
                reasons = summary_payload.get("reasons") or []
                reasons_text = ", ".join(str(item) for item in reasons[:4]) if isinstance(reasons, list) else str(reasons)
                parts = []
                if summary_payload.get("classification"):
                    parts.append(f"classification={summary_payload['classification']}")
                if reasons_text:
                    parts.append(f"reasons={reasons_text}")
                if summary_payload.get("recommended_sleep_seconds") is not None:
                    parts.append(f"recommended_sleep_seconds={summary_payload['recommended_sleep_seconds']}")
                if summary_payload.get("due_cases") is not None:
                    parts.append(f"due_cases={summary_payload['due_cases']}")
                if parts:
                    return " | ".join(parts)
        return text

    artifacts = dict(payload.get("artifacts") or {})
    lines = [heading or f"Run {payload.get('run_id')}"]
    lines.extend(
        [
            f"status: {payload.get('status') or '-'}",
            f"run_dir: {payload.get('run_dir') or '-'}",
            f"mandate_key: {payload.get('mandate_key') or '-'}",
            f"chief_decision: {payload.get('chief_decision') or '-'}",
            f"started_at_utc: {payload.get('started_at_utc') or '-'}",
            f"completed_at_utc: {payload.get('completed_at_utc') or '-'}",
        ]
    )
    if payload.get("summary"):
        lines.append(f"summary: {render_summary(payload['summary'])}")
    if payload.get("current_role_name"):
        lines.append(
            "current_role: "
            f"{payload.get('current_role_name')} "
            f"(artifact={payload.get('current_role_artifact_stem') or '-'} "
            f"heartbeat={payload.get('current_role_heartbeat_at_utc') or '-'})"
        )
    latest_event = payload.get("latest_event") or {}
    if latest_event:
        lines.append(
            "latest_event: "
            f"{latest_event.get('event_type') or '-'} "
            f"at {latest_event.get('created_at_utc') or '-'}"
        )
    lines.extend(
        [
            f"brief_md: {artifacts.get('brief_md_path') or '-'}",
            f"process_report_md: {artifacts.get('process_report_md_path') or '-'}",
            f"process_report_json: {artifacts.get('process_report_json_path') or '-'}",
            f"chief_json: {artifacts.get('chief_json_path') or '-'}",
            f"mandate_evaluation_json: {artifacts.get('mandate_evaluation_json_path') or '-'}",
            f"run_manifest_json: {artifacts.get('run_manifest_json_path') or '-'}",
            f"primary_case_report_md: {payload.get('primary_case_report_path') or '-'}",
        ]
    )
    return "\n".join(lines)


def _render_run_roles_text(payload: dict) -> str:
    lines = [f"Run Roles | {payload.get('run_id')}"]
    lines.extend(
        [
            f"status: {payload.get('status') or '-'}",
            f"mandate_key: {payload.get('mandate_key') or '-'}",
            f"started_at_utc: {payload.get('started_at_utc') or '-'}",
            f"current_role: {payload.get('current_role_name') or '-'}",
            f"live_roles: {int(payload.get('live_role_count') or 0)}",
            (
                f"executed_roles: {int(payload.get('returned_role_count') or 0)}"
                f"/{int(payload.get('executed_role_count') or 0)} shown"
            ),
            f"unique_roles: {', '.join(str(item) for item in list(payload.get('unique_role_names') or [])) or '-'}",
        ]
    )
    live_roles = list(payload.get("live_roles") or [])
    if live_roles:
        lines.extend(["", "Live:"])
        for row in live_roles:
            lines.append(
                "- "
                f"{row.get('role_name') or '-'} "
                f"pid={row.get('pid') or '-'} "
                f"heartbeat={row.get('heartbeat_at_utc') or '-'} "
                f"artifact={row.get('artifact_stem') or '-'}"
            )
    executed_roles = list(payload.get("executed_roles") or [])
    if executed_roles:
        lines.extend(["", "Executed:"])
        for row in executed_roles:
            lines.append(
                "- "
                f"{row.get('role_name') or '-'} "
                f"case={row.get('case_key') or '-'} "
                f"created={row.get('created_at_utc') or '-'} "
                f"model={row.get('model') or '-'} "
                f"reasoning={row.get('reasoning_effort') or '-'} "
                f"duration={round(float(row.get('duration_sec') or 0.0), 3)}s "
                f"cmds={row.get('command_count') or 0} "
                f"web={row.get('web_search_count') or 0} "
                f"artifact={row.get('artifact_stem') or '-'}"
            )
    return "\n".join(lines)


def _review_route(row: dict) -> dict:
    payload = dict(row.get("payload") or {})
    queue_kind = str(row.get("queue_kind") or "").strip()
    event_type = str(row.get("event_type") or "").strip()
    review_kind = str(
        payload.get("operator_review_kind")
        or payload.get("review_kind")
        or event_type
        or ""
    ).strip()
    if queue_kind == "indicator_request" or review_kind == "indicator_request_approval" or payload.get("request_key"):
        return {
            "kind": "indicator_request_approval",
            "request_key": payload.get("request_key"),
            "label_namespace": payload.get("label_namespace"),
            "target_repo": payload.get("target_repo"),
        }
    if review_kind == "alpha_lab_promotion_review":
        candidate_ids = [
            str(item).strip()
            for item in list(payload.get("candidate_ids") or [])
            if str(item).strip()
        ]
        return {
            "kind": "alpha_lab_promotion_review",
            "research_key": payload.get("research_key"),
            "promotion_count": payload.get("promotion_count"),
            "candidate_ids": candidate_ids,
        }
    if payload.get("sleeve_id"):
        return {
            "kind": "deployment_sleeve_stage",
            "sleeve_id": payload.get("sleeve_id"),
            "candidate_id": payload.get("candidate_id"),
        }
    if review_kind == "policy_adjustment_review":
        return {
            "kind": "policy_adjustment_review",
            "candidate_key": payload.get("candidate_key"),
            "artifact_path": payload.get("artifact_path"),
        }
    if event_type == "action_proposed":
        return {
            "kind": "action_proposal",
            "hypothesis_key": payload.get("hypothesis_key"),
            "run_id": row.get("run_id"),
            "case_key": row.get("case_key"),
        }
    if event_type in {"cycle_failed", "guardian_restart_failed"}:
        return {
            "kind": "runtime_issue",
            "run_id": row.get("run_id"),
            "case_key": row.get("case_key"),
        }
    return {
        "kind": "inspect",
        "run_id": row.get("run_id"),
        "case_key": row.get("case_key"),
    }


def _alpha_lab_review_progress(storage: Storage, row: dict) -> dict:
    payload = dict(row.get("payload") or {})
    candidate_ids = [
        str(item).strip()
        for item in list(payload.get("candidate_ids") or [])
        if str(item).strip()
    ]
    sleeves_by_candidate = storage.load_deployment_sleeves_by_candidate_ids(candidate_ids)
    approved_candidate_ids: list[str] = []
    approved_sleeves: list[dict] = []
    pending_candidate_ids: list[str] = []
    for candidate_id in candidate_ids:
        sleeve = dict(sleeves_by_candidate.get(candidate_id) or {})
        if sleeve and str(sleeve.get("status") or "").strip():
            approved_candidate_ids.append(candidate_id)
            approved_sleeves.append(sleeve)
        else:
            pending_candidate_ids.append(candidate_id)
    return {
        "total_count": len(candidate_ids),
        "approved_count": len(approved_candidate_ids),
        "remaining_count": len(pending_candidate_ids),
        "fully_approved": bool(candidate_ids) and not pending_candidate_ids,
        "approved_candidate_ids": approved_candidate_ids,
        "pending_candidate_ids": pending_candidate_ids,
        "next_candidate_id": pending_candidate_ids[0] if pending_candidate_ids else None,
        "approved_sleeves": approved_sleeves,
    }


def _review_command_hints(row: dict) -> list[str]:
    queue_key = str(row.get("queue_key") or row.get("review_key") or row.get("event_key") or "").strip()
    route = dict(row.get("action_route") or _review_route(row) or {})
    if str(route.get("kind") or "") == "alpha_lab_promotion_review" and "approval_progress" not in route:
        progress = dict(row.get("approval_progress") or {})
        if progress:
            route["approval_progress"] = progress
    kind = str(route.get("kind") or "").strip()
    if kind == "indicator_request_approval":
        return [
            f"confinia review show --queue-key {queue_key}",
            f"confinia review act --queue-key {queue_key} --approved-by <name>",
        ]
    if kind == "alpha_lab_promotion_review":
        commands = [
            f"confinia review show --queue-key {queue_key}",
            "confinia sleeves review --pending-only --latest-batch-only --format text",
            "confinia sleeves review --pending-only --promotion-state promoted --limit 0 --format text",
        ]
        next_candidate_id = str((route.get("approval_progress") or {}).get("next_candidate_id") or "").strip()
        candidate_ids = [str(item).strip() for item in list(route.get("candidate_ids") or []) if str(item).strip()]
        if next_candidate_id:
            commands.append(
                f"confinia review act --queue-key {queue_key} --candidate-id {next_candidate_id} --status approved --approved-by <name>"
            )
        elif candidate_ids:
            commands.append("# all candidate_ids in this batch already have deployment sleeve entries")
        return commands
    if kind == "deployment_sleeve_stage":
        sleeve_id = route.get("sleeve_id") or "<sleeve_id>"
        return [
            f"confinia review show --queue-key {queue_key}",
            f"confinia review act --queue-key {queue_key} --status approved --approved-by <name>",
            f"confinia sleeves set-stage --sleeve-id {sleeve_id} --status approved --approved-by <name>",
        ]
    if kind == "policy_adjustment_review":
        commands = [f"confinia review show --queue-key {queue_key}"]
        if route.get("artifact_path"):
            commands.append(f"inspect {route['artifact_path']}")
        return commands
    if kind == "action_proposal":
        commands: list[str] = [f"confinia review show --queue-key {queue_key}"]
        if route.get("run_id"):
            commands.append(f"confinia run status --run-id {route['run_id']}")
        commands.extend(["confinia sleeves list --format text", "confinia control --open"])
        return commands
    if kind == "runtime_issue":
        commands = ["confinia doctor", "confinia services status --format tsv"]
        if route.get("run_id"):
            commands.append(f"confinia run status --run-id {route['run_id']}")
        return commands
    commands = [f"confinia review show --queue-key {queue_key}"]
    if row.get("run_id"):
        commands.append(f"confinia run status --run-id {row['run_id']}")
    commands.append("confinia control --open")
    return commands


def _enrich_review_row(storage: Storage, row: dict) -> dict:
    enriched = dict(row)
    route = _review_route(row)
    if str(route.get("kind") or "") == "alpha_lab_promotion_review":
        progress = _alpha_lab_review_progress(storage, row)
        route = {**route, "approval_progress": progress}
        enriched["approval_progress"] = progress
    enriched["action_route"] = route
    enriched["recommended_commands"] = _review_command_hints(enriched)
    return enriched


def _lookup_review_row(storage: Storage, *, queue_key: str, limit: int = 256) -> dict:
    normalized_key = str(queue_key or "").strip()
    if not normalized_key:
        raise RuntimeError("queue_key is required")
    for row in storage.load_operator_review_queue(limit=max(limit, 1)):
        if str(row.get("queue_key") or "").strip() == normalized_key:
            return _enrich_review_row(storage, row)
    raise RuntimeError(f"unknown review queue item: {normalized_key}")


def _render_review_row_text(row: dict, *, detailed: bool = False) -> str:
    enriched = dict(row)
    route = enriched.get("action_route") or {}
    commands = list(enriched.get("recommended_commands") or [])
    lines = [
        f"[{enriched.get('severity') or 'normal'}] {enriched.get('title')}",
        (
            "  "
            f"key={enriched.get('queue_key') or '-'} "
            f"kind={enriched.get('queue_kind') or '-'} "
            f"event={enriched.get('event_type') or '-'} "
            f"route={route.get('kind') or '-'} "
            f"created={enriched.get('created_at_utc') or enriched.get('updated_at_utc') or '-'}"
        ),
    ]
    if enriched.get("run_id") or enriched.get("case_key"):
        lines.append(
            "  "
            f"run={enriched.get('run_id') or '-'} "
            f"case={enriched.get('case_key') or '-'}"
        )
    progress = dict(enriched.get("approval_progress") or {})
    if progress:
        lines.append(
            "  "
            f"approved={progress.get('approved_count', 0)}/{progress.get('total_count', 0)} "
            f"remaining={progress.get('remaining_count', 0)} "
            f"next_candidate={progress.get('next_candidate_id') or '-'}"
        )
    if enriched.get("body_markdown"):
        lines.append(f"  {str(enriched['body_markdown']).replace(chr(10), ' ')}")
    if detailed:
        lines.append("  payload:")
        payload_text = json.dumps(enriched.get("payload") or {}, indent=2, sort_keys=True).splitlines()
        lines.extend(f"    {line}" for line in payload_text)
        if route:
            lines.append("  action_route:")
            route_text = json.dumps(route, indent=2, sort_keys=True).splitlines()
            lines.extend(f"    {line}" for line in route_text)
    if commands:
        lines.append("  next:")
        lines.extend(f"    {command}" for command in commands)
    return "\n".join(lines)


def _review_action_payload(
    *,
    storage: Storage,
    row: dict,
    route: dict,
    deployment_sleeve: dict,
) -> dict:
    payload: dict = {
        "queue_key": row.get("queue_key"),
        "action_route": route,
        "deployment_sleeve": deployment_sleeve,
        "result": {
            "action": "approved",
            "message": (
                "Approved candidate "
                f"{deployment_sleeve.get('candidate_id') or '-'} "
                f"into deployment sleeve {deployment_sleeve.get('sleeve_id') or '-'}."
            ),
        },
    }
    if str(route.get("kind") or "") == "alpha_lab_promotion_review":
        progress = _alpha_lab_review_progress(storage, row)
        payload["approval_progress"] = progress
        result = dict(payload["result"])
        result.update(
            {
                "approved_count": progress.get("approved_count", 0),
                "total_count": progress.get("total_count", 0),
                "remaining_count": progress.get("remaining_count", 0),
                "next_candidate_id": progress.get("next_candidate_id"),
                "fully_approved": progress.get("fully_approved", False),
            }
        )
        if progress.get("remaining_count", 0):
            result["message"] += (
                f" Batch progress: {progress.get('approved_count', 0)}/{progress.get('total_count', 0)} "
                f"approved; next candidate {progress.get('next_candidate_id') or '-'}."
            )
        else:
            result["message"] += (
                f" Batch complete: {progress.get('approved_count', 0)}/{progress.get('total_count', 0)} approved."
            )
        payload["result"] = result
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="confinia")
    sub = parser.add_subparsers(
        dest="cmd",
        required=False,
        metavar="{" + ",".join(_PUBLIC_TOP_LEVEL_COMMANDS) + "}",
    )

    onboard = sub.add_parser("onboard", help="Guided runtime onboarding")
    onboard.add_argument("--program", help="Program config path to create or update")
    onboard.add_argument("--data-sources", help="Data-source config path to create or update")
    onboard.add_argument("--runtime-root", help="Runtime root to seed and target")
    onboard.add_argument("--flow", choices=["quickstart", "advanced"], help="Skip the setup-mode prompt")
    onboard.add_argument("--json", action="store_true", help="Print the onboarding summary as JSON")

    pre = sub.add_parser("preflight")
    pre.add_argument("--program")
    pre.add_argument("--data-sources")

    run = sub.add_parser("run")
    run_sub = run.add_subparsers(dest="run_cmd", required=True)

    cyc = run_sub.add_parser("cycle")
    cyc.add_argument("--program")
    cyc.add_argument("--data-sources")
    cyc.add_argument("--directive")
    cyc.add_argument("--directive-file")
    cyc.add_argument("--directive-text")
    cyc.add_argument("--run-id-prefix", default="cycle")
    cyc.add_argument("--force", action="store_true")

    mandate = run_sub.add_parser("mandate")
    mandate.add_argument("--runtime")
    mandate.add_argument("--data-sources")
    mandate.add_argument("--program-md")
    mandate.add_argument("--directive")
    mandate.add_argument("--directive-file")
    mandate.add_argument("--directive-text")
    mandate.add_argument("--run-id-prefix", default="mandate")
    mandate.add_argument("--force", action="store_true")
    mandate.add_argument("--requested-by")

    resume = run_sub.add_parser("resume-mandate")
    resume.add_argument("--runtime")
    resume.add_argument("--data-sources")
    resume.add_argument("--mandate-key", required=True)
    resume.add_argument("--directive")
    resume.add_argument("--directive-file")
    resume.add_argument("--directive-text")
    resume.add_argument("--run-id-prefix", default="mandate")
    resume.add_argument("--force", action="store_true")

    list_cmd = run_sub.add_parser("list-mandates")
    list_cmd.add_argument("--runtime")
    list_cmd.add_argument("--status", action="append")
    list_cmd.add_argument("--limit", type=int, default=20)

    batch = run_sub.add_parser("batch-mandates")
    batch.add_argument("--runtime")
    batch.add_argument("--data-sources")
    batch.add_argument("--input", required=True)
    batch.add_argument("--output", required=True)
    batch.add_argument("--limit", type=int)
    batch.add_argument("--no-resume", action="store_true")

    status_cmd = run_sub.add_parser("status")
    status_cmd.add_argument("--runtime")
    status_cmd.add_argument("--run-id", required=True)
    status_cmd.add_argument("--format", choices=["json", "text"], default="text")

    roles_cmd = run_sub.add_parser("roles")
    roles_cmd.add_argument("--runtime")
    roles_cmd.add_argument("--run-id", required=True)
    roles_cmd.add_argument("--limit", type=int, default=32)
    roles_cmd.add_argument("--format", choices=["json", "text"], default="text")

    dae = run_sub.add_parser("daemon")
    dae.add_argument("--program")
    dae.add_argument("--data-sources")
    dae.add_argument("--directive")
    dae.add_argument("--directive-file")
    dae.add_argument("--directive-text")
    dae.add_argument("--run-id-prefix", default="daemon")
    dae.add_argument("--max-cycles", type=int)
    dae.add_argument("--max-runtime-seconds", type=int)
    dae.add_argument("--force", action="store_true")

    frontier = run_sub.add_parser("frontier")
    frontier.add_argument("--program")
    frontier.add_argument("--source-run-id")
    frontier.add_argument("--run-id-prefix", default="frontier")
    frontier.add_argument("--max-cycles", type=int)
    frontier.add_argument("--max-runtime-seconds", type=int)
    frontier.add_argument("--daemon", action="store_true")
    frontier.add_argument("--force", action="store_true")

    services = sub.add_parser("services")
    services.add_argument("action", nargs="?", choices=["status", "install", "start", "stop", "restart", "uninstall"], default="status")
    services.add_argument("names", nargs="*")
    services.add_argument("--program")
    services.add_argument("--data-sources")
    services.add_argument("--format", choices=["json", "tsv"], default="json")

    doctor = sub.add_parser("doctor")
    doctor.add_argument("--program")
    doctor.add_argument("--format", choices=["json", "tsv"], default="json")

    update = sub.add_parser("update")

    profiles = sub.add_parser("profiles")
    profiles_sub = profiles.add_subparsers(dest="profiles_cmd", required=True)

    profiles_list = profiles_sub.add_parser("list")
    profiles_list.add_argument("--format", choices=["json", "text"], default="text")

    profiles_init = profiles_sub.add_parser("init")
    profiles_init.add_argument("--name", choices=["demo", "local", "reference_live"], required=True)
    profiles_init.add_argument("--program")
    profiles_init.add_argument("--data-sources")
    profiles_init.add_argument("--alpha-lab-config")
    profiles_init.add_argument("--runtime-root")

    models = sub.add_parser("models")
    models.add_argument("--program")
    models.add_argument("--format", choices=["json", "tsv", "text"], default="text")

    review = sub.add_parser("review")
    review.add_argument("--program")
    review.add_argument("--limit", type=int, default=24)
    review.add_argument("--format", choices=["json", "tsv", "text"], default="text")
    review_sub = review.add_subparsers(dest="review_cmd", required=False)

    review_show = review_sub.add_parser("show")
    review_show.add_argument("--program")
    review_show.add_argument("--queue-key", required=True)
    review_show.add_argument("--format", choices=["json", "text"], default="text")

    review_act = review_sub.add_parser("act")
    review_act.add_argument("--program")
    review_act.add_argument("--queue-key", required=True)
    review_act.add_argument("--approved-by")
    review_act.add_argument("--scope-json")
    review_act.add_argument("--notes")
    review_act.add_argument("--status", choices=["approved", "shadow_active", "paper_risk", "active", "retired"])
    review_act.add_argument("--approval-class")
    review_act.add_argument("--owner-role")
    review_act.add_argument("--candidate-id")
    review_act.add_argument("--weight-envelope-json")
    review_act.add_argument("--activation-policy-json")

    control = sub.add_parser("control")
    control.add_argument("--program")
    control.add_argument("--open", dest="open_browser", action="store_true")
    control.add_argument("--no-open", dest="open_browser", action="store_false")
    control.set_defaults(open_browser=None)

    context = sub.add_parser("context")
    context_sub = context.add_subparsers(dest="context_cmd", required=True)
    context_search = context_sub.add_parser("search")
    context_search.add_argument("--program")
    context_search.add_argument("--query", required=True)
    context_search.add_argument("--scope-kind")
    context_search.add_argument("--scope-key")
    context_search.add_argument("--kind", action="append")
    context_search.add_argument("--anchor-node-key")
    context_search.add_argument("--relation-type", action="append")
    context_search.add_argument("--include-families", action="store_true")
    context_search.add_argument("--limit", type=int, default=12)
    context_search.add_argument("--format", choices=["json", "tsv", "text"], default="text")
    context_search.add_argument("--output")

    jobs = sub.add_parser("jobs")
    jobs_sub = jobs.add_subparsers(dest="jobs_cmd", required=True)
    research_status = jobs_sub.add_parser("list")
    research_status.add_argument("--program")
    research_status.add_argument("--status", action="append")
    research_status.add_argument("--limit", type=int, default=20)
    research_status.add_argument("--job-key")
    research_status.add_argument("--tail-chars", type=int, default=800)
    research_status.add_argument("--format", choices=["json", "tsv", "text"], default="json")
    research_status.add_argument("--watch", action="store_true")
    research_status.add_argument("--refresh-sec", type=float, default=3.0)
    research_status.add_argument("--max-refresh", type=int)
    research_status.add_argument("--output")

    cancel_job = jobs_sub.add_parser("cancel")
    cancel_job.add_argument("--program")
    cancel_job.add_argument("--job-key", required=True)
    cancel_job.add_argument("--reason", default="Cancelled by operator.")

    indicators = sub.add_parser("indicators")
    indicators_sub = indicators.add_subparsers(dest="indicators_cmd", required=True)
    req = indicators_sub.add_parser("list")
    req.add_argument("--program")
    req.add_argument("--status", action="append")
    req.add_argument("--limit", type=int, default=20)

    approve = indicators_sub.add_parser("approve")
    approve.add_argument("--program")
    approve.add_argument("--request-key", required=True)
    approve.add_argument("--approved-by", required=True)
    approve.add_argument("--scope-json", required=True)
    approve.add_argument("--notes")

    sleeves = sub.add_parser("sleeves")
    sleeves_sub = sleeves.add_subparsers(dest="sleeves_cmd", required=True)
    sleeve_book = sleeves_sub.add_parser("list")
    sleeve_book.add_argument("--program")
    sleeve_book.add_argument("--status", action="append")
    sleeve_book.add_argument("--limit", type=int, default=20)
    sleeve_book.add_argument("--format", choices=["json", "tsv", "text"], default="text")
    sleeve_book.add_argument("--output")

    sleeve_review = sleeves_sub.add_parser("review")
    sleeve_review.add_argument("--program")
    sleeve_review.add_argument("--promotion-state", action="append", choices=["promoted", "challenger", "shadow", "research", "retired"])
    sleeve_review.add_argument("--book-status", action="append")
    sleeve_review.add_argument("--latest-batch-only", action="store_true")
    sleeve_review.add_argument("--pending-only", action="store_true")
    sleeve_review.add_argument("--limit", type=int, default=50)
    sleeve_review.add_argument("--format", choices=["json", "tsv", "text"], default="text")
    sleeve_review.add_argument("--output")

    set_sleeve = sleeves_sub.add_parser("set-stage")
    set_sleeve.add_argument("--program")
    set_sleeve.add_argument("--sleeve-id")
    set_sleeve.add_argument("--candidate-id")
    set_sleeve.add_argument("--status", required=True, choices=["approved", "shadow_active", "paper_risk", "active", "retired"])
    set_sleeve.add_argument("--approved-by", required=True)
    set_sleeve.add_argument("--approval-class")
    set_sleeve.add_argument("--owner-role")
    set_sleeve.add_argument("--notes")
    set_sleeve.add_argument("--weight-envelope-json")
    set_sleeve.add_argument("--activation-policy-json")
    set_sleeve.add_argument("--source-run-id")
    set_sleeve.add_argument("--source-case-key")
    set_sleeve.add_argument("--source-hypothesis-key")

    scorecard = sub.add_parser("scorecard")
    scorecard.add_argument("--program")
    scorecard.add_argument("--role", required=True)
    scorecard.add_argument("--limit", type=int, default=128)
    scorecard.add_argument("--request-kind")
    scorecard.add_argument("--case-key")
    scorecard.add_argument("--view", choices=["prompts", "executions"], default="prompts")
    scorecard.add_argument("--format", choices=["json", "tsv"], default="json")
    scorecard.add_argument("--output")

    pub = sub.add_parser("publish")
    pub.add_argument("--program")

    legacy_cycle = sub.add_parser("cycle", help=argparse.SUPPRESS)
    legacy_cycle.add_argument("--program", required=True)
    legacy_cycle.add_argument("--data-sources", required=True)
    legacy_cycle.add_argument("--directive")
    legacy_cycle.add_argument("--directive-file")
    legacy_cycle.add_argument("--directive-text")
    legacy_cycle.add_argument("--run-id-prefix", default="cycle")
    legacy_cycle.add_argument("--force", action="store_true")

    legacy_run_mandate = sub.add_parser("run-mandate", help=argparse.SUPPRESS)
    legacy_run_mandate.add_argument("--runtime", required=True)
    legacy_run_mandate.add_argument("--data-sources", required=True)
    legacy_run_mandate.add_argument("--program-md")
    legacy_run_mandate.add_argument("--directive")
    legacy_run_mandate.add_argument("--directive-file")
    legacy_run_mandate.add_argument("--directive-text")
    legacy_run_mandate.add_argument("--run-id-prefix", default="mandate")
    legacy_run_mandate.add_argument("--force", action="store_true")
    legacy_run_mandate.add_argument("--requested-by")

    legacy_resume = sub.add_parser("resume-mandate", help=argparse.SUPPRESS)
    legacy_resume.add_argument("--runtime", required=True)
    legacy_resume.add_argument("--data-sources", required=True)
    legacy_resume.add_argument("--mandate-key", required=True)
    legacy_resume.add_argument("--directive")
    legacy_resume.add_argument("--directive-file")
    legacy_resume.add_argument("--directive-text")
    legacy_resume.add_argument("--run-id-prefix", default="mandate")
    legacy_resume.add_argument("--force", action="store_true")

    legacy_list = sub.add_parser("list-mandates", help=argparse.SUPPRESS)
    legacy_list.add_argument("--runtime", required=True)
    legacy_list.add_argument("--status", action="append")
    legacy_list.add_argument("--limit", type=int, default=20)

    legacy_batch = sub.add_parser("batch-mandates", help=argparse.SUPPRESS)
    legacy_batch.add_argument("--runtime", required=True)
    legacy_batch.add_argument("--data-sources", required=True)
    legacy_batch.add_argument("--input", required=True)
    legacy_batch.add_argument("--output", required=True)
    legacy_batch.add_argument("--limit", type=int)
    legacy_batch.add_argument("--no-resume", action="store_true")

    legacy_frontier_cycle = sub.add_parser("frontier-cycle", help=argparse.SUPPRESS)
    legacy_frontier_cycle.add_argument("--program", required=True)
    legacy_frontier_cycle.add_argument("--data-sources")
    legacy_frontier_cycle.add_argument("--source-run-id")
    legacy_frontier_cycle.add_argument("--run-id-prefix", default="frontier")
    legacy_frontier_cycle.add_argument("--force", action="store_true")

    sub._choices_actions = [
        action
        for action in sub._choices_actions
        if getattr(action, "dest", None) not in _LEGACY_TOP_LEVEL_COMMANDS
    ]

    return parser


def _build_internal_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="confinia service-process")
    parser.add_argument("name", choices=["guardian", "notifier", "research-jobs", "frontier"])
    parser.add_argument("--program")
    parser.add_argument("--data-sources")
    parser.add_argument("--max-runtime-seconds", type=int)
    return parser


def _normalize_legacy_cli_args(args: argparse.Namespace) -> argparse.Namespace:
    if args.cmd == "cycle":
        return argparse.Namespace(
            cmd="run",
            run_cmd="cycle",
            program=args.program,
            data_sources=args.data_sources,
            directive=args.directive,
            directive_file=args.directive_file,
            directive_text=args.directive_text,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
            runtime=None,
        )
    if args.cmd == "run-mandate":
        return argparse.Namespace(
            cmd="run",
            run_cmd="mandate",
            runtime=args.runtime,
            data_sources=args.data_sources,
            program_md=args.program_md,
            directive=args.directive,
            directive_file=args.directive_file,
            directive_text=args.directive_text,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
            requested_by=args.requested_by,
        )
    if args.cmd == "resume-mandate":
        return argparse.Namespace(
            cmd="run",
            run_cmd="resume-mandate",
            runtime=args.runtime,
            data_sources=args.data_sources,
            mandate_key=args.mandate_key,
            directive=args.directive,
            directive_file=args.directive_file,
            directive_text=args.directive_text,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
        )
    if args.cmd == "list-mandates":
        return argparse.Namespace(
            cmd="run",
            run_cmd="list-mandates",
            runtime=args.runtime,
            status=args.status,
            limit=args.limit,
        )
    if args.cmd == "batch-mandates":
        return argparse.Namespace(
            cmd="run",
            run_cmd="batch-mandates",
            runtime=args.runtime,
            data_sources=args.data_sources,
            input=args.input,
            output=args.output,
            limit=args.limit,
            no_resume=args.no_resume,
        )
    if args.cmd == "frontier-cycle":
        return argparse.Namespace(
            cmd="run",
            run_cmd="frontier",
            program=args.program,
            data_sources=args.data_sources,
            source_run_id=args.source_run_id,
            run_id_prefix=args.run_id_prefix,
            max_cycles=None,
            max_runtime_seconds=None,
            daemon=False,
            force=args.force,
        )
    return args


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "service-process":
        internal_args = _build_internal_parser().parse_args(sys.argv[2:])
        program_path = _resolve_program_path(getattr(internal_args, "program", None))
        _maybe_bootstrap_runtime_env(program_path)
        if internal_args.name == "notifier":
            notifier_daemon(program_path, max_runtime_seconds=internal_args.max_runtime_seconds)
            return
        if internal_args.name == "guardian":
            guardian_daemon(program_path, max_runtime_seconds=internal_args.max_runtime_seconds)
            return
        if internal_args.name == "research-jobs":
            research_job_daemon(program_path, max_runtime_seconds=internal_args.max_runtime_seconds)
            return
        if internal_args.name == "frontier":
            data_sources_path = _resolve_data_sources_path(getattr(internal_args, "data_sources", None))
            frontier_daemon(
                program_path,
                data_sources_path=data_sources_path,
                run_id_prefix="frontier",
                max_runtime_seconds=internal_args.max_runtime_seconds,
            )
            return

    parser = build_parser()
    args = parser.parse_args()
    if args.cmd is None:
        print(_overview_text())
        return
    args = _normalize_legacy_cli_args(args)
    mandate_cmds = {"mandate", "resume-mandate", "list-mandates", "batch-mandates", "status", "roles"}

    if args.cmd == "update":
        payload = update_managed_install()
        print(json.dumps(payload, indent=2, sort_keys=True))
        return

    if args.cmd == "onboard":
        program_path = _resolve_program_path(getattr(args, "program", None), require_exists=False)
        data_sources_path = _resolve_data_sources_path(getattr(args, "data_sources", None), require_exists=False)
        try:
            payload = run_onboarding_wizard(
                program_path=program_path,
                data_sources_path=data_sources_path,
                runtime_root=Path(args.runtime_root).expanduser().resolve() if getattr(args, "runtime_root", None) else None,
                flow=getattr(args, "flow", None),
            )
        except OnboardingCancelledError as exc:
            raise SystemExit(str(exc))
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(render_onboarding_summary(payload))
        return

    if args.cmd == "profiles":
        if args.profiles_cmd == "list":
            payload = available_profiles()
            if args.format == "json":
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                for row in payload:
                    print(f"- {row['name']}: {row['summary']}")
            return
        home = resolve_home()
        runtime_root = Path(args.runtime_root).expanduser().resolve() if args.runtime_root else home.runtime_root.resolve()
        source_root = resolve_source_root()
        ensure_home_dirs(home)
        program_target = Path(args.program).expanduser().resolve() if args.program else home.program_path.resolve()
        data_sources_target = Path(args.data_sources).expanduser().resolve() if args.data_sources else home.data_sources_path.resolve()
        alpha_lab_target = Path(args.alpha_lab_config).expanduser().resolve() if args.alpha_lab_config else home.alpha_lab_config_path.resolve()
        seed_runtime_tree(
            runtime_root=runtime_root,
            alpha_lab_root=alpha_lab_target.parent.parent.resolve(),
            source_root=source_root,
            overwrite=False,
        )
        payload = materialize_profile(
            args.name,
            program_path=program_target,
            data_sources_path=data_sources_target,
            alpha_lab_config_path=alpha_lab_target,
            runtime_root=runtime_root,
            source_root=source_root,
        )
        _upsert_runtime_env(
            home.shared_env_path,
            {"ALPHA_LAB_RUNTIME_ROOT": str((alpha_lab_target.parent.parent / "service_runtime").resolve())},
        )
        print(json.dumps(payload, indent=2, sort_keys=True))
        return

    if args.cmd == "run" and args.run_cmd in mandate_cmds:
        program_path = _resolve_program_path(getattr(args, "runtime", None))
    else:
        program_path = _resolve_program_path(getattr(args, "program", None))
    data_sources_path = (
        _resolve_data_sources_path(getattr(args, "data_sources", None))
        if hasattr(args, "data_sources")
        else None
    )

    if args.cmd != "update":
        _maybe_bootstrap_runtime_env(program_path)
    directive_override = _resolve_directive_override(args, runtime_program_path=program_path)

    if args.cmd == "preflight":
        preflight(program_path, data_sources_path or _default_data_sources_path())
        return
    if args.cmd == "run" and args.run_cmd == "cycle":
        run_dir = run_mandate(
            runtime_program_path=program_path,
            data_sources_path=data_sources_path or _default_data_sources_path(),
            directive_override=directive_override,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
        )
        print(_render_run_status_text(load_run_status(runtime_program_path=program_path, run_id=run_dir.name), heading="Run completed"))
        return
    if args.cmd == "run" and args.run_cmd == "mandate":
        run_dir = run_mandate(
            runtime_program_path=program_path,
            data_sources_path=data_sources_path or _default_data_sources_path(),
            mandate_program_path=Path(args.program_md).resolve() if args.program_md else None,
            directive_override=directive_override,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
            requested_by=args.requested_by,
        )
        print(_render_run_status_text(load_run_status(runtime_program_path=program_path, run_id=run_dir.name), heading="Run completed"))
        return
    if args.cmd == "run" and args.run_cmd == "resume-mandate":
        run_dir = resume_mandate(
            runtime_program_path=program_path,
            data_sources_path=data_sources_path or _default_data_sources_path(),
            mandate_key=args.mandate_key,
            directive_override=directive_override,
            run_id_prefix=args.run_id_prefix,
            force=args.force,
        )
        print(_render_run_status_text(load_run_status(runtime_program_path=program_path, run_id=run_dir.name), heading="Run completed"))
        return
    if args.cmd == "run" and args.run_cmd == "list-mandates":
        payload = list_mandates(program_path, statuses=args.status, limit=args.limit)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    if args.cmd == "run" and args.run_cmd == "status":
        payload = load_run_status(runtime_program_path=program_path, run_id=args.run_id)
        if args.format == "json":
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(_render_run_status_text(payload))
        return

    if args.cmd == "run" and args.run_cmd == "roles":
        payload = load_run_roles(runtime_program_path=program_path, run_id=args.run_id, limit=args.limit)
        if args.format == "json":
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(_render_run_roles_text(payload))
        return
    if args.cmd == "run" and args.run_cmd == "batch-mandates":
        payload = run_mandate_batch(
            runtime_program_path=program_path,
            data_sources_path=data_sources_path or _default_data_sources_path(),
            input_path=Path(args.input).resolve(),
            output_path=Path(args.output).resolve(),
            limit=args.limit,
            resume=not args.no_resume,
        )
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    if args.cmd == "run" and args.run_cmd == "daemon":
        daemon(
            program_path,
            data_sources_path or _default_data_sources_path(),
            directive_override,
            args.run_id_prefix,
            max_cycles=args.max_cycles,
            force=args.force,
            max_runtime_seconds=args.max_runtime_seconds,
        )
        return
    if args.cmd == "run" and args.run_cmd == "frontier":
        if args.daemon:
            frontier_daemon(
                program_path,
                data_sources_path=data_sources_path,
                run_id_prefix=args.run_id_prefix,
                max_cycles=args.max_cycles,
                max_runtime_seconds=args.max_runtime_seconds,
            )
        else:
            run_dir = frontier_cycle(
                program_path,
                data_sources_path=data_sources_path,
                source_run_id=args.source_run_id,
                run_id_prefix=args.run_id_prefix,
                force=args.force,
            )
            if run_dir is not None:
                print(run_dir)
        return
    if args.cmd == "services":
        if args.action == "install":
            payload = install_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names)
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        if args.action == "start":
            payload = start_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names)
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        if args.action == "stop":
            payload = stop_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names)
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        if args.action == "restart":
            payload = {
                "stopped": stop_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names),
                "started": start_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names),
            }
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        if args.action == "uninstall":
            payload = uninstall_services(program_path, data_sources_path or _default_data_sources_path(), names=args.names)
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        program = load_program(program_path)
        payload = {
            "generated_at_utc": guardian_service_snapshot(program, include_queue=True).get("generated_at_utc"),
            "services": guardian_service_snapshot(program, include_queue=True).get("services", []),
            "research_worker": research_worker_status(program, runtime_program_path=program_path),
        }
        if args.format == "json":
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        rows = []
        for row in payload.get("services", []):
            runtime = row.get("service_runtime") or row.get("launchd") or {}
            rows.append(
                {
                    "kind": "service",
                    "name": row.get("name"),
                    "manager": runtime.get("manager") or row.get("manager"),
                    "ok": row.get("ok"),
                    "issue": row.get("issue"),
                    "loaded": runtime.get("loaded"),
                    "active": runtime.get("active"),
                    "pid": runtime.get("pid"),
                }
            )
        worker = payload.get("research_worker") or {}
        queue = worker.get("queue") or {}
        worker_runtime = ((worker.get("service") or {}).get("service_runtime") or (worker.get("service") or {}).get("launchd") or {})
        rows.append(
            {
                "kind": "research_worker",
                "name": "confinia_research_jobs",
                "manager": worker_runtime.get("manager") or (worker.get("service") or {}).get("manager"),
                "ok": worker.get("ready"),
                "issue": None if worker.get("ready") else "not_ready",
                "loaded": worker_runtime.get("loaded"),
                "active": worker_runtime.get("active"),
                "pid": worker_runtime.get("pid"),
                "queued": (queue.get("counts") or {}).get("queued"),
                "running": (queue.get("counts") or {}).get("running"),
            }
        )
        writer = csv.DictWriter(sys.stdout, fieldnames=sorted({key for row in rows for key in row.keys()}), dialect="excel-tab")
        writer.writeheader()
        writer.writerows(rows)
        return
    if args.cmd == "doctor":
        payload = doctor_snapshot(program_path)
        if args.format == "json":
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        rows = [{"issue": item} for item in payload.get("issues", [])] or [{"issue": "ok"}]
        writer = csv.DictWriter(sys.stdout, fieldnames=["issue"], dialect="excel-tab")
        writer.writeheader()
        writer.writerows(rows)
        return
    program = load_program(program_path)
    storage = Storage(state_db_path(program))
    try:
        if args.cmd == "models":
            policy = _load_toml(program.resolve_path(program.prompting["policy_path"]))
            rows = runtime_routing_rows(program, policy, list(program.role_prompt_map().keys()))
            payload = {
                "runtime_health": runtime_health(program),
                "routing": rows,
            }
            if args.format == "json":
                print(json.dumps(payload, indent=2, sort_keys=True))
                return
            if args.format == "tsv":
                writer = csv.DictWriter(
                    sys.stdout,
                    fieldnames=sorted({key for row in rows for key in row.keys()}),
                    dialect="excel-tab",
                )
                writer.writeheader()
                writer.writerows(rows)
                return
            lines = ["Runtime profiles:"]
            for row in payload["runtime_health"].get("profiles", []):
                lines.append(
                    f"- {row['profile_name']}: backend={row['backend']} mode={row['provider_mode']} model={row.get('model') or '-'} status={'ok' if row.get('ok') else row.get('issue')}"
                )
            lines.append("")
            lines.append("Role routing:")
            for row in rows:
                lines.append(
                    f"- {row['role_name']}: profile={row['profile_name']} model={row['model']} reasoning={row['reasoning_effort']} web={'yes' if row['web_search_enabled'] else 'no'}"
                )
            print("\n".join(lines))
            return
        if args.cmd == "review":
            if getattr(args, "review_cmd", None) == "show":
                row = _lookup_review_row(storage, queue_key=args.queue_key)
                if args.format == "json":
                    print(json.dumps(row, indent=2, sort_keys=True))
                else:
                    print(_render_review_row_text(row, detailed=True))
                return
            if getattr(args, "review_cmd", None) == "act":
                row = _lookup_review_row(storage, queue_key=args.queue_key)
                route = dict(row.get("action_route") or {})
                route_kind = str(route.get("kind") or "").strip()
                if route_kind == "indicator_request_approval":
                    if not args.approved_by:
                        raise RuntimeError("indicator approval requires --approved-by")
                    request_key = str(route.get("request_key") or "").strip()
                    request_row = storage.load_indicator_request(request_key)
                    if request_row is None:
                        raise RuntimeError(f"unknown indicator request: {request_key}")
                    raw_scope = load_json(Path(args.scope_json).resolve()) if args.scope_json else {}
                    normalized_scope = validate_indicator_approval(
                        request_row=request_row,
                        approval_scope=raw_scope,
                        program=program,
                    )
                    storage.approve_indicator_request(
                        request_key=request_key,
                        approved_by=args.approved_by,
                        approval_scope=normalized_scope,
                        operator_notes=args.notes,
                    )
                    print(
                        json.dumps(
                            {
                                "queue_key": row.get("queue_key"),
                                "action_route": route,
                                "indicator_request": storage.load_indicator_request(request_key),
                            },
                            indent=2,
                            sort_keys=True,
                        )
                    )
                    return
                if route_kind == "deployment_sleeve_stage":
                    if not args.approved_by:
                        raise RuntimeError("deployment sleeve approval requires --approved-by")
                    if not args.status:
                        raise RuntimeError("deployment sleeve approval requires --status")
                    sleeve_id = str(route.get("sleeve_id") or "").strip()
                    if not sleeve_id:
                        raise RuntimeError("queue item does not carry a sleeve_id")
                    entry = storage.upsert_deployment_sleeve(
                        sleeve_id=sleeve_id,
                        candidate_id=args.candidate_id or route.get("candidate_id"),
                        status=args.status,
                        approval_class=args.approval_class or _default_sleeve_approval_class(args.status),
                        approved_by=args.approved_by,
                        operator_notes=args.notes,
                        owner_role=args.owner_role,
                        weight_envelope=_load_json_arg(args.weight_envelope_json),
                        activation_policy=_load_json_arg(args.activation_policy_json),
                        source_run_id=row.get("run_id"),
                        source_case_key=row.get("case_key"),
                        source_hypothesis_key=(row.get("payload") or {}).get("hypothesis_key"),
                    )
                    print(
                        json.dumps(
                            _review_action_payload(
                                storage=storage,
                                row=row,
                                route=route,
                                deployment_sleeve=entry,
                            ),
                            indent=2,
                            sort_keys=True,
                        )
                    )
                    return
                if route_kind == "alpha_lab_promotion_review":
                    if not args.approved_by:
                        raise RuntimeError("alpha-lab sleeve approval requires --approved-by")
                    if not args.status:
                        raise RuntimeError("alpha-lab sleeve approval requires --status")
                    candidate_id = str(args.candidate_id or "").strip()
                    route_candidate_ids = [
                        str(item).strip()
                        for item in list(route.get("candidate_ids") or [])
                        if str(item).strip()
                    ]
                    if not candidate_id and len(route_candidate_ids) == 1:
                        candidate_id = route_candidate_ids[0]
                    if not candidate_id:
                        raise RuntimeError("alpha-lab promotion review requires --candidate-id")
                    resolved = resolve_current_alpha_lab_sleeve(program, candidate_id=candidate_id)
                    if resolved is None:
                        raise RuntimeError(f"no current alpha-lab sleeve found for candidate_id: {candidate_id}")
                    entry = storage.upsert_deployment_sleeve(
                        sleeve_id=str(resolved.get("sleeve_id") or "").strip(),
                        candidate_id=str(resolved.get("candidate_id") or candidate_id).strip() or None,
                        status=args.status,
                        approval_class=args.approval_class or _default_sleeve_approval_class(args.status),
                        approved_by=args.approved_by,
                        operator_notes=args.notes,
                        owner_role=args.owner_role,
                        weight_envelope=_load_json_arg(args.weight_envelope_json),
                        activation_policy=_load_json_arg(args.activation_policy_json),
                        source_run_id=row.get("run_id"),
                        source_case_key=row.get("case_key"),
                        source_hypothesis_key=(row.get("payload") or {}).get("hypothesis_key"),
                    )
                    print(
                        json.dumps(
                            _review_action_payload(
                                storage=storage,
                                row=row,
                                route=route,
                                deployment_sleeve=entry,
                            ),
                            indent=2,
                            sort_keys=True,
                        )
                    )
                    return
                raise RuntimeError(
                    "queue item is review-only; inspect it with "
                    f"`confinia review show --queue-key {row.get('queue_key')}` and use the suggested command."
                )
            rows = [_enrich_review_row(storage, row) for row in storage.load_operator_review_queue(limit=args.limit)]
            if args.format == "json":
                print(json.dumps(rows, indent=2, sort_keys=True))
                return
            if args.format == "tsv":
                fieldnames = sorted(
                    {key for row in rows for key in row.keys() if key not in {"payload", "action_route", "recommended_commands"}}
                    | {"payload_json", "action_route_json", "recommended_commands_json"}
                )
                writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, dialect="excel-tab")
                writer.writeheader()
                for row in rows:
                    flat = dict(row)
                    flat["payload_json"] = json.dumps(flat.pop("payload", {}), sort_keys=True)
                    flat["action_route_json"] = json.dumps(flat.pop("action_route", {}), sort_keys=True)
                    flat["recommended_commands_json"] = json.dumps(flat.pop("recommended_commands", []), sort_keys=True)
                    writer.writerow(flat)
                return
            if not rows:
                print("No operator review items.")
                return
            for row in rows:
                print(_render_review_row_text(row))
                print("")
            return
        if args.cmd == "control":
            manifest = publish_site(
                storage=storage,
                artifact_root=artifact_root(program),
                publishing_cfg=program.publishing,
                current_run_id=None,
                program=program,
                runtime_program_path=program_path,
            )
            control_index = manifest.get("control_index_path")
            control_cfg = (program.agent_runtime.get("control") or {}) if hasattr(program, "agent_runtime") else {}
            open_browser = args.open_browser if args.open_browser is not None else bool(control_cfg.get("open_browser", False))
            if control_index and open_browser:
                open_control_plane(Path(control_index))
            print(json.dumps({"control_index_path": control_index, "control_manifest_path": manifest.get("control_manifest_path")}, indent=2, sort_keys=True))
            return
        if args.cmd == "publish":
            manifest = publish_site(
                storage=storage,
                artifact_root=artifact_root(program),
                publishing_cfg=program.publishing,
                current_run_id=None,
                program=program,
                runtime_program_path=program_path,
            )
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return
        if args.cmd == "indicators" and args.indicators_cmd == "list":
            requests = storage.list_indicator_requests(statuses=args.status, limit=args.limit)
            print(json.dumps(requests, indent=2, sort_keys=True))
            return
        if args.cmd == "indicators" and args.indicators_cmd == "approve":
            scope = load_json(Path(args.scope_json).resolve())
            request_row = storage.load_indicator_request(args.request_key)
            if request_row is None:
                raise RuntimeError(f"unknown indicator request: {args.request_key}")
            normalized_scope = validate_indicator_approval(
                request_row=request_row,
                approval_scope=scope,
                program=program,
            )
            storage.approve_indicator_request(
                request_key=args.request_key,
                approved_by=args.approved_by,
                approval_scope=normalized_scope,
                operator_notes=args.notes,
            )
            print(json.dumps(storage.load_indicator_request(args.request_key), indent=2, sort_keys=True))
            return
        if args.cmd == "sleeves" and args.sleeves_cmd == "set-stage":
            sleeve_id = str(args.sleeve_id or "").strip()
            candidate_id = str(args.candidate_id or "").strip()
            if not sleeve_id:
                if not candidate_id:
                    raise RuntimeError("deployment sleeve approval requires --sleeve-id or --candidate-id")
                resolved = resolve_current_alpha_lab_sleeve(program, candidate_id=candidate_id)
                if resolved is None:
                    raise RuntimeError(f"no current alpha-lab sleeve found for candidate_id: {candidate_id}")
                sleeve_id = str(resolved.get("sleeve_id") or "").strip()
                candidate_id = str(resolved.get("candidate_id") or candidate_id).strip()
            if not sleeve_id:
                raise RuntimeError("could not resolve sleeve_id for deployment sleeve approval")
            entry = storage.upsert_deployment_sleeve(
                sleeve_id=sleeve_id,
                candidate_id=candidate_id or None,
                status=args.status,
                approval_class=args.approval_class or _default_sleeve_approval_class(args.status),
                approved_by=args.approved_by,
                operator_notes=args.notes,
                owner_role=args.owner_role,
                weight_envelope=_load_json_arg(args.weight_envelope_json),
                activation_policy=_load_json_arg(args.activation_policy_json),
                source_run_id=args.source_run_id,
                source_case_key=args.source_case_key,
                source_hypothesis_key=args.source_hypothesis_key,
            )
            print(json.dumps(entry, indent=2, sort_keys=True))
            return
        if args.cmd == "sleeves" and args.sleeves_cmd == "review":
            payload = load_current_alpha_lab_review_rows(
                program,
                promotion_states=args.promotion_state,
                latest_batch_only=args.latest_batch_only,
                limit=args.limit,
            )
            rows = list(payload.get("rows") or [])
            book_by_id = storage.load_deployment_sleeves_by_ids(
                [str(row.get("sleeve_id") or "").strip() for row in rows]
            )
            filtered_rows = []
            for row in rows:
                book = book_by_id.get(str(row.get("sleeve_id") or "").strip())
                deployment_status = None if book is None else str(book.get("status") or "").strip()
                if args.pending_only and book is not None:
                    continue
                if args.book_status:
                    allowed = {str(item).strip() for item in args.book_status if str(item).strip()}
                    if deployment_status not in allowed:
                        continue
                filtered_rows.append(
                    {
                        **row,
                        "deployment_status": deployment_status,
                        "approval_class": None if book is None else book.get("approval_class"),
                        "approved_by": None if book is None else book.get("approved_by"),
                        "approved_at_utc": None if book is None else book.get("approved_at_utc"),
                    }
                )
            summary = dict(payload.get("summary") or {})
            summary["rows_returned"] = len(filtered_rows)
            summary["rows_available_after_filters"] = len(filtered_rows)
            if args.format == "json":
                rendered = json.dumps({"summary": summary, "rows": filtered_rows}, indent=2, sort_keys=True)
                if args.output:
                    Path(args.output).write_text(rendered + "\n", encoding="utf-8")
                else:
                    print(rendered)
                return
            if args.format == "tsv":
                fieldnames = sorted({key for row in filtered_rows for key in row.keys()}) or ["sleeve_id"]
                if args.output:
                    handle = Path(args.output).open("w", encoding="utf-8", newline="")
                    close_handle = True
                else:
                    handle = sys.stdout
                    close_handle = False
                try:
                    writer = csv.DictWriter(handle, fieldnames=fieldnames, dialect="excel-tab")
                    writer.writeheader()
                    for row in filtered_rows:
                        writer.writerow(
                            {
                                key: (json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value)
                                for key, value in row.items()
                            }
                        )
                finally:
                    if close_handle:
                        handle.close()
                return
            rendered = _render_sleeve_review_text(summary, filtered_rows)
            if args.output:
                Path(args.output).write_text(rendered + "\n", encoding="utf-8")
            else:
                print(rendered)
            return
        if args.cmd == "sleeves" and args.sleeves_cmd == "list":
            rows = storage.list_deployment_sleeves(statuses=args.status, limit=args.limit)
            if args.format == "json":
                payload = json.dumps(rows, indent=2, sort_keys=True)
                if args.output:
                    Path(args.output).write_text(payload + "\n", encoding="utf-8")
                else:
                    print(payload)
                return
            if args.format == "tsv":
                fieldnames = sorted({key for row in rows for key in row.keys()}) or ["sleeve_id"]
                if args.output:
                    handle = Path(args.output).open("w", encoding="utf-8", newline="")
                    close_handle = True
                else:
                    handle = sys.stdout
                    close_handle = False
                try:
                    writer = csv.DictWriter(handle, fieldnames=fieldnames, dialect="excel-tab")
                    writer.writeheader()
                    for row in rows:
                        writer.writerow(
                            {
                                key: (json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value)
                                for key, value in row.items()
                            }
                        )
                finally:
                    if close_handle:
                        handle.close()
                return
            rendered_lines = ["Deployment Sleeve Book", ""]
            for row in rows:
                rendered_lines.extend(
                    [
                        f"- {row.get('sleeve_id')} [{row.get('status')}]",
                        f"  candidate: {row.get('candidate_id') or '-'} | class: {row.get('approval_class') or '-'} | approved_by: {row.get('approved_by') or '-'}",
                        f"  updated: {row.get('updated_at_utc') or '-'}",
                        f"  weight_envelope: {json.dumps(row.get('weight_envelope') or {}, sort_keys=True)}",
                        f"  activation_policy: {json.dumps(row.get('activation_policy') or {}, sort_keys=True)}",
                        f"  notes: {row.get('operator_notes') or '-'}",
                        "",
                    ]
                )
            rendered = "\n".join(rendered_lines).rstrip()
            if args.output:
                Path(args.output).write_text(rendered + "\n", encoding="utf-8")
            else:
                print(rendered)
            return
        if args.cmd == "jobs" and args.jobs_cmd == "list":
            lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
            refresh_count = 0
            while True:
                payload = research_job_runtime_payload(
                    storage,
                    lease_root=lease_root,
                    limit=args.limit,
                    statuses=args.status,
                    job_key=args.job_key,
                    tail_chars=args.tail_chars,
                )
                if args.format == "json":
                    rendered = json.dumps(payload, indent=2, sort_keys=True)
                    if args.output:
                        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
                    else:
                        print(rendered)
                elif args.format == "text":
                    rendered = render_research_job_operator_text(payload)
                    if args.output:
                        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
                    else:
                        print(rendered)
                else:
                    rows = payload.get("jobs", [])
                    flattened = []
                    for row in rows:
                        flat = dict(row)
                        lease = flat.pop("active_lease", None) or {}
                        for key, value in lease.items():
                            flat[f"lease_{key}"] = value
                        operator_view = flat.pop("operator_view", None) or {}
                        for key, value in operator_view.items():
                            flat[f"operator_{key}"] = value
                        flattened.append(flat)
                    fieldnames = sorted({key for row in flattened for key in row.keys()}) or ["job_key"]
                    if args.output:
                        handle = Path(args.output).open("w", encoding="utf-8", newline="")
                        close_handle = True
                    else:
                        handle = sys.stdout
                        close_handle = False
                    try:
                        writer = csv.DictWriter(handle, fieldnames=fieldnames, dialect="excel-tab")
                        writer.writeheader()
                        for row in flattened:
                            writer.writerow(
                                {
                                    key: (json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value)
                                    for key, value in row.items()
                                }
                            )
                    finally:
                        if close_handle:
                            handle.close()
                if not args.watch:
                    return
                refresh_count += 1
                if args.max_refresh is not None and refresh_count >= int(args.max_refresh):
                    return
                if args.job_key:
                    jobs = payload.get("jobs", [])
                    if not jobs:
                        return
                    job = jobs[0]
                    if str(job.get("status") or "") in {"completed", "failed", "cancelled"} and not job.get("active_lease"):
                        return
                time.sleep(max(0.5, float(args.refresh_sec)))
        if args.cmd == "jobs" and args.jobs_cmd == "cancel":
            lease_root = program.resolve_path(program.runtime.get("process_lease_dir", "var/confinia/process_leases"))
            payload = cancel_runtime_research_job(storage, lease_root=lease_root, job_key=args.job_key, summary=args.reason)
            print(json.dumps(payload, indent=2, sort_keys=True))
            return
        if args.cmd == "scorecard":
            scorecard = build_role_program_scorecard(
                storage,
                role_name=args.role,
                limit=args.limit,
                request_kind=args.request_kind,
                case_key=args.case_key,
            )
            if args.format == "json":
                payload = json.dumps(scorecard, indent=2, sort_keys=True)
                if args.output:
                    Path(args.output).write_text(payload + "\n", encoding="utf-8")
                else:
                    print(payload)
                return
            rows = scorecard_rows(scorecard, view=args.view)
            fieldnames = sorted({key for row in rows for key in row.keys()})
            if not fieldnames:
                fieldnames = ["role_name"]
                rows = [{"role_name": args.role}]
            if args.output:
                handle = Path(args.output).open("w", encoding="utf-8", newline="")
                close_handle = True
            else:
                handle = sys.stdout
                close_handle = False
            try:
                writer = csv.DictWriter(handle, fieldnames=fieldnames, dialect="excel-tab")
                writer.writeheader()
                for row in rows:
                    writer.writerow(
                        {
                            key: (
                                json.dumps(value, sort_keys=True)
                                if isinstance(value, (list, dict))
                                else value
                            )
                            for key, value in row.items()
                        }
                    )
            finally:
                if close_handle:
                    handle.close()
            return
        if args.cmd == "context" and args.context_cmd == "search":
            rows = storage.search_context_surface(
                query_text=args.query,
                scope_kind=args.scope_kind,
                scope_key=args.scope_key,
                kinds=args.kind,
                anchor_node_key=args.anchor_node_key,
                relation_types=args.relation_type,
                limit=args.limit,
                include_families=args.include_families,
            )
            if args.format == "json":
                payload = json.dumps(rows, indent=2, sort_keys=True)
                if args.output:
                    Path(args.output).write_text(payload + "\n", encoding="utf-8")
                else:
                    print(payload)
                return
            if args.format == "tsv":
                fieldnames = sorted({key for row in rows for key in row.keys()}) or ["node_key"]
                if args.output:
                    handle = Path(args.output).open("w", encoding="utf-8", newline="")
                    close_handle = True
                else:
                    handle = sys.stdout
                    close_handle = False
                try:
                    writer = csv.DictWriter(handle, fieldnames=fieldnames, dialect="excel-tab")
                    writer.writeheader()
                    for row in rows:
                        writer.writerow(
                            {
                                key: (json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value)
                                for key, value in row.items()
                            }
                        )
                finally:
                    if close_handle:
                        handle.close()
                return
            rendered_lines = [f"Context Search: {args.query}", ""]
            for row in rows:
                scope_bits = [str(row.get("scope_kind") or "-")]
                if row.get("scope_key"):
                    scope_bits.append(str(row.get("scope_key")))
                rendered_lines.extend(
                    [
                        f"- [{row.get('kind')}] {row.get('title')}",
                        f"  node: {row.get('node_key')}",
                        f"  scope: {'/'.join(scope_bits)}",
                        f"  status: {row.get('status') or '-'} | importance: {row.get('importance') or 0} | hotness: {row.get('hotness') or 0}",
                        f"  updated: {row.get('updated_at_utc') or '-'}",
                        f"  summary: {row.get('summary') or '-'}",
                    ]
                )
                if row.get("detail_artifact_path"):
                    rendered_lines.append(f"  detail: {row.get('detail_artifact_path')}")
                rendered_lines.append("")
            rendered = "\n".join(rendered_lines).rstrip()
            if args.output:
                Path(args.output).write_text(rendered + "\n", encoding="utf-8")
            else:
                print(rendered)
            return
    finally:
        storage.close()


if __name__ == "__main__":
    main()
