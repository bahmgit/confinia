from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

try:
    import tomllib  # type: ignore[attr-defined]
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

from .util import excerpt, sha256_text, stable_key


def _coerce_string_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if not isinstance(value, list):
        return []
    output: List[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            output.append(text)
    return output


def _coerce_routes(value: Any) -> Dict[str, List[str]]:
    if not isinstance(value, dict):
        return {}
    routes: Dict[str, List[str]] = {}
    for key, route in value.items():
        route_list = _coerce_string_list(route)
        if route_list:
            routes[str(key)] = route_list
    return routes


def _split_front_matter(text: str) -> tuple[Dict[str, Any], str]:
    stripped = text.lstrip()
    if not stripped.startswith("+++"):
        return {}, text.strip()
    lines = stripped.splitlines()
    if not lines or lines[0].strip() != "+++":
        return {}, text.strip()
    closing_idx = None
    for idx, line in enumerate(lines[1:], start=1):
        if line.strip() == "+++":
            closing_idx = idx
            break
    if closing_idx is None:
        return {}, text.strip()
    front_matter = "\n".join(lines[1:closing_idx]).strip()
    body = "\n".join(lines[closing_idx + 1 :]).strip()
    if not front_matter:
        return {}, body
    parsed = tomllib.loads(front_matter)
    if not isinstance(parsed, dict):
        return {}, body
    return parsed, body


@dataclass(frozen=True)
class MandateProgram:
    path: Path
    sha256: str
    raw: Dict[str, Any]
    body_markdown: str

    @property
    def program_kind(self) -> str:
        return str(self.raw.get("program_kind") or "decision_review").strip() or "decision_review"

    @property
    def title(self) -> str:
        title = str(self.raw.get("title") or "").strip()
        if title:
            return title
        return self.path.parent.name.replace("_", " ").title()

    @property
    def objective(self) -> str:
        value = str(self.raw.get("objective") or "").strip()
        if value:
            return value
        return excerpt(self.body_markdown, 240) or self.title

    @property
    def execution(self) -> Dict[str, Any]:
        value = self.raw.get("execution")
        return value if isinstance(value, dict) else {}

    @property
    def routes(self) -> Dict[str, List[str]]:
        return _coerce_routes(self.raw.get("routes"))

    @property
    def review_routes(self) -> Dict[str, List[str]]:
        return _coerce_routes(self.raw.get("review_routes"))

    @property
    def success(self) -> Dict[str, Any]:
        value = self.raw.get("success")
        return value if isinstance(value, dict) else {}

    @property
    def research_jobs(self) -> Dict[str, Any]:
        value = self.raw.get("research_jobs")
        return value if isinstance(value, dict) else {}

    @property
    def source_case_keys(self) -> List[str]:
        return _coerce_string_list(self.raw.get("source_case_keys"))

    @property
    def source_case_kinds(self) -> List[str]:
        return _coerce_string_list(self.raw.get("source_case_kinds"))

    @property
    def source_hypothesis_keys(self) -> List[str]:
        return _coerce_string_list(self.raw.get("source_hypothesis_keys"))

    @property
    def mandate_key(self) -> str:
        explicit = str(self.raw.get("mandate_key") or "").strip()
        if explicit:
            return explicit
        return stable_key(self.program_kind, self.title, max_slug_len=48)

    def execution_int(self, key: str, default: int) -> int:
        raw = self.execution.get(key, default)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return int(default)

    def execution_bool(self, key: str, default: bool) -> bool:
        raw = self.execution.get(key, default)
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(raw)

    def execution_str(self, key: str, default: str) -> str:
        raw = self.execution.get(key, default)
        text = str(raw).strip()
        return text or default

    def request_payload(self) -> Dict[str, Any]:
        return {
            "mandate_key": self.mandate_key,
            "program_path": str(self.path),
            "program_sha256": self.sha256,
            "program_kind": self.program_kind,
            "title": self.title,
            "objective": self.objective,
            "body_markdown": self.body_markdown,
            "execution": self.execution,
            "routes": self.routes,
            "review_routes": self.review_routes,
            "success": self.success,
            "research_jobs": self.research_jobs,
            "source_case_keys": self.source_case_keys,
            "source_case_kinds": self.source_case_kinds,
            "source_hypothesis_keys": self.source_hypothesis_keys,
        }


def load_mandate_program(path: Path) -> MandateProgram:
    resolved = path.resolve()
    text = resolved.read_text(encoding="utf-8")
    raw, body = _split_front_matter(text)
    return MandateProgram(
        path=resolved,
        sha256=sha256_text(text),
        raw=raw,
        body_markdown=body,
    )
