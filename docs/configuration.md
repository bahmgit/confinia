# Configuration Surfaces

Confinia is highly configurable, but the configurability is intentional rather than chaotic. The system is designed to be changed through explicit contracts rather than through a grab bag of weakly related flags.

The right mental model is not "tweak random knobs." It is "change the correct contract for the behavior you want."

## The Main Rule

Different parts of the system exist for different responsibilities. The configuration surfaces follow the same principle.

If you change:

- evidence inputs, you should change a data contract,
- runtime behavior, you should change a runtime contract,
- reasoning policy, you should change a prompt contract,
- output shape, you should change a schema contract,
- deterministic empirical behavior, you should change alpha-lab policy,
- deployment posture, you should change deployment policy or book state.

If a change request does not clearly belong to one of those surfaces, it is usually a sign that the intended change is underspecified.

## Contract Map

| If you want to change... | Change this surface | Why |
| --- | --- | --- |
| Runtime roots, sleep behavior, publishing, service policy | `ops/confinia/profiles/<name>/program.toml` or a materialized `program.toml` | This is the main desk-runtime contract |
| Market, macro, options, position, and alpha-lab inputs | `ops/confinia/profiles/<name>/data_sources.toml` or a materialized `data_sources.toml` | This is the evidence-ingestion contract |
| Deterministic replay grids, predicate search, search controller, sequence model | `alpha-lab/config/alpha_lab.<profile>.toml` or a materialized alpha-lab config | This is the empirical contract |
| Role behavior and bounded research policy | `ops/confinia/prompts/codex/roles/` and related program prompts | Prompts define reasoning policy |
| Structured output shape | `ops/confinia/prompts/codex/schemas/` | Schemas define the output contract |
| Recurring bounded workflows | `ops/confinia/programs/` | Mandate programs define task overlays |
| Approval and sleeve posture | deployment policy plus stored deployment-book state | Research and activation are intentionally separated |

That map is one of the most important practical ideas in the repo.

## Deployment Profiles

The repo now exposes three first-class profile families:

- `demo` for file-backed local exploration.
- `local` for OSS users wiring their own data contracts.
- `reference_live` for the original managed/reference posture.

Use `confinia profiles init --name <profile>` to materialize a coherent triplet of configs into your local runtime roots.

## `program.toml`

This is the main desk-runtime contract.

It configures things such as:

- runtime roots and artifact paths,
- operator directive path,
- packet and forum limits,
- wake thresholds,
- publishing policy,
- research-job behavior,
- notifier and guardian settings,
- quant-engineering policy,
- deployment and review surfaces.

Use this file when the question is fundamentally about how the continuous runtime should behave.

## `data_sources.toml`

This is the data-ingestion contract.

It configures:

- market-core DSNs,
- indicator DSNs,
- macro and options sources,
- alpha-lab import paths,
- position-backend access,
- source health expectations,
- bounded web-search policy.

Use this file when the evidence surface itself should change.

## `alpha_lab.<profile>.toml`

This is the deterministic empirical contract.

It configures:

- data paths and DSNs,
- replay grids,
- predicate-search limits,
- search-controller weights,
- study archive behavior,
- sequence-model settings,
- output retention and publish limits.

Use this file when the empirical substrate should behave differently, not when the desk should describe the same work differently. In practice that means either editing `alpha-lab/config/alpha_lab.<profile>.toml` in the repo or editing the materialized alpha-lab config written by `confinia profiles init`.

## Prompt And Schema Surfaces

Prompts are part of the runtime contract.

The key prompt and schema surfaces live under:

- `ops/confinia/prompts/codex/roles/`
- `ops/confinia/prompts/codex/schemas/`
- `ops/confinia/prompts/programs/`

Use them when you want to change:

- role behavior,
- reasoning standards,
- bounded task overlays,
- domain framing,
- structured output requirements.

Do not use prompt edits to patch over missing runtime policy, and do not use runtime flags to fake what should be an explicit output schema.

## Mandate Programs

Mandate programs let you change what bounded work the desk should perform without rewriting the whole runtime.

They are the right place to define:

- recurring bounded workflows,
- special-case reviews,
- domain-specific task overlays,
- alternative operating charters.

This matters because Confinia is designed to keep the continuous runtime stable while allowing the bounded work to vary.

## Deployment And Governance Surfaces

Confinia intentionally separates:

- research conclusions,
- sleeve promotion state,
- deployment preview,
- operator-approved sleeve-book stages.

That separation is governed through:

- deployment policy in `program.toml`,
- stored deployment sleeves and decisions,
- operator reviews,
- quant-engineering approval scope.

Use these surfaces when the question is about supervised action, approval, or allowed posture. Do not try to smuggle governance changes into prompt wording.

## Practical Guidance

When changing the stack:

- change prompts when the reasoning policy should change,
- change schemas when the output contract should change,
- change `program.toml` when runtime behavior should change,
- change `data_sources.toml` when evidence inputs should change,
- change the active alpha-lab profile config when deterministic research behavior should change,
- change deployment policy or book state when supervised action policy should change.

This division is not bureaucracy. It is what keeps the system explainable after it has evolved.

## Configuration Order For New Deployments

1. Set runtime roots and artifact paths.
2. Wire the real DSNs, secrets, and health expectations.
3. Set domain labels and primary market scope.
4. Configure alpha-lab runtime, replay policy, and retention behavior.
5. Set quant-engineering ownership and allowed repos.
6. Tune wake thresholds, publication policy, and review behavior.
7. Validate the runtime with `confinia preflight`.
8. Run alpha-lab once and inspect the emitted payloads.
9. Run one Confinia cycle and inspect the artifacts before enabling long-lived services.

## Related Docs

- [Architecture](architecture.md)
- [Continuous Runtime](runtime.md)
- [Alpha-Lab](alpha-lab.md)
- [Deployment Profiles](deployment-profiles.md)
