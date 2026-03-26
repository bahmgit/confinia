# Research to Deployment

Most of the work in a live research system is measurable: detect change, rebuild evidence, run bounded exploration, replay conditioned behavior, update memory, and publish surfaces. The scarce layer comes later: deciding what survives scrutiny, what should shape deployment, and what deserves the operator.

Confinia is built as a funnel from one layer to the other.

Many systems can explore. Many can backtest. Many can notify. The harder problem is to connect those activities into one disciplined process where each stage leaves behind the right artifacts, the right governance state, and the right surviving outputs.

At a glance, the flow looks like this:

```mermaid
flowchart TD
  Wake["Detect change"] --> Packet["Rebuild packet + decision gate"]
  Packet --> Explore["Open or wake case"]
  Explore --> Challenge["Challenge weak reasoning"]
  Challenge --> Synthesize["Synthesize surviving view"]
  Synthesize --> Test["Interpret through alpha-lab"]
  Test --> Adjudicate["Chief adjudication"]
  Adjudicate --> Deploy["Shape deployment preview"]
  Deploy --> Surface["Surface operator only when warranted"]
  Surface --> Compound["Compound memory, truth, and publications"]

  Adjudicate --> Contracts["Forecast contracts + process findings"]
  Deploy --> Monitor["Monitoring and watch-only posture"]
  Contracts --> Compound
  Monitor --> Compound
```

The sequence is linear on purpose. What branches is not the process itself, but the surviving outputs: watch-only posture, deployment implications, truth contracts, and durable institutional state.

## The Funnel At A Glance

| Stage | Primary artifact or state | What should survive |
| --- | --- | --- |
| Detect change | scheduler journal and wake classification | a justified reason to spend attention |
| Rebuild evidence | research packet and decision gate | the current admissible evidence surface |
| Explore | case dossier, forum posts, hypotheses | widened but still bounded research state |
| Challenge | skeptic report and flaw records | corrected confidence and stronger invalidation logic |
| Synthesize | editor view and narrowed working set | the best surviving line of inquiry |
| Test | alpha-lab state, sleeves, attention, diagnostics | empirical support, challenge, or unresolved gap |
| Adjudicate | chief report and forecast contracts | scarce proposals, monitoring posture, falsifiable claims |
| Shape deployment | deployment preview and review queue | supervised action surface |
| Surface operator | notifications and review items | only attention-worthy change |
| Compound institution | memory, scorecards, publications | durable improvement of the system |

The sections below explain why each stage exists.

## Stage 1: Detect Change

The process begins with a wake-worthy change:

- market movement,
- review deadlines,
- position changes,
- alpha-lab updates,
- other material deltas.

Reality moves continuously. Cognition is scheduled only when the change justifies it.

## Stage 2: Rebuild Evidence

Confinia reconstructs the packet and decision gate.

This does three things:

- freezes the evidence surface for the current bounded work,
- exposes freshness and admissibility explicitly,
- gives every later role the same base state.

Without this stage, the rest of the funnel inherits ambiguity. With it, the rest of the funnel can disagree productively against a known surface.

## Stage 3: Explore

The desk opens or wakes a case and routes specialist roles.

Exploration can include:

- flow,
- options,
- macro,
- portfolio interaction,
- regime,
- external research,
- analysis or lab jobs.

Exploration widens the search only where the expected information gain justifies the cost.

## Stage 4: Challenge

The skeptic attacks:

- fragile thesis structure,
- poor invalidation logic,
- overfit conditioned rules,
- missing context,
- unjustified deployment confidence,
- weak sleeve support,
- bad operator-attention discipline.

This is where the system spends cheap execution on error correction before it spends operator attention or capital.

## Stage 5: Synthesize

The research editor compresses the live desk into a coherent synthesis and decides whether more work would still earn its keep.

This stage exists to prevent two common failures:

- endless dialogue,
- premature closure.

Not every unresolved question deserves another round. Not every first-pass answer deserves to stand. The synthesis stage makes that judgment explicit.

## Stage 6: Test Against Alpha-Lab

Quantitative claims are interpreted against alpha-lab's current substrate:

- validation state,
- candidate families,
- sleeves,
- attention rows,
- search diagnostics,
- research summaries.

This lets the chief distinguish between:

- alpha discovery,
- empirical support,
- unresolved evidence gap,
- deployment implication.

A thoughtful thesis and an empirically ready sleeve are different objects.

## Stage 7: Adjudicate

The chief strategist decides:

- whether there is real action,
- whether the result is watch-only,
- whether there is sleeve or deployment implication,
- whether operator review is required,
- what truth should be recorded,
- which forecast contracts should be issued,
- which process findings deserve preservation or publication.

This is the point where the system turns many bounded contributions into one settled desk view.

## Stage 8: Shape Deployment

Confinia translates the current evidence surface into a governed deployment preview:

- active sleeves,
- weight suggestions,
- hedge directives,
- monitoring watchlist,
- approval requirements,
- book-aware restrictions.

This is the bridge between research and capital supervision. Research can change deployment posture without bypassing approval.

## Stage 9: Surface The Operator

Only scarce outputs should survive to the operator:

- review items,
- explicit pings,
- stage changes,
- material action proposals.

Everything else should become:

- memory,
- monitoring,
- process learning,
- or no-action research.

Operator attention belongs at the leverage layer: review, approval, and responsibility. A continuous system that cannot control interruptions eventually trains the operator to ignore it.

## Stage 10: Compound The Institution

The run leaves behind:

- case reports,
- process reports,
- memory notes,
- context nodes,
- scorecards,
- publications,
- artifacts and dashboards.

That is how a continuous runtime improves over time.

## Why The Funnel Matters

The funnel matters because cheap execution only helps if the outputs remain governable.

Research without challenge turns soft. Challenge without empirical grounding turns argumentative. Empirical grounding without deployment governance stays disconnected from capital. Deployment shaping without scarce operator attention becomes noise.

Confinia connects:

- exploration,
- challenge,
- deterministic testing,
- adjudication,
- deployment shaping,
- and operator attention

into one coherent flow.

It keeps the measurable layer continuous and bounded so judgment, approval, and responsibility can stay scarce and consequential.

That is why the architecture reads more like an institutional operating model than a collection of disconnected agent techniques.

## Related Docs

- [Architecture](architecture.md)
- [Alpha-Lab](alpha-lab.md)
- [One-Run Walkthrough](one-run-walkthrough.md)
