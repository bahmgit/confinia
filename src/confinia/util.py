from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_timestamp() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def run_id(prefix: str) -> str:
    return f"{prefix}_{utc_now().strftime('%Y%m%dT%H%M%SZ')}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def _normalize_scalar(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.isoformat() + "Z"
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    return value


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    return _normalize_scalar(value)


def canonical_json(value: object) -> str:
    return json.dumps(json_ready(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(json_ready(value), indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def hash_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def hash_bundle(paths: Iterable[Path], root: Path) -> str:
    pieces = []
    root = root.resolve()
    for path in sorted((p.resolve() for p in paths), key=lambda p: str(p)):
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        pieces.append(f"{rel}\n{hash_file(path)}")
    return sha256_text("\n\n".join(pieces))


def resolve_env(name: str, required: bool = True) -> str | None:
    value = os.environ.get(name, "").strip()
    if not value:
        if required:
            raise RuntimeError(f"required environment variable missing: {name}")
        return None
    return value


def _head_tail_clip(text: str, max_chars: int, label: str) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    marker_template = "\n\n[TRUNCATED {label}: kept {head} head chars and {tail} tail chars of {total} total]\n\n"
    marker = marker_template.format(label=label, head=0, tail=0, total=len(text))
    if max_chars <= len(marker) + 32:
        short_marker = f"\n[.. {label} truncated from {len(text)} chars ..]\n"
        if max_chars <= len(short_marker) + 8:
            return text[:max_chars]
        available = max_chars - len(short_marker)
        head_chars = max(4, available // 2)
        tail_chars = max(4, available - head_chars)
        if head_chars + tail_chars > available:
            tail_chars = max(0, available - head_chars)
        head = text[:head_chars].rstrip()
        tail = text[-tail_chars:].lstrip() if tail_chars > 0 else ""
        return f"{head}{short_marker}{tail}"
    available = max_chars - len(marker)
    head_chars = max(16, int(available * 0.7))
    tail_chars = max(16, available - head_chars)
    if head_chars + tail_chars > available:
        tail_chars = max(0, available - head_chars)
    head = text[:head_chars].rstrip()
    tail = text[-tail_chars:].lstrip() if tail_chars > 0 else ""
    marker = marker_template.format(label=label, head=len(head), tail=len(tail), total=len(text))
    return f"{head}{marker}{tail}"


def clip_text(text: str, max_chars: int, label: str) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return _head_tail_clip(text, max_chars, label)


def _compact_prompt_json_value(
    value: Any,
    *,
    depth: int,
    max_list_items: int,
    max_nested_list_items: int,
    max_string_chars: int,
) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _compact_prompt_json_value(
                item,
                depth=depth + 1,
                max_list_items=max_list_items,
                max_nested_list_items=max_nested_list_items,
                max_string_chars=max_string_chars,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        item_limit = max_list_items if depth <= 1 else max_nested_list_items
        if item_limit <= 0 or len(value) <= item_limit:
            return [
                _compact_prompt_json_value(
                    item,
                    depth=depth + 1,
                    max_list_items=max_list_items,
                    max_nested_list_items=max_nested_list_items,
                    max_string_chars=max_string_chars,
                )
                for item in value
            ]
        if item_limit == 1:
            kept = [_compact_prompt_json_value(value[0], depth=depth + 1, max_list_items=max_list_items, max_nested_list_items=max_nested_list_items, max_string_chars=max_string_chars)]
            kept.append({"_prompt_note": f"omitted {len(value) - 1} items"})
            return kept
        if item_limit == 2:
            kept = [_compact_prompt_json_value(value[0], depth=depth + 1, max_list_items=max_list_items, max_nested_list_items=max_nested_list_items, max_string_chars=max_string_chars)]
            kept.append(_compact_prompt_json_value(value[-1], depth=depth + 1, max_list_items=max_list_items, max_nested_list_items=max_nested_list_items, max_string_chars=max_string_chars))
            kept.append({"_prompt_note": f"omitted {len(value) - 2} middle items"})
            return kept
        head_count = max(1, item_limit // 2)
        tail_count = max(1, item_limit - head_count - 1)
        omitted = len(value) - head_count - tail_count
        compacted = [
            _compact_prompt_json_value(
                item,
                depth=depth + 1,
                max_list_items=max_list_items,
                max_nested_list_items=max_nested_list_items,
                max_string_chars=max_string_chars,
            )
            for item in value[:head_count]
        ]
        compacted.append({"_prompt_note": f"omitted {omitted} middle items"})
        compacted.extend(
            _compact_prompt_json_value(
                item,
                depth=depth + 1,
                max_list_items=max_list_items,
                max_nested_list_items=max_nested_list_items,
                max_string_chars=max_string_chars,
            )
            for item in value[-tail_count:]
        )
        return compacted
    if isinstance(value, str):
        return clip_text(value, max_string_chars, "json_scalar")
    return value


def compact_json_text(
    value: Any,
    max_chars: int,
    label: str,
    *,
    max_list_items: int = 12,
    max_nested_list_items: int = 6,
    max_string_chars: int = 1200,
) -> str:
    ready = json_ready(value)
    original = json.dumps(ready, indent=2, sort_keys=True)
    if max_chars <= 0 or len(original) <= max_chars:
        return original

    strategies = [
        (max_list_items, max_nested_list_items, max_string_chars),
        (max(8, min(max_list_items, 8)), max(4, min(max_nested_list_items, 4)), max(800, min(max_string_chars, 800))),
        (max(4, min(max_list_items, 4)), max(3, min(max_nested_list_items, 3)), max(400, min(max_string_chars, 400))),
    ]
    seen: set[tuple[int, int, int]] = set()
    for list_limit, nested_limit, string_limit in strategies:
        key = (list_limit, nested_limit, string_limit)
        if key in seen:
            continue
        seen.add(key)
        compacted = _compact_prompt_json_value(
            ready,
            depth=0,
            max_list_items=list_limit,
            max_nested_list_items=nested_limit,
            max_string_chars=string_limit,
        )
        rendered = json.dumps(compacted, indent=2, sort_keys=True)
        if len(rendered) <= max_chars:
            return rendered

    excerpt_budget = max(64, max_chars - 160)
    fallback = {
        "_prompt_compacted": True,
        "_label": label,
        "_original_chars": len(original),
        "_excerpt": clip_text(original, excerpt_budget, label),
    }
    rendered_fallback = json.dumps(fallback, indent=2, sort_keys=True)
    if len(rendered_fallback) <= max_chars:
        return rendered_fallback
    return clip_text(original, max_chars, label)


def slugify(text: str, *, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = re.sub(r"-+", "-", slug)
    return slug[:max_len].rstrip("-") or "item"


def stable_key(*parts: str, max_slug_len: int = 32) -> str:
    base = " ".join(part.strip() for part in parts if part and part.strip())
    slug = slugify(base, max_len=max_slug_len)
    digest = sha256_text(base or slug)[:10]
    return f"{slug}-{digest}"


def excerpt(text: str, max_chars: int = 220) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 3].rstrip() + "..."


def compact_head_tail(values: Sequence[Any], *, head: int, tail: int) -> list[Any]:
    items = list(values)
    head = max(0, int(head))
    tail = max(0, int(tail))
    if head + tail <= 0 or len(items) <= head + tail:
        return items
    kept: list[Any] = []
    if head > 0:
        kept.extend(items[:head])
    omitted = len(items) - head - tail
    kept.append({"_prompt_note": f"omitted {omitted} middle items"})
    if tail > 0:
        kept.extend(items[-tail:])
    return kept


def tail_text(text: str, *, max_chars: int = 800) -> str:
    raw = str(text or "")
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw
    return raw[-max_chars:]
