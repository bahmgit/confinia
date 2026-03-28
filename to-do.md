# Confinia OSS Refactor Program

Status: complete
Plan state: frozen unless a discovered defect makes a step impossible or redundant
Quality bar: lean, production-grade, fully tested, no placeholders, no decorative config

## Objectives

- Convert Confinia from a tightly-coupled reference deployment into a cleaner OSS core with explicit adapters.
- Preserve the strongest parts of the system: bounded research, alpha-lab rigor, truth contracts, and deployment governance.
- Remove hidden environment assumptions from runtime, data, domain, and service layers.
- Tighten safety defaults and improve first-run/operator diagnostics.
- Keep code structured, small-surface, and auditable.

## Non-Negotiables

- No dead config knobs.
- No silent fallbacks that hide misconfiguration.
- No behavior regressions in the current reference deployment.
- Every new abstraction must have at least one real implementation and tests.
- Domain configuration must affect prompts, schemas, and labels consistently.
- Demo/local deployment must work without the author's infrastructure.

## Frozen Plan

### Phase 0. Program control

- [x] Create execution ledger and keep it current.
- [x] Commit after each completed phase or meaningful milestone.

### Phase 1. Core adapter contracts

- [x] Introduce explicit provider contracts for market, indicator, macro, options, positions, and agent runtime backends.
- [x] Route current reference implementations through those contracts without changing current behavior.
- [x] Add config validation that makes provider type and required fields explicit.

### Phase 2. Canonical data access

- [x] Isolate reference Postgres schema assumptions behind provider modules instead of direct runtime queries.
- [x] Give alpha-lab a provider-driven data access layer instead of hard-coded relations in feature assembly.
- [x] Add a minimal but fully functional file-backed/demo provider set for low-friction local runs.

### Phase 3. Domain coherence

- [x] Make domain overlay materialization part of runtime loading, not only onboarding.
- [x] Ensure prompts, schemas, and program text are domain-rendered consistently.
- [x] Remove hard-coded `PRIMARY` enums and labels from runtime-facing schema contracts.

### Phase 4. Deployment and runtime profiles

- [x] Split reference deployment concerns from core runtime concerns in config and docs.
- [x] Add explicit deployment profiles for `demo`, `local`, and `reference_live`.
- [x] Add container-first local deployment assets for OSS users.

### Phase 5. Safety and execution policy

- [x] Tighten default sandbox/approval behavior.
- [x] Ensure write-capable lanes are explicit opt-ins.
- [x] Keep reference-live overrides available without making them the default OSS posture.

### Phase 6. Diagnostic and onboarding quality

- [x] Rework preflight to produce a full prerequisite report instead of failing on the first missing dependency.
- [x] Rework doctor to distinguish uninstalled, inactive, stale, and unhealthy states clearly.
- [x] Make alpha-lab and Confinia local test runs start from explicit runtime profiles with actionable errors.

### Phase 7. Config cleanup

- [x] Remove or implement all currently decorative config fields involved in the review.
- [x] Add schema-like validation for runtime and data-source config sections.
- [x] Keep examples and real defaults aligned.

### Phase 8. Verification and publication quality

- [x] Update tests to cover adapters, domain rendering, diagnostics, and deployment profiles.
- [x] Run root and alpha-lab test suites.
- [x] Run representative CLI flows for demo and reference profiles.
- [x] Refresh docs for the new OSS structure and operating model.

## Changelog

- [x] Initial architecture and portability review completed before implementation.
- [x] Frozen execution plan captured in `to-do.md`.
- [x] Added provider contracts plus normalization/validation for data sources and runtime backends.
- [x] Routed Confinia and alpha-lab through provider-aware data access, including file-backed demo providers.
- [x] Materialized domain overlays during runtime load and moved generated domain outputs under `var/` runtime artifacts.
- [x] Added deployment profiles, profile materialization, demo data, and container assets.
- [x] Tightened OSS-safe defaults and split reference-live policy/config from local-safe defaults.
- [x] Reworked doctor and preflight into provider-aware aggregated diagnostics with clearer optional vs required handling.
- [x] Fixed custom `profiles init` runtime seeding so non-default runtime roots get a self-contained asset tree.
- [x] Added coverage for profiles, diagnostics, alpha-lab provider behavior, and custom profile initialization.
- [x] Validated with `uv run pytest -q` (`176 passed`), `uv run --directory alpha-lab pytest -q` (`28 passed`), demo alpha-lab run, demo doctor, demo profile init, Docker Compose config validation, and expected demo preflight failure on missing local Ollama runtime.
- [x] Ran a second OSS-facing soak on materialized temp profiles: demo alpha-lab run, demo doctor/preflight, and a completed `confinia run cycle` against a temp runtime root with source-tree writes avoided.
- [x] Fixed alpha-lab demo profile materialization so temp-root `policy_input_json_path` resolves against the alpha-lab root contract instead of an invalid `runtime/alpha-lab/ops/...` path.
- [x] Tightened docs around profile-aware alpha-lab configs, onboarding/runtime rendering behavior, and the expected first-run posture of `reference_live`.
- [x] Verified `reference_live` profile materialization preserves strict DSN/service expectations instead of pretending to be first-run healthy.
- [x] Attempted the container demo path; Compose config validates, but full container execution is blocked in this environment because the Docker daemon is not running.
