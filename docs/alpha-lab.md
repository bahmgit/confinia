# Alpha-Lab

Alpha-lab is Confinia's deterministic empirical substrate.

Cheap execution makes it easy to generate hypotheses and keep a research desk running. It does not make verification free. When the question is about event-conditioned behavior, replayed outcomes, promotion logic, live attention, or the readiness of a sleeve, the runtime needs a surface that can be measured, revisited, and scored later. That surface is alpha-lab.

## Why Alpha-Lab Exists

A live market system has to answer two different questions. One is interpretive: what might be happening now? The other is empirical: how have defined expressions behaved under comparable conditions? Confinia lets the desk handle the first and alpha-lab handle the second.

Those questions should share context but not a medium. The desk can still explore, frame hypotheses, attack weak reasoning, and synthesize a view. When a claim depends on historical event-conditioned behavior or the readiness of a deployable sleeve, the runtime needs a deterministic substrate. That is alpha-lab.

## What Alpha-Lab Is

Alpha-lab is a deterministic, event-conditioned replay and sleeve-construction system.

It is:

- event-conditioned,
- deterministic,
- replay-driven,
- candidate-oriented,
- promotion-aware,
- continuous in its own operating surface.

It takes structured market and context data, derives event observations, replays strategy variants, scores candidate families, constructs sleeves, and publishes live attention rows.

## What Goes In

Alpha-lab works from structured inputs rather than discretionary interpretation.

Its input surface includes:

- event bars,
- touched and active levels,
- feature rows and current feature snapshot,
- macro and options context,
- data-quality state,
- policy replay grids,
- predicate-search and evaluation policy.

That input discipline matters because alpha-lab is measuring how defined event-conditioned expressions behave under an explicit empirical contract.

## The Deterministic Pipeline

### 1. Build the policy input set

Alpha-lab assembles a typed input set from current data, historical event bars, and contextual state.

### 2. Derive event observations

Touched levels become typed event observations. These are the atomic empirical units for replay.

### 3. Replay policy variants

Stop-distance and holding-horizon rules are replayed over each event observation. The output is deterministic evaluation rows rather than narrative guesses.

### 4. Score candidate families

Candidate families are scored for empirical quality, support ratio, lift, significance, drift behavior, and search-controller priors. Predicate search expands the family space, but only within bounded search rules.

### 5. Build candidates

Scored families become typed strategy candidates with explicit expressions, program contracts, and search context.

### 6. Build sleeves

Candidates become sleeves with promotion state, risk envelope, deployment program, and monitoring contract.

### 7. Build live registry and attention

Active levels are matched against the candidate families that currently fit. This yields the live registry and attention surface: what deserves monitoring, what is in setup, and what is close enough to matter now.

## What Comes Out

Alpha-lab publishes compact operational payloads rather than a single score.

Those outputs include:

- validation state,
- candidate families and rejected-branch diagnostics,
- sleeves,
- attention and focus rows,
- research summaries,
- compact metrics,
- study archives,
- health and control-plane payloads.

Representative alpha-lab outputs look like this.

An attention row:

```json
{
  "attention_key": "attention__...",
  "candidate_id": "candidate__...",
  "sleeve_id": "sleeve__...",
  "promotion_state": "challenger",
  "recommended_side": "long",
  "trigger_state": "setup",
  "significance_band": "medium",
  "proximity_bps": 11.8,
  "predicate_summary": "5m first-touch after flow imbalance compression"
}
```

A sleeve:

```json
{
  "sleeve_id": "sleeve__...",
  "candidate_id": "candidate__...",
  "promotion_state": "challenger",
  "risk_envelope": {
    "stop_distance_pct": 1.0,
    "holding_hours": 6,
    "drift_status": "stable",
    "base_weight": 0.6968,
    "max_weight": 0.8031
  },
  "deployment_program": {
    "program_type": "alpha_lab.deployment_program.v1",
    "allowed_actions": ["monitor", "reweight", "trim_inventory"]
  }
}
```

These examples are trimmed for readability, but they match the actual payload shape that the desk consumes.

## Promotion State

Alpha-lab tracks readiness explicitly.

Candidates and sleeves can be:

- `promoted`,
- `challenger`,
- `shadow`,
- `research`,
- `retired`.

That promotion state is operationally meaningful downstream. It lets the desk distinguish:

- pure research discovery,
- monitoring-worthy candidates,
- deployment-shaping sleeves,
- sleeves that still require explicit approval,
- sleeves that should be retired.

## Deterministic First, Learned Second

Alpha-lab is not static replay only, but it is deterministic first.

It includes:

- a search controller that biases exploration using historical reward and promotion history,
- an optional local sequence-model surface that can blend future-state context features into regime classification and attention shaping.

Those learned components remain subordinate to the deterministic replay and promotion contracts. Their job is to improve search and contextual shaping, not to replace the evidentiary floor.

## How The Desk Uses Alpha-Lab

Confinia consumes alpha-lab as a live empirical reference surface.

The desk reads:

- whether the empirical substrate is calibrated or ready,
- whether candidate families are stable or drifting,
- whether a thesis is supported, mixed, challenged, or unresolved,
- whether a sleeve is still in research, a challenger, or truly promoted,
- what attention rows currently deserve monitoring.

This lets Confinia stay exploratory without inventing a quantitative floor the substrate does not support.

## Why Alpha-Lab Matters

When empirical work lives inside prose, it becomes hard to revisit, compare, or govern later. Alpha-lab keeps replay semantics explicit, contracts typed, promotion state inspectable, attention tied to current proximity and significance, and evidence available for later review.

That is why alpha-lab is central to Confinia. It is the measurement layer that lets the rest of the system remain credible over time.

## Commands

Run alpha-lab once against the default repo profile:

```bash
uv run --directory alpha-lab alpha-lab run-once \
  --config alpha-lab/config/alpha_lab.toml
```

Run alpha-lab once against the file-backed demo profile:

```bash
uv run --directory alpha-lab alpha-lab run-once \
  --config alpha-lab/config/alpha_lab.demo.toml
```

Run the alpha-lab daemon:

```bash
uv run --directory alpha-lab alpha-lab daemon \
  --config alpha-lab/config/alpha_lab.toml
```

Backfill evaluation:

```bash
uv run --directory alpha-lab alpha-lab backfill-eval \
  --config alpha-lab/config/alpha_lab.toml \
  --hours 168
```

## Scope

Alpha-lab carries replay, candidate scoring, sleeve construction, and live attention. Portfolio supervision, macro awareness, and final operator judgment remain elsewhere in the stack.

## Related Docs

- [Architecture](architecture.md)
- [Research to Deployment](research-to-deployment.md)
- [One-Run Walkthrough](one-run-walkthrough.md)
