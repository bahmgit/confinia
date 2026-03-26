from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable

from .config_render import render_toml_document
from .util import sha256_text


_TEXT_SUFFIXES = {".md", ".json"}
_DOMAIN_PATH_KEYS = {
    "constitution_path",
    "default_mandate_program_path",
    "research_program_path",
    "operator_directive_prompt_path",
    "system_prompt_path",
    "regime_scout_prompt_path",
    "flow_scout_prompt_path",
    "options_scout_prompt_path",
    "macro_scout_prompt_path",
    "portfolio_scout_prompt_path",
    "external_research_desk_prompt_path",
    "research_editor_prompt_path",
    "research_skeptic_prompt_path",
    "chief_strategist_prompt_path",
    "memory_curator_prompt_path",
    "memory_curator_program_path",
    "quant_engineer_prompt_path",
    "analysis_worker_prompt_path",
    "analysis_worker_program_path",
    "frontier_explorer_prompt_path",
    "expert_schema_path",
    "research_editor_schema_path",
    "skeptic_schema_path",
    "chief_schema_path",
    "memory_schema_path",
    "engineer_schema_path",
    "analysis_schema_path",
    "frontier_schema_path",
}
_DOMAIN_SOURCE_PREFIXES = ("ops/confinia/prompts/", "ops/confinia/programs/")
_DOMAIN_DEFAULTS = {
    "asset_label": "PRIMARY",
    "asset_code": "PRIMARY",
    "price_symbol": "PRIMARY-USD",
    "asset_scope": "primary_asset",
    "perp_label": "primary_perp",
    "options_label": "primary_options",
    "put_structure_label": "primary_put_structure",
    "call_structure_label": "primary_call_structure",
    "macro_thesis_kind": "macro_context_thesis",
    "generated_root": "ops/confinia/domain/generated",
    "profile_path": "ops/confinia/domain/profile.toml",
    "exchange_id": "primary",
    "position_backend_label": "Position Backend",
}


def _slug(text: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", text.strip().lower())
    return normalized.strip("_") or "primary"


def _asset_code(text: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", text.strip().upper())
    return normalized.strip("_") or "PRIMARY"


def _relative_path(root: Path, target: Path) -> str:
    return Path(os.path.relpath(target.resolve(), root.resolve())).as_posix()


def build_domain_profile(
    *,
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    existing = dict(raw_program.get("domain") or {})
    data_cfg = dict(raw_program.get("data") or {})
    proposal_cfg = dict(raw_program.get("proposal_evaluation") or {})
    data_sources = raw_data_sources or {}
    market_core = dict(data_sources.get("market_core") or {})
    asset_label = str(existing.get("asset_label") or data_cfg.get("symbol") or "PRIMARY").strip() or "PRIMARY"
    asset_slug = _slug(asset_label)
    default_asset_label = str(_DOMAIN_DEFAULTS["asset_label"])

    def _prefer_existing(key: str, derived: str) -> str:
        existing_value = str(existing.get(key) or "").strip()
        default_value = str(_DOMAIN_DEFAULTS.get(key) or "").strip()
        if existing_value and (existing_value != default_value or asset_label == default_asset_label):
            return existing_value
        return derived

    asset_code = _prefer_existing("asset_code", _asset_code(asset_label))
    price_symbol = (
        str(existing.get("price_symbol") or market_core.get("symbol") or proposal_cfg.get("price_symbol") or f"{asset_code}-USD").strip()
        or f"{asset_code}-USD"
    )
    asset_scope = _prefer_existing("asset_scope", f"{asset_slug}_asset")
    perp_label = _prefer_existing("perp_label", f"{asset_slug}_perp")
    options_label = _prefer_existing("options_label", f"{asset_slug}_options")
    put_structure_label = _prefer_existing("put_structure_label", f"{asset_slug}_put_structure")
    call_structure_label = _prefer_existing("call_structure_label", f"{asset_slug}_call_structure")
    macro_thesis_kind = _prefer_existing("macro_thesis_kind", f"{asset_slug}_macro_thesis")
    generated_root = str(existing.get("generated_root") or "ops/confinia/domain/generated").strip() or "ops/confinia/domain/generated"
    profile_path = str(existing.get("profile_path") or "ops/confinia/domain/profile.toml").strip() or "ops/confinia/domain/profile.toml"
    exchange_id = str(existing.get("exchange_id") or "primary").strip() or "primary"
    position_backend_label = str(existing.get("position_backend_label") or "Position Backend").strip() or "Position Backend"
    return {
        "asset_label": asset_label,
        "asset_code": asset_code,
        "price_symbol": price_symbol,
        "asset_scope": asset_scope,
        "perp_label": perp_label,
        "options_label": options_label,
        "put_structure_label": put_structure_label,
        "call_structure_label": call_structure_label,
        "macro_thesis_kind": macro_thesis_kind,
        "generated_root": generated_root,
        "profile_path": profile_path,
        "exchange_id": exchange_id,
        "position_backend_label": position_backend_label,
    }


def _raw_program(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    raw = getattr(value, "raw", None)
    if isinstance(raw, dict):
        return raw
    return {}


def _raw_data_sources(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    raw = getattr(value, "raw", None)
    if isinstance(raw, dict):
        return raw
    return {}


def program_domain_pack(program: Any, *, data_sources: Any | None = None) -> Dict[str, Any]:
    raw_program = _raw_program(program)
    raw_data_sources = _raw_data_sources(data_sources)
    if not raw_program and hasattr(program, "domain"):
        domain = getattr(program, "domain")
        if isinstance(domain, dict) and domain:
            raw_program = {"domain": domain}
    return build_domain_profile(raw_program=raw_program, raw_data_sources=raw_data_sources)


def packet_domain_pack(packet: Dict[str, Any] | None) -> Dict[str, Any]:
    payload = (packet or {}).get("domain_pack") if isinstance(packet, dict) else None
    if isinstance(payload, dict) and payload:
        return {**_DOMAIN_DEFAULTS, **payload}
    return dict(_DOMAIN_DEFAULTS)


def domain_asset_label(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("asset_label") or _DOMAIN_DEFAULTS["asset_label"])


def domain_asset_code(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("asset_code") or _DOMAIN_DEFAULTS["asset_code"]).upper()


def domain_price_symbol(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("price_symbol") or _DOMAIN_DEFAULTS["price_symbol"])


def domain_asset_scope(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("asset_scope") or _DOMAIN_DEFAULTS["asset_scope"])


def domain_perp_label(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("perp_label") or _DOMAIN_DEFAULTS["perp_label"])


def domain_position_backend_label(subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return str(domain.get("position_backend_label") or _DOMAIN_DEFAULTS["position_backend_label"])


def replace_domain_text(text: str, subject: Any) -> str:
    if isinstance(subject, dict) and "domain_pack" in subject:
        domain = packet_domain_pack(subject)
    elif isinstance(subject, dict):
        domain = {**_DOMAIN_DEFAULTS, **subject}
    else:
        domain = program_domain_pack(subject)
    return replace_domain_tokens(text, domain)


def domain_text_tokens(profile: Dict[str, Any]) -> Iterable[tuple[str, str]]:
    return (
        ("PRIMARY-USD", str(profile.get("price_symbol") or "PRIMARY-USD")),
        ("macro_context_thesis", str(profile.get("macro_thesis_kind") or "macro_context_thesis")),
        ("primary_put_structure", str(profile.get("put_structure_label") or "primary_put_structure")),
        ("primary_call_structure", str(profile.get("call_structure_label") or "primary_call_structure")),
        ("primary_options", str(profile.get("options_label") or "primary_options")),
        ("primary_perp", str(profile.get("perp_label") or "primary_perp")),
        ("primary_asset", str(profile.get("asset_scope") or "primary_asset")),
        ("Position Backend", str(profile.get("position_backend_label") or "Position Backend")),
        ("PRIMARY", str(profile.get("asset_label") or "PRIMARY")),
        ("Primary", str(profile.get("asset_label") or "PRIMARY")),
    )


def replace_domain_tokens(text: str, profile: Dict[str, Any]) -> str:
    rendered = text
    for source, target in domain_text_tokens(profile):
        rendered = rendered.replace(source, target)
    return rendered


def _reset_dir(path: Path) -> None:
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        return
    for child in sorted(path.rglob("*"), reverse=True):
        if child.is_file():
            child.unlink()
        elif child.is_dir():
            child.rmdir()
    path.mkdir(parents=True, exist_ok=True)


def _render_tree(*, source_root: Path, target_root: Path, profile: Dict[str, Any]) -> list[str]:
    rendered: list[str] = []
    _reset_dir(target_root)
    for source in sorted(source_root.rglob("*")):
        relative = source.relative_to(source_root)
        target = target_root / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8")
        if source.suffix in _TEXT_SUFFIXES:
            text = replace_domain_tokens(text, profile)
        target.write_text(text, encoding="utf-8")
        rendered.append(str(target))
    return rendered


def _rewrite_domain_path(raw: Any, generated_root: str) -> Any:
    if isinstance(raw, list):
        return [_rewrite_domain_path(item, generated_root) for item in raw]
    text = str(raw or "").strip()
    if not text:
        return text
    for prefix in _DOMAIN_SOURCE_PREFIXES:
        if text.startswith(prefix):
            return f"{generated_root}/{text[len('ops/confinia/'):]}"
    return text


def materialize_domain_overlay(
    *,
    runtime_root: Path,
    kernel_root: Path,
    raw_program: Dict[str, Any],
    raw_data_sources: Dict[str, Any],
) -> Dict[str, Any]:
    profile = build_domain_profile(raw_program=raw_program, raw_data_sources=raw_data_sources)
    generated_root = runtime_root / str(profile["generated_root"])
    prompts_root = kernel_root / "ops" / "confinia" / "prompts"
    programs_root = kernel_root / "ops" / "confinia" / "programs"
    rendered_files = []
    rendered_files.extend(
        _render_tree(
            source_root=prompts_root,
            target_root=generated_root / "prompts",
            profile=profile,
        )
    )
    rendered_files.extend(
        _render_tree(
            source_root=programs_root,
            target_root=generated_root / "programs",
            profile=profile,
        )
    )
    profile_path = runtime_root / str(profile["profile_path"])
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(render_toml_document({"domain": profile}), encoding="utf-8")
    manifest_path = generated_root / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_payload = {
        "domain": profile,
        "generated_root": _relative_path(runtime_root, generated_root),
        "profile_path": _relative_path(runtime_root, profile_path),
        "rendered_files": sorted(_relative_path(runtime_root, Path(item)) for item in rendered_files),
        "profile_hash": sha256_text(json.dumps(profile, sort_keys=True)),
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    prompting = dict(raw_program.get("prompting") or {})
    for key in _DOMAIN_PATH_KEYS:
        if key not in prompting:
            continue
        prompting[key] = _rewrite_domain_path(prompting[key], str(profile["generated_root"]))
    raw_program["prompting"] = prompting
    raw_program["domain"] = profile
    raw_program.setdefault("proposal_evaluation", {})
    raw_program["proposal_evaluation"]["price_symbol"] = str(profile["price_symbol"])
    raw_program.setdefault("data", {})
    raw_program["data"]["symbol"] = str(profile["asset_label"])
    raw_data_sources.setdefault("market_core", {})
    raw_data_sources["market_core"]["symbol"] = str(profile["price_symbol"])
    raw_data_sources.setdefault("market_indicator", {})
    raw_data_sources["market_indicator"]["symbol"] = str(profile["price_symbol"])
    return {
        "profile": profile,
        "profile_path": str(profile_path),
        "generated_root": str(generated_root),
        "manifest_path": str(manifest_path),
        "rendered_files": len(rendered_files),
    }
