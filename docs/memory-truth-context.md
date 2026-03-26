# Memory, Truth, and Context

Most continuously running agent systems eventually fail because the transcript becomes the memory system. Confinia is built against that failure.

The project treats memory, truth, and context as first-class runtime state:

- the packet is the current evidence surface,
- truth anchors tie conclusions to that surface,
- forecast contracts preserve falsifiable claims,
- the context graph stores reusable structure,
- the memory curator compounds durable lessons without clutter.

This page explains that state model.

At a glance, the state layers look like this:

```mermaid
flowchart LR
  subgraph Current["Current Evidence"]
    direction TB
    Packet["Research packet"]
    Gate["Decision gate"]
    Packet --> Gate
  end

  subgraph Working["Bounded Working State"]
    direction TB
    Spine["Context spine"]
    Case["Case + forum"]
    Spine --> Case
  end

  subgraph Durable["Durable Institutional State"]
    direction TB
    Anchors["Truth anchors"]
    Contracts["Forecast contracts + scorecards"]
    Graph["Context graph"]
    Notes["Memory notes + docket"]
    Anchors --> Contracts
    Notes --> Graph
  end

  Packet --> Case
  Gate --> Case
  Packet --> Anchors
  Case --> Contracts
  Case --> Notes
  Graph --> Spine
  Notes --> Spine
```

The key is that packet state, bounded working state, and durable institutional state are different layers with different retention rules, retrieval rules, and truth standards.

## The State Layers

Confinia deliberately separates several kinds of state that many systems collapse together.

| Layer | Purpose | Lifetime | Typical artifacts |
| --- | --- | --- | --- |
| Packet | Current evidence | One run | `research_packet.json`, decision gate |
| Case and forum state | Bounded working conversation | Across related cycles | case dossier, forum posts, ballots |
| Truth contracts | Falsifiable claims tied to evidence | Until settled or invalidated | forecast contracts, scorecards |
| Context graph | Reusable institutional structure | Long-lived | context nodes, edges, family summaries |
| Memory notes and docket | Durable lessons and follow-up | Long-lived | notes, docket items, hypothesis state changes |

The architecture works because these layers are allowed to differ. They do not all need the same retention policy, the same retrieval policy, or the same truth standard.

## Packet First

The research packet is the runtime's short-term working memory.

It is rebuilt from:

- current market and indicator state,
- macro and options state,
- position-awareness state,
- alpha-lab outputs,
- prior scoped memory snapshot,
- freshness and lineage information.

That is what keeps the system from becoming "whatever the transcript currently remembers." Each bounded unit of work begins from an explicit evidence surface rather than conversational inheritance.

## Truth Anchors

Truth in Confinia is provisional and state-bound.

A truth anchor compactly records the relevant packet state that a conclusion depends on. In practice, that includes hashes over surfaces such as:

- position state,
- decision gate,
- indicator state,
- macro state,
- options state,
- alpha-lab state.

If the current anchor materially conflicts with the stored anchor, incompatible truth can be invalidated instead of silently surviving into a changed world.

This does two important things:

1. it prevents stale truth from lingering invisibly,
2. it makes current dependencies explicit.

## Forecast Contracts

Important claims should not evaporate into prose.

Forecast contracts are machine-settleable predictions with:

- a question,
- a prediction,
- a confidence level,
- explicit settlement rules,
- a deadline when relevant,
- role ownership,
- later settlement outcomes.

A representative contract looks like this:

```json
{
  "owner_role": "chief_strategist",
  "contract_kind": "price_threshold",
  "question": "Will PRIMARY close above the trigger level within 24 hours?",
  "prediction": "yes",
  "settlement_basis": "market close versus explicit threshold",
  "settlement_deadline_utc": "2026-03-27T12:00:00Z",
  "confidence": 0.63,
  "settlement_rules": [
    {
      "rule_kind": "price_threshold",
      "subject_scope": "hypothesis",
      "operator": "close_gte",
      "threshold": 101250.0,
      "horizon_hours": 24,
      "market": "spot",
      "symbol": "PRIMARY-USD",
      "interval": "1h"
    }
  ]
}
```

Not every run needs many contracts. When Confinia makes a claim that matters, the claim can later be settled, scored, and used to improve the institution.

## Context Graph

The context graph is the long-term structured memory surface.

It stores typed nodes such as:

- cases,
- hypotheses,
- process lessons,
- failure modes,
- source notes,
- scenario runs,
- alpha candidates,
- alpha sleeves,
- publications.

And it stores typed edges between them.

This is how Confinia keeps reusable institutional structure without pretending every useful memory is a note. Some things are lessons. Some things are relationships. Some things are unresolved threads. The graph preserves those distinctions.

## Context Spine and Retrieval

Confinia rarely needs the whole graph at once.

Instead it builds a scoped context spine for the current case or hypothesis:

- direct relevant nodes,
- related nodes,
- family summaries,
- trimmed graph views for prompting,
- searchable retrieval over context-node text.

The retrieval goal is to load the smallest relevant working set that can still improve the current bounded job.

That is why the system combines:

- typed nodes and edges,
- scoped graph queries,
- family collapse,
- full-text retrieval over node text,
- explicit retrieval attribution.

## Memory Curator

The memory curator protects the quality of institutional memory.

It preserves:

- reusable patterns,
- failure modes worth preventing,
- source reliability notes that should affect later weighting,
- process lessons that should change operation,
- analog links,
- docket items and hypothesis state transitions.

It explicitly avoids clutter. Most runs should not create much durable memory. Only repeat-relevant structure should survive.

This is an important design choice. A system with perfect retention but weak selectivity usually ends up with weak memory.

## Why This State Model Works

Transcript memory fails because it mixes:

- current evidence,
- stale assumptions,
- unresolved argument,
- durable knowledge,
- and final conclusions

into the same medium.

Confinia separates those layers:

- packet for current evidence,
- forum and case artifacts for live bounded work,
- truth anchors and contracts for claims,
- context graph for institutional structure,
- memory notes and docket for durable lessons and follow-up.

That separation is one of the main reasons the system can stay continuous without becoming incoherent.

## Related Docs

- [Architecture](architecture.md)
- [Continuous Runtime](runtime.md)
- [One-Run Walkthrough](one-run-walkthrough.md)
