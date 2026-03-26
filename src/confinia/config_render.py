from __future__ import annotations

from typing import Any, Dict, Iterable, List


def _render_key(key: str) -> str:
    text = str(key)
    if text.replace("_", "").replace("-", "").isalnum():
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _render_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if value is None:
        return '""'
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _render_value(value: Any) -> str:
    if isinstance(value, dict):
        parts = [f"{_render_key(key)} = {_render_value(subvalue)}" for key, subvalue in value.items()]
        return "{ " + ", ".join(parts) + " }"
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(item, dict) for item in value):
            raise TypeError("array-of-table values must be emitted by section renderer")
        return "[" + ", ".join(_render_value(item) for item in value) + "]"
    return _render_scalar(value)


def _section_body(section: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    scalar_items = []
    nested_tables = []
    array_tables = []
    for key, value in section.items():
        if isinstance(value, dict):
            nested_tables.append((key, value))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            array_tables.append((key, value))
        else:
            scalar_items.append((key, value))
    for key, value in scalar_items:
        lines.append(f"{_render_key(key)} = {_render_value(value)}")
    if scalar_items and (nested_tables or array_tables):
        lines.append("")
    return lines, nested_tables, array_tables


def _render_section(name_parts: List[str], section: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    header = ".".join(_render_key(part) for part in name_parts)
    lines.append(f"[{header}]")
    body_lines, nested_tables, array_tables = _section_body(section)
    lines.extend(body_lines)
    if not body_lines:
        lines.append("")
    for idx, (key, value) in enumerate(nested_tables):
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(_render_section([*name_parts, str(key)], value))
        if idx != len(nested_tables) - 1 or array_tables:
            lines.append("")
    for idx, (key, rows) in enumerate(array_tables):
        if lines and lines[-1] != "":
            lines.append("")
        for row_idx, row in enumerate(rows):
            header = ".".join(_render_key(part) for part in [*name_parts, str(key)])
            lines.append(f"[[{header}]]")
            body, child_tables, child_array_tables = _section_body(row)
            lines.extend(body)
            if child_tables:
                for child_idx, (child_key, child_value) in enumerate(child_tables):
                    if lines and lines[-1] != "":
                        lines.append("")
                    lines.extend(_render_section([*name_parts, str(key), str(child_key)], child_value))
                    if child_idx != len(child_tables) - 1 or child_array_tables:
                        lines.append("")
            if child_array_tables:
                raise TypeError("nested array-of-table under array-of-table is not supported")
            if row_idx != len(rows) - 1:
                lines.append("")
        if idx != len(array_tables) - 1:
            lines.append("")
    return lines


def render_toml_document(document: Dict[str, Any]) -> str:
    lines: List[str] = []
    for idx, (key, value) in enumerate(document.items()):
        if not isinstance(value, dict):
            lines.append(f"{_render_key(key)} = {_render_value(value)}")
            if idx != len(document) - 1:
                lines.append("")
            continue
        lines.extend(_render_section([str(key)], value))
        if idx != len(document) - 1:
            lines.append("")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
