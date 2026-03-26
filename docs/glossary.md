# Glossary

Confinia has a large vocabulary because it draws hard boundaries between concerns that many systems collapse into one word. These terms are not branding flourishes. They are operational distinctions. This glossary is the canonical vocabulary for the project.

## Core Runtime

### Continuous runtime

The always-on service layer. It monitors sources, wakes on deltas, schedules work, maintains health, publishes state, and keeps the system operational between bounded cycles.

### Bounded mandate

A finite unit of cognition inside the continuous runtime. A mandate operates against an explicit evidence surface, has a concrete objective, and leaves durable artifacts when it is done.

### Mandate program

A reusable bounded-work overlay that changes how the desk should operate for a class of tasks without changing the overall runtime architecture.

### Case

A scoped research problem inside a run. Cases group the relevant packet facts, hypotheses, forum posts, context graph, analysis outputs, and eventual case report.

### Run

One concrete runtime execution under a run ID. A run has a packet, events, artifacts, outputs, and stored state transitions.

### Packet

The structured evidence bundle for a run. It includes market state, indicators, macro, options, position awareness, alpha-lab state, prior memory, and freshness and lineage information.

### Decision gate

The admissibility layer attached to the packet. It answers whether the current evidence surface is fresh enough and safe enough for directional routing, inventory management, or watch-only supervision.

## Research Desk

### Role

A specialist desk function such as scout, skeptic, editor, chief strategist, or memory curator. Roles work from the packet and stored context, not from unlimited freeform exploration.

### Forum

The durable structured conversation surface for a case. Roles emit artifacts, posts, ballots, and decisions into the forum and surrounding state.

### Skeptic

The role that attacks fragile theses, weak deployment implications, weak invalidation logic, and overfit conditioned rules.

### Research editor

The synthesis role that decides whether the desk is converging, blocked, or worth another targeted round.

### Chief strategist

The adjudication role that produces the case-level or run-level decision, ranked proposals, provisional truth, and process findings.

### Memory curator

The role that compounds reusable knowledge while avoiding memory noise. It writes structured durable memory, not generic prose.

## Truth And Calibration

### Truth anchor

The compact state hash attached to packet-derived truth. It links conclusions to the relevant packet state and prevents incompatible old truth from silently contaminating new runs.

### Forecast contract

A machine-settleable prediction emitted by the desk. Forecast contracts are later scored and settled rather than left as vague claims.

### Settlement rule

The explicit machine-readable logic that defines how a forecast contract is later settled.

### Truth scorecard

The aggregated view of forecast-contract outcomes, accuracy, drift, abstention quality, role contribution, and related calibration surfaces.

## Memory And Context

### Memory note

A durable note preserved because it should influence later cycles. Memory notes are intended to be scarce and reusable.

### Docket item

A durable follow-up task or watch item that should persist beyond the current run.

### Context node

A structured knowledge object in the context graph. Examples include a case, hypothesis, process lesson, alpha candidate, scenario run, or publication.

### Context edge

A typed link between context nodes.

### Context family

A recurring structure or grouped pattern in the context graph, used to summarize related knowledge cleanly.

### Context spine

The trimmed graph view loaded for a case or hypothesis so the runtime can reason over the most relevant context rather than the whole store.

## Alpha-Lab

### Alpha-lab

The deterministic empirical substrate. It derives event observations, replays policy variants, scores candidate families, builds sleeves, and publishes live attention surfaces.

### Event observation

A typed market event extracted from event bars and touched levels. Event observations are the atomic empirical inputs for replay.

### Policy evaluation

The deterministic replay result of applying a stop-distance and holding-horizon rule to an event observation.

### Candidate

An event-conditioned strategy idea derived from scored empirical families and predicate search.

### Sleeve

A deployable or supervisable strategy expression derived from a candidate, including promotion state, risk envelope, deployment program, and monitoring contract.

### Attention row

A live registry entry indicating that a sleeve or candidate is close enough or significant enough to deserve monitoring or action.

### Promotion state

The current empirical maturity of a sleeve or candidate, such as `promoted`, `challenger`, `shadow`, `research`, or `retired`.

## Deployment And Operator Surfaces

### Deployment preview

The runtime's proposed supervisory shaping of live sleeves given the current gate, book, position state, regime, and attention rows.

### Deployment book

The operator-approved stage, status, and allowable posture for sleeves. The desk respects the book rather than treating all sleeves as immediately deployable.

### Deployment ladder

The runtime's view of the current sleeve-book stage, approval requirements, and the next operator action that would advance the current deployment posture.

### Operator review

A queued human decision surface. This is where scarce actions are promoted for explicit human approval.

### Control surface

The web view that exposes runtime health, graph state, reviews, sleeves, truth, and recent outputs.

### Operator ping

A deliberately scarce notification for real attention-worthy change.

## Publication And Process Learning

### Process report

The run-level account of how the desk performed, where it improved, and what process findings deserve attention.

### Process publication

A promoted process finding that is specific, evidence-backed, and useful beyond one run.

### Frontier publication

A promoted frontier finding derived from the research exploration lane.
