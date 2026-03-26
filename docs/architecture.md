# Architecture

Confinia is split because the problem is split. A live market system has to stay aware continuously, preserve institutional state durably, reason in bounded units, verify quantitative claims on a substrate that can be replayed later, and keep deployment under explicit supervision. Those jobs do not fit cleanly inside one loop or one medium, so the architecture is organized around a small number of runtime planes and contracts.

At a glance, the runtime is organized like this:

```mermaid
flowchart LR
  subgraph Inputs["Inputs and State"]
    direction TB
    Sources["Structured sources"]
    Packet["Research packet"]
    Gate["Decision gate"]
    Graph["Context graph + memory notes"]
    Truth["Truth anchors + scorecards"]
    Book["Deployment book + review queue"]
    Sources --> Packet --> Gate
    Graph --> Packet
    Truth --> Packet
  end

  subgraph Lab["Alpha-Lab"]
    direction TB
    Replay["Deterministic replay"]
    Sleeves["Candidate families,<br/>sleeves, attention"]
    Replay --> Sleeves
  end

  subgraph Desk["Dynamic Desk"]
    direction TB
    Case["Case + context spine"]
    Roles["Scouts, skeptic,<br/>editor, chief"]
    Findings["Forecast contracts,<br/>process findings"]
    Case --> Roles --> Findings
  end

  subgraph Surfaces["Operator and Publication Surfaces"]
    direction TB
    Preview["Deployment preview"]
    Control["Control surface,<br/>publications, audit outputs"]
    Preview --> Control
  end

  Packet --> Replay
  Packet --> Case
  Gate --> Case
  Sleeves --> Roles
  Findings --> Graph
  Findings --> Truth
  Roles --> Preview
  Book --> Preview
```

The important boundary is between current evidence, bounded cognition, deterministic testing, durable state, and governed deployment. The system stays coherent because those jobs share context without collapsing into the same medium.

## The Design Constraints

Confinia is organized around a handful of constraints that are treated as hard:

1. awareness is continuous, cognition is bounded,
2. current evidence and durable memory serve different jobs,
3. quantitative claims need deterministic empirical verification,
4. deployment remains governed by approval state,
5. operator attention is scarce and should be spent where judgment matters.

Everything downstream is an attempt to satisfy those constraints without smearing them together.

## The Core Contracts

Before looking at subsystems, it helps to identify the runtime contracts that hold the system together.

### Research packet

The packet is the current evidence surface.

It gathers:

- market and indicator state,
- macro and options state,
- position awareness,
- alpha-lab outputs,
- prior memory snapshot,
- freshness and lineage metadata.

The packet exists so each bounded unit of cognition starts from the same explicit base state rather than from an implicit transcript state.

### Decision gate

The decision gate is the admissibility contract attached to the packet.

It decides whether the current evidence surface is:

- blocked,
- monitor only,
- inventory-management only,
- or eligible for fresh directional sponsorship.

This is where source freshness, trade-window coverage, order-book recency, indicator recency, confirmation windows, and position safety are turned into an explicit operational posture.

### Case

A case is the bounded working unit inside the continuous runtime.

A case owns:

- the scoped question,
- relevant hypotheses,
- forum posts and ballots,
- context spine,
- analysis jobs,
- eventual case report.

Cases are what let the runtime stay continuous without letting reasoning sprawl.

### Role contract

Roles are bounded workers with:

- a packet view,
- a case dossier,
- a context spine,
- source policy,
- explicit prompt contract,
- explicit output schema.

This lets Confinia change reasoning policy, output shape, or workflow without treating those as the same thing.

### Alpha-lab payload

Alpha-lab enters the desk as a first-class contract rather than a side channel.

The desk reads alpha-lab as:

- validation state,
- candidate families,
- sleeves,
- attention and focus rows,
- research summaries,
- search diagnostics.

That keeps empirical confidence on a substrate that can be inspected later.

### Truth and memory contracts

Confinia preserves several different kinds of state on purpose:

- truth anchors for evidence-bound conclusions,
- forecast contracts for falsifiable claims,
- context nodes and edges for reusable structure,
- memory notes and docket items for durable lessons and follow-up.

The architecture works because those layers are distinct rather than collapsed.

### Deployment book and preview

Research conclusions do not directly become live action.

Instead, Confinia maintains:

- a deployment book containing approval state and allowed posture,
- a deployment preview containing the current supervisory implication of the evidence surface.

That is the governance bridge between research and capital.

## The Four Planes

The system is easiest to understand as four cooperating planes.

### 1. Inputs and State

This plane is responsible for the evidence surface itself.

It ingests:

- market-core state,
- indicator state,
- macro state,
- options-surface state,
- position-awareness state,
- prior memory and case state,
- alpha-lab state and research outputs.

Its job is not to produce conclusions. Its job is to assemble a usable and auditable present tense.

### 2. The Dynamic Desk

The desk is the exploratory and adjudicative plane.

It:

- opens or wakes cases,
- routes specialist roles,
- preserves disagreement,
- escalates only scarce proposals,
- records forecast contracts,
- writes process findings,
- compounds durable memory.

The desk carries the exploratory part of the system. It can widen, challenge, refine, synthesize, and abstain, but it always does so against bounded artifacts rather than open-ended conversational drift.

### 3. Alpha-Lab

Alpha-lab is the deterministic empirical plane.

It:

- derives event observations from structured market state,
- replays policy variants deterministically,
- scores candidate families,
- builds sleeves and attention surfaces,
- maintains research and study outputs over time.

The architecture depends on the desk and alpha-lab being separate. If the desk also has to invent quantitative confidence, the entire system becomes weaker and harder to evaluate later.

### 4. Operator and Publication Surfaces

The cycle does not end at model output.

It produces durable external surfaces:

- deployment previews,
- operator reviews,
- the control surface,
- scarce notifications,
- publication lanes,
- scorecards and audit packs.

This is where internal work becomes legible institutional state.

## End-to-End Control Flow

In one cycle, the architecture moves through a fixed causal chain:

1. detect a material delta,
2. rebuild the packet,
3. compute admissibility,
4. form or wake cases,
5. run bounded desk work,
6. interpret quantitative claims through alpha-lab,
7. update memory and truth,
8. shape deployment and operator attention,
9. publish and return to watch mode.

The same contracts appear every cycle. That repeatable shape is why the outputs remain inspectable even as the evidence changes.

## Why The Architecture Does Not Collapse Into One Loop

Putting packet assembly, reasoning, memory, empirical validation, deployment, and notifications into one trace saves boundaries up front and loses them later. Confinia keeps them separate because continuous operation turns blurred boundaries into operational failures.

Once those concerns share the same medium:

- stale assumptions become hard to detect,
- durable knowledge becomes noisy,
- quantitative evidence becomes easy to embellish,
- governance state becomes implicit,
- operator trust erodes.

Confinia keeps the boundaries explicit:

- packet for current evidence,
- forum and case artifacts for live bounded work,
- context graph and notes for durable institutional state,
- alpha-lab for deterministic quantitative work,
- deployment book and preview for supervised action.

Those boundaries are what make continuous operation sustainable.

## What Holds The Whole System Together

The architecture is broad, but it stays coherent because a few ideas recur everywhere:

- packetized evidence,
- bounded cognition,
- deterministic empirical grounding,
- explicit truth contracts,
- durable institutional state,
- scarce escalation.

If one of those ideas were removed, the rest of the system would still run, but it would stop being Confinia in the important sense.

## Implementation Map

For readers moving from docs to code, these are the primary architectural anchors:

- `src/confinia/packet.py`
- `src/confinia/truth_anchors.py`
- `src/confinia/storage.py`
- `src/confinia/desk.py`
- `src/confinia/deployment_manager.py`
- `src/confinia/control_plane.py`
- `src/confinia/publisher.py`
- `alpha-lab/src/alpha_lab/candidate_engine.py`
- `alpha-lab/src/alpha_lab/lab_engine.py`
- `alpha-lab/src/alpha_lab/service.py`

## Related Docs

- [Research to Deployment](research-to-deployment.md)
- [Continuous Runtime](runtime.md)
- [Alpha-Lab](alpha-lab.md)
- [Memory, Truth, and Context](memory-truth-context.md)
