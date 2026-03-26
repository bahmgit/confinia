# Continuous Runtime

Confinia stays alive between decisions because the measurable layer of the problem is continuous. Markets move, sources age, reviews come due, empirical state changes, and services fail whether or not a human is looking. The runtime carries that continuous burden so cognition can remain bounded and operator attention can stay concentrated on judgment, review, and deployment.

This page is about that long-lived operating layer rather than the research thesis or the deterministic substrate in isolation.

## What "Continuous" Means Here

Continuous here means state continuity, not unbounded reasoning.

It means:

- services stay alive,
- state continuity is preserved,
- health is observable,
- cases can wake again,
- due reviews are not forgotten,
- publication and control surfaces stay current.

Awareness remains continuous. Cognition is scheduled into bounded work.

## The Runtime Responsibilities

The continuous layer is responsible for:

- watching structured sources and service health,
- deciding when a new cycle is justified,
- rebuilding the current evidence surface,
- routing bounded work into the right case,
- settling asynchronous work back into the run state,
- publishing operator and institutional surfaces,
- keeping the system inspectable while it is running.

If the architecture page explains why the system is split, this page explains how that split behaves over time.

## Service Topology

Several concerns are long-lived and operationally distinct, so the runtime is multi-service by design.

At minimum, the service surface includes:

- the desk cycle,
- alpha-lab,
- async research-job workers,
- guardian or health-monitoring processes,
- control-plane and publication outputs,
- optional notifier surfaces,
- optional frontier exploration.

Separate services keep ownership explicit across concerns that would otherwise blur together inside one opaque process.

## What The Runtime Watches

The runtime can wake because of:

- packet freshness changes,
- price or spread movement,
- options-surface movement,
- position-state changes,
- due reviews on cases, hypotheses, or docket items,
- queued or completed research jobs,
- alpha-lab updates,
- operator-review backlog,
- service health degradation.

These are supervisory triggers. The runtime wakes for changes in state, not for activity for its own sake.

## Wake, Rebuild, Decide

When the runtime wakes, it does not immediately ask a role what to do.

It first reconstructs the evidence surface:

- current market state,
- current indicators,
- current macro and options state,
- current position awareness,
- prior scoped memory,
- current alpha-lab outputs,
- freshness and lineage metadata.

From there it computes the decision gate, which determines whether the system is blocked, monitor only, inventory-management only, or eligible for fresh directional routing.

The runtime decides what kind of work is legitimate before it starts the work.

## Cases And Mandates

The runtime stays coherent by routing work through cases and mandates.

A case is the persistent research object that can wake again when reality changes. It carries the relevant hypotheses, forum history, context spine, and prior outputs.

A mandate is the explicit bounded task surface for the current round of work. It defines what the system is trying to answer now, against what evidence surface, and under what workflow overlay.

Together they let the runtime preserve continuity without pretending that every new question belongs inside one conversation.

## Bounded Desk Work Inside The Runtime

Once a case is active, the runtime routes bounded work through the desk:

- domain scouts,
- skeptic,
- research editor,
- chief strategist,
- memory curator,
- optional external or analysis lanes.

These roles work from the packet, case dossier, context spine, forum state, and approved source policy. The boundary keeps the research surface legible and the runtime governable.

## Asynchronous Lanes

Not all useful work should block the main cycle.

The runtime supports asynchronous sidecars for:

- external research,
- bounded analysis jobs,
- alpha-lab research jobs,
- later run settlement once async work completes,
- frontier exploration over completed runs.

This matters because some corroboration is valuable but does not belong on the critical path of the primary supervisory loop.

The runtime therefore has two obligations:

- finish the current bounded decision cleanly,
- reconcile later evidence back into the stored run state without losing legibility.

## Memory, Truth, And Deployment Are Runtime Concerns

Confinia treats the following as runtime state, not convenience features:

- active cases,
- active hypotheses,
- docket items,
- memory notes,
- context nodes and edges,
- open and settled forecast contracts,
- truth scorecards,
- deployment sleeves and deployment decisions,
- operator reviews.

That is why the system can remain continuous without becoming incoherent. It is not relying on a prompt window to remember what matters.

## Control Surface And Publications

The control surface exists because a continuous system has to remain legible while it is alive.

<p align="center">
  <img src="assets/control-surface.png" alt="Confinia control surface" width="100%" />
</p>

The operator can inspect:

- runtime health,
- services and source status,
- active and recent runs,
- cases and hypotheses,
- sleeves and deployment state,
- open contracts and scorecards,
- review queues,
- institutional graph state.

The runtime can also publish:

- site payloads,
- published reports,
- process publications,
- frontier publications,
- audit packs,
- control-plane payloads.

This is one reason Confinia feels more like a desk runtime than a request-response application. It maintains an institution while it runs.

## Notifications

Operator attention is scarce and should be spent where judgment matters.

The operator should be interrupted for:

- real action proposals,
- actual position or deployment-stage changes,
- explicit review requests,
- material failures,
- rare operator pings.

They should not be interrupted because the system completed another internal cycle. A strong no-action outcome can still be valuable research without deserving the operator's phone.

## What The Runtime Is Not

The runtime is not an execution robot, an endless transcript, or a pile of unrelated cron jobs. It is continuous because attention, supervision, and state continuity are continuous problems.

## Key Commands

Validate the runtime surface:

```bash
uv run confinia preflight \
  --program ops/confinia/config/program.toml \
  --data-sources ops/confinia/config/data_sources.toml
```

Run the always-on desk daemon:

```bash
uv run confinia run daemon \
  --program ops/confinia/config/program.toml \
  --data-sources ops/confinia/config/data_sources.toml
```

Inspect services:

```bash
uv run confinia services status \
  --program ops/confinia/config/program.toml
```

Open the control surface:

```bash
uv run confinia control \
  --program ops/confinia/config/program.toml
```

## Related Docs

- [Architecture](architecture.md)
- [Research to Deployment](research-to-deployment.md)
- [One-Run Walkthrough](one-run-walkthrough.md)
