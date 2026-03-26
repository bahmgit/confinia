# One-Run Walkthrough

This page explains what one Confinia run produces and how to inspect it. The filenames below are the actual artifact names emitted by the runtime. The examples are trimmed for readability, but they reflect the real artifact contracts.

## Run A Cycle

```bash
uv run confinia run cycle \
  --program ops/confinia/config/program.toml \
  --data-sources ops/confinia/config/data_sources.toml
```

Confinia writes the run under:

```text
var/confinia/runs/<run_id>/
```

## Core Run Layout

The canonical shape is:

```text
var/confinia/runs/<run_id>/
|-- research_packet.json
|-- trigger_report.json
|-- chief_strategist.json
|-- process_report.json
|-- run_manifest.json
|-- memory_curator.json
|-- dashboard/
|   |-- index.html
|   |-- dashboard_data.json
|   |-- price.svg
|   `-- ...
|-- cases/
|   `-- <case_slug>/
|       |-- expert_round1.json
|       |-- expert_round1_meta.json
|       |-- case_report.json
|       |-- case_report.md
|       |-- case_artifact_manifest.json
|       `-- ...
`-- site/
```

Not every run will produce every optional file, but the layout above reflects the real runtime surface.

## The Five Passes That Matter

The fastest way to inspect a run is:

1. inspect the packet,
2. inspect the wake classification,
3. inspect the chief output,
4. inspect the deployment implication,
5. inspect what became durable state.

That order mirrors the architecture.

## 1. Read `research_packet.json` First

The packet is the frozen evidence surface for the run.

It contains:

- market state,
- indicators,
- macro and options,
- alpha-lab state,
- position-awareness state,
- prior memory snapshot,
- freshness and decision gate.

A representative packet excerpt looks like this:

```json
{
  "symbol": "PRIMARY",
  "freshness_and_lineage": {
    "primary_decision_gate": {
      "status": "admissible",
      "mode": "inventory_management_only",
      "current_packet_admissible": true,
      "inventory_management_allowed": true,
      "directional_routing_allowed": false,
      "blocking_reasons": [
        "positions:position_decision_safe=False"
      ]
    }
  }
}
```

This tells you what kind of reasoning and deployment posture was legitimate before any role started speaking.

## 2. Read `trigger_report.json`

This file explains why the runtime woke and how the current state was classified.

This is where you answer:

- what changed,
- whether the wake was material or driven by review obligations,
- how much pressure the runtime believed it was under to act.

If the wake reason is weak, the rest of the run may still be useful, but it should be judged in that context.

## 3. Read `chief_strategist.json`

This is the run-level adjudication.

It contains:

- executive summary,
- ranked proposals,
- provisional truth,
- forecast contracts,
- process findings,
- operator questions.

A representative excerpt looks like this:

```json
{
  "cycle_decision": "monitor",
  "objective_answered": true,
  "uncertainty_delta": "narrowed",
  "executive_summary": "The setup is real enough to monitor but not clean enough to escalate.",
  "ranked_proposals": [],
  "forecast_contracts": [
    {
      "owner_role": "chief_strategist",
      "contract_kind": "price_threshold",
      "question": "Will PRIMARY close above the trigger level within 24 hours?",
      "prediction": "yes",
      "confidence": 0.63
    }
  ]
}
```

This file is where the desk's many bounded contributions become one settled view.

## 4. Inspect The Deployment Implication

The deployment implication lives in the packet's deployment preview and related stored state.

A representative preview excerpt looks like this:

```json
{
  "deployment_mode": "monitor_only",
  "validation_state": "challenger_ready",
  "active_sleeves": [],
  "monitoring_watchlist": [
    {
      "sleeve_id": "sleeve__...",
      "promotion_state": "challenger",
      "recommended_side": "long",
      "trigger_state": "setup",
      "deployment_status": "watch"
    }
  ],
  "deployment_ladder": {
    "approval_required_for_active": true,
    "next_operator_action": "continue_research"
  }
}
```

This is where research is translated into supervisory posture rather than generic enthusiasm.

## 5. Inspect What Survived The Run

The run directory is only part of the story.

The runtime also writes durable state into SQLite and related surfaces:

- cases,
- hypotheses,
- forum posts,
- ballots,
- memory notes,
- context nodes and edges,
- forecast contracts,
- proposals and outcomes,
- audit packs,
- operator reviews,
- deployment sleeves and decisions.

This is why a run should be evaluated in two dimensions:

- what artifacts it emitted,
- what institutional state it changed.

## What Each Core File Means

### `research_packet.json`

The frozen evidence surface and decision gate.

### `trigger_report.json`

Why the runtime woke and how the cycle was classified.

### `chief_strategist.json`

The final adjudication for the run.

### `process_report.json`

The desk-level account of what happened and what the system learned about its own workflow.

### `run_manifest.json`

The top-level index for the run: artifact paths, summaries, and references to what matters.

### `dashboard/`

The rendered operator-facing summary of the run.

### `cases/<case_slug>/`

The case-level working directory containing role outputs, case briefing artifacts, and case reports.

## Alpha-Lab Sidecar Outputs

If alpha-lab is enabled, the desk also reads payloads such as:

```text
alpha-lab/var/control_plane/latest_lab.json
alpha-lab/var/control_plane/latest_research.json
alpha-lab/var/control_plane/hl_alpha_lab_health.json
```

These files are part of the empirical substrate that informs sleeve support, deployment shaping, and evidence gaps.

## What A Strong Run Should Let You Answer

A strong run should let you answer, cleanly and without guesswork:

- What changed?
- What evidence did the system have?
- What did the desk conclude?
- What was challenged?
- What was empirically supported or unresolved?
- What was actually deployable?
- What deserved the operator?
- What became durable institutional state?

If a run cannot answer those questions from its artifacts and stored state, the system is not doing its job.

## Related Docs

- [Research to Deployment](research-to-deployment.md)
- [Memory, Truth, and Context](memory-truth-context.md)
- [Continuous Runtime](runtime.md)
