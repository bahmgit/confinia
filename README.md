<p align="center">
  <img src="docs/assets/control-surface.png" alt="Confinia control surface" width="720" />
</p>

<p align="center">
  <a href="#quickstart"><strong>Quickstart</strong></a> &middot;
  <a href="#documentation"><strong>Docs</strong></a> &middot;
  <a href="https://confinia.xyz"><strong>Website</strong></a> &middot;
  <a href="https://github.com/bamhann/confinia"><strong>GitHub</strong></a>
</p>

<p align="center">
  <a href="https://github.com/bamhann/confinia/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache 2.0 License" /></a>
  <a href="https://github.com/bamhann/confinia/stargazers"><img src="https://img.shields.io/github/stars/bamhann/confinia?style=flat" alt="Stars" /></a>
  <a href="https://confinia.xyz"><img src="https://img.shields.io/badge/website-confinia.xyz-0f172a" alt="Website" /></a>
</p>

<h1 align="center"><strong>Confinia</strong></h1>

<h3 align="center">Confinia is an operating system for continuous research, empirical verification, and deployment governance in market decision systems.</h3>

<p align="center">Most of the work in a live market system is measurable: watch state, rebuild evidence, replay conditioned behavior, preserve memory, and keep surfaces current. The scarce layer sits higher: deciding which questions matter, which evidence survives scrutiny, and when a deployment implication is real enough to deserve attention. Confinia is built for that split. It keeps the measurable layer continuous, keeps cognition bounded, keeps quantitative truth outside prose, and keeps the operator close to judgment and capital.</p>

## Live Deployment

An on-chain verifiable live deployment surface for Confinia.

<p align="center">
  <img src="docs/assets/hyperliquid-wallet.png" alt="Confinia live deployment surface via Hyperliquid" width="100%" />
</p>

Direct query via Hyperliquid API.

```bash
curl -s https://api.hyperliquid.xyz/info \
  -H 'Content-Type: application/json' \
  -d '{"type":"portfolio","user":"0x160d4B2B10677F304d2999E6B2FcddEbb612D36f"}'
```

Confinia is closer to an institutional research desk runtime than to an AI trading bot.

A live decision system has two very different jobs. One is continuous and measurable: track markets, rebuild context, preserve state, replay policies, and publish outputs. The other is scarce and consequential: frame the question, judge whether the evidence is real, decide what should count, and take responsibility for deployment. Confinia keeps the first layer running so the second can stay deliberate.

Continuous runtime. Bounded mandates. Deterministic empirical substrate. Scarce operator attention.

## What Confinia Is

Confinia has four primary responsibilities:

- maintain continuous awareness of market state, macro state, options state, position state, and alpha-lab state,
- reconstruct a fresh packetized evidence surface whenever reality changes enough to matter,
- route bounded research work through specialist roles, skepticism, synthesis, and adjudication,
- convert the resulting evidence into deployment previews, operator reviews, truth contracts, memory, and publication surfaces.

Taken together, those responsibilities produce a supervised research runtime rather than a chat interface or a backtesting tool. The output is an inspectable decision surface: current evidence, bounded research, empirical support, deployment implication, and durable state.

## Why This Architecture Becomes Necessary

The architecture follows from the problem. A continuous system can cheaply carry monitoring, packet assembly, replay, and publication. It cannot collapse evidence, memory, empirical verification, and deployment authority into one medium without losing legibility. Once quantitative claims matter and capital remains supervised, the runtime needs distinct contracts for evidence, cognition, truth, and deployment.

- Continuous awareness requires packetized evidence and bounded mandates.
- Quantitative claims that will be revisited later require deterministic replay and machine-settleable forecast contracts.
- Durable institutional memory requires context graphs, scoped context spines, and curated notes.
- Supervised deployment requires a deployment book, explicit approval state, and a current deployment preview.
- Operator trust requires truth invalidation, scorecards, audit packs, and scarce escalation discipline.

Once those constraints are taken seriously, most of Confinia's shape becomes a consequence rather than a preference.

At a glance, the runtime is organized like this:

```mermaid
flowchart LR
  Sources["Structured sources"] --> Packet["Research packet"]
  Memory["Memory, truth, deployment book"] --> Packet
  Packet --> Gate["Decision gate"]
  Packet --> Desk["Dynamic desk"]
  Packet --> Lab["Alpha-Lab"]
  Gate --> Desk
  Lab --> Desk
  Desk --> Preview["Deployment preview"]
  Desk --> Durable["Forecast contracts, memory, scorecards"]
  Preview --> Operator["Operator and publication surfaces"]
  Durable --> Memory
  Memory --> Preview
```

## What Confinia Produces

The system produces durable operational surfaces rather than a single response:

- a research packet with freshness, lineage, and a decision gate,
- case artifacts and role reports from bounded desk work,
- alpha-lab sleeves, attention rows, and deterministic research outputs,
- deployment previews and review-queue items,
- forecast contracts, truth scorecards, and process findings,
- control-plane, publication, and audit surfaces.

A representative run layout looks like this:

```text
var/confinia/runs/<run_id>/
|-- research_packet.json
|-- trigger_report.json
|-- chief_strategist.json
|-- process_report.json
|-- run_manifest.json
|-- cases/
|   `-- <case_slug>/
|       |-- expert_round1.json
|       |-- case_report.json
|       `-- ...
|-- dashboard/
`-- site/
```

The run directory is only part of the story. The runtime also compounds durable state into SQLite: cases, hypotheses, forum posts, context nodes and edges, deployment decisions, open contracts, settled contracts, scorecards, and institutional memory.

## What Makes Confinia Distinct

| Concern | Common failure | Confinia's response |
| --- | --- | --- |
| Runtime shape | One long loop or a pile of cron jobs | Continuous service layer with discrete, bounded cognitive work |
| Working memory | Transcript becomes the system | Fresh research packet plus scoped case dossier and context spine |
| Quantitative claims | Prose outruns evidence | Deterministic alpha-lab replay, candidate scoring, sleeves, and attention |
| Truth over time | Claims disappear into summaries | Truth anchors, forecast contracts, settlement rules, and scorecards |
| Deployment | Recommendations ignore approval state | Book-aware deployment previews and supervisory programs |
| Operator attention | Everything becomes a ping or nothing does | Scarce reviews, explicit escalation thresholds, and watch-only outcomes |

The distinction comes from composition rather than any one component in isolation. Continuous awareness, bounded research, deterministic testing, durable truth, and supervised deployment are held together in one operating model.

## End-to-End Flow

At a high level, one cycle looks like this:

```mermaid
flowchart TD
  Wake["Detect change"] --> Packet["Rebuild packet + decision gate"]
  Packet --> Case["Open or wake case"]
  Case --> Explore["Run bounded desk work"]
  Explore --> Test["Cross-check through alpha-lab"]
  Test --> Decide["Chief adjudication"]
  Decide --> Deploy["Shape deployment preview"]
  Deploy --> Surface["Surface operator only when warranted"]
  Surface --> Compound["Write truth, memory, and publications"]
```

1. Detect a material delta in market state, position state, review obligations, or alpha-lab state.
2. Rebuild the research packet and compute the decision gate.
3. Form or wake the right case.
4. Run bounded exploration, skepticism, synthesis, and chief adjudication.
5. Cross-check quantitative claims against alpha-lab.
6. Write truth, memory, deployment previews, operator reviews, and publications.
7. Return to watch mode until reality changes again.

That flow keeps continuous supervision legible. Each cycle leaves behind evidence, bounded work, empirical support, and a governed deployment implication rather than a stream of prompts.

## Who Confinia Is For

Confinia is for teams or operators who need all of the following at the same time:

- continuous state awareness,
- bounded but repeatable research workflows,
- empirical discipline around quantitative claims,
- deployment shaping without surrendering operator control,
- durable institutional memory and post-hoc scoring.

It is especially well matched to environments where deployment decisions are consequential enough that "agent said so" is not an acceptable standard.

## Who Confinia Is Not For

Confinia is not aimed at:

- casual chart commentary,
- single-shot chat interfaces,
- turnkey retail execution bots,
- systems that do not need durable memory or truth settlement,
- teams unwilling to maintain real data, governance, and runtime infrastructure.

The stack assumes real evidence surfaces and real operating discipline. That is part of the design.

<a id="quickstart"></a>

## Quick Install

```bash
curl -fsSL https://raw.githubusercontent.com/bamhann/confinia/main/scripts/install.sh | bash
```

Works on Linux, macOS, and WSL2. The installer bootstraps `uv`, installs Python 3.11 if needed, clones a managed Confinia checkout, installs both `confinia` and `alpha-lab`, and leaves you at the guided onboarding flow.

`git` must already be installed. Native Windows is not supported; use WSL2.

After installation:

```bash
source ~/.zshrc   # or: source ~/.bashrc
confinia onboard
```

Managed installs can be refreshed later with:

```bash
confinia update
```

## Quickstart From Repo

Approach the repo in this order:

1. Read this README and the architecture docs so the mental model is correct.
2. Validate the runtime surface locally.
3. Run alpha-lab once.
4. Run one Confinia cycle.
5. Inspect the artifacts before attempting long-lived service deployment.

Install the Python environments:

```bash
uv sync
(cd alpha-lab && uv sync)
```

Run the guided onboarding flow:

```bash
uv run confinia onboard
```

The wizard writes `program.toml`, `data_sources.toml`, the runtime env, aligned alpha-lab wiring, and secret refs. Domain-rendered prompt assets are then materialized automatically from the runtime config. It keeps the quickstart path focused on a single supervised desk runtime rather than the full deployment surface.

The onboarding summary prints the exact alpha-lab, preflight, cycle, and optional notifier commands for the generated paths. With the managed defaults, the next steps are:

```bash
uv run confinia preflight
uv run confinia run cycle
```

Inspect the local operator surface:

```bash
uv run confinia control
```

If you enabled Telegram alerts during onboarding, install and start the notifier when you are ready for continuous operator pings:

```bash
uv run confinia services install notifier
uv run confinia services start notifier
```

## Deployment Profiles

Confinia now ships three explicit deployment profiles instead of one implicit reference environment:

- `demo`: file-backed sample data, seeded alpha-lab outputs, and local-safe runtime defaults.
- `local`: safe OSS baseline for users wiring their own collectors and databases.
- `reference_live`: the original reference deployment posture with the stricter runtime assumptions turned back on.

List them from the CLI:

```bash
uv run confinia profiles list
```

Materialize one into your local config/runtime roots:

```bash
uv run confinia profiles init --name demo
uv run confinia profiles init --name local
uv run confinia profiles init --name reference_live
```

The profile materializer writes `program.toml`, `data_sources.toml`, and the matching alpha-lab config together so the three contracts stay aligned.
`reference_live` is intentionally not first-run clean without real DSNs and service wiring; it preserves the stricter managed posture rather than pretending to be a local demo profile.

## Demo Path

Run alpha-lab end to end without a database:

```bash
uv run --directory alpha-lab alpha-lab run-once --config config/alpha_lab.demo.toml
```

Inspect the Confinia-side health view for the demo profile:

```bash
uv run confinia doctor --program ops/confinia/profiles/demo/program.toml --format json
```

The demo profile is intentionally file-backed. It exercises the real packet, alpha-lab, and publication contracts without requiring the reference Postgres collectors.

## Container Demo

Build the repo image and run the alpha-lab demo path in Docker:

```bash
docker compose -f docker-compose.demo.yml up alpha-lab-demo
```

Open an interactive shell in the same image if you want to inspect the repo in-container:

```bash
docker compose -f docker-compose.demo.yml run --rm --profile shell confinia-shell
```

## Tests

Run the Confinia suite from the repository root:

```bash
uv sync
uv run pytest
```

Run the alpha-lab suite separately:

```bash
(cd alpha-lab && uv sync && uv run pytest)
```

## Documentation

Recommended reading order:

- [Architecture](docs/architecture.md)
- [Research to Deployment](docs/research-to-deployment.md)
- [Continuous Runtime](docs/runtime.md)
- [Alpha-Lab](docs/alpha-lab.md)
- [Memory, Truth, and Context](docs/memory-truth-context.md)
- [One-Run Walkthrough](docs/one-run-walkthrough.md)
- [Configuration Surfaces](docs/configuration.md)
- [Glossary](docs/glossary.md)

## Repository Shape

- `src/confinia/`: continuous desk runtime, storage, truth, deployment, control plane, and publishing surfaces
- `alpha-lab/src/alpha_lab/`: deterministic replay, candidate discovery, sleeves, attention, and study outputs
- `ops/confinia/`: prompts, schemas, mandate programs, and configuration seeds
- `docs/`: overview, architecture, operations, and reference docs

## License

Apache-2.0. See [LICENSE](LICENSE).

bahman@confinia.xyz
