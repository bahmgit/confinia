from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List

from .mandates import run_mandate
from .util import ensure_dir, utc_timestamp, write_json


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        payload = json.loads(line)
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def _write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    rendered = "\n".join(json.dumps(row, sort_keys=True) for row in rows)
    path.write_text(rendered + ("\n" if rendered else ""), encoding="utf-8")


def run_mandate_batch(
    *,
    runtime_program_path: Path,
    data_sources_path: Path,
    input_path: Path,
    output_path: Path,
    limit: int | None = None,
    resume: bool = True,
) -> Dict[str, Any]:
    runtime_program_path = runtime_program_path.resolve()
    data_sources_path = data_sources_path.resolve()
    input_path = input_path.resolve()
    output_path = output_path.resolve()
    checkpoint_path = output_path.with_suffix(output_path.suffix + ".checkpoint.json")
    ensure_dir(output_path.parent)
    rows = _load_jsonl(input_path)
    if limit is not None and limit > 0:
        rows = rows[: int(limit)]

    completed_indices: set[int] = set()
    results: List[Dict[str, Any]] = []
    if resume and checkpoint_path.exists():
        try:
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            checkpoint = {}
        completed_indices = {int(item) for item in checkpoint.get("completed_indices", []) or []}
        stored_results = checkpoint.get("results", []) or []
        if isinstance(stored_results, list):
            results = [item for item in stored_results if isinstance(item, dict)]

    for index, row in enumerate(rows):
        if index in completed_indices:
            continue
        result: Dict[str, Any] = {
            "index": index,
            "label": row.get("label") or f"task_{index}",
            "started_at_utc": utc_timestamp(),
        }
        try:
            run_dir = run_mandate(
                runtime_program_path=runtime_program_path,
                data_sources_path=data_sources_path,
                mandate_program_path=Path(str(row["program_md"])).resolve() if row.get("program_md") else None,
                directive_override=str(row["directive"]) if row.get("directive") else None,
                run_id_prefix=str(row.get("run_id_prefix") or "batch"),
                force=bool(row.get("force", False)),
                requested_by=str(row.get("requested_by") or "batch_runner"),
            )
            result.update(
                {
                    "status": "completed",
                    "run_dir": str(run_dir),
                    "run_id": Path(run_dir).name,
                }
            )
        except Exception as exc:
            result.update(
                {
                    "status": "failed",
                    "error": str(exc),
                }
            )
        result["completed_at_utc"] = utc_timestamp()
        results.append(result)
        completed_indices.add(index)
        write_json(
            checkpoint_path,
            {
                "runtime_program_path": str(runtime_program_path),
                "data_sources_path": str(data_sources_path),
                "input_path": str(input_path),
                "updated_at_utc": utc_timestamp(),
                "completed_indices": sorted(completed_indices),
                "results": results,
            },
        )

    _write_jsonl(output_path, results)
    return {
        "input_path": str(input_path),
        "output_path": str(output_path),
        "checkpoint_path": str(checkpoint_path),
        "task_count": len(rows),
        "completed_count": sum(1 for item in results if item.get("status") == "completed"),
        "failed_count": sum(1 for item in results if item.get("status") == "failed"),
    }
