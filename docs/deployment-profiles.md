# Deployment Profiles

Confinia now treats deployment posture as an explicit contract instead of assuming one privileged environment.

## Available Profiles

| Profile | Purpose | Data posture | Runtime posture |
| --- | --- | --- | --- |
| `demo` | Explore the stack without a collector DB | File-backed demo packet, file-backed alpha-lab input, seeded alpha-lab outputs | Local-safe, service-light, optional local model runtime |
| `local` | OSS baseline for users integrating their own stack | Explicit provider contracts with Postgres defaults and optional sources disabled | Safer defaults, no guardian/frontier requirement, write-capable lanes not implicitly active |
| `reference_live` | Reference deployment matching the original managed environment | Reference Postgres adapters and live alpha-lab/control-plane wiring | Guardian, frontier, research jobs, and live review posture enabled |

## Materializing A Profile

List the available profiles:

```bash
uv run confinia profiles list
```

Write a profile into your local runtime/config roots:

```bash
uv run confinia profiles init --name demo
uv run confinia profiles init --name local
uv run confinia profiles init --name reference_live
```

The materializer writes:

- `program.toml`
- `data_sources.toml`
- the matching alpha-lab config

It also aligns alpha-lab paths and local runtime roots so the three configs agree on where runtime artifacts live.
For `reference_live`, that alignment preserves the stricter managed assumptions. Fresh materializations will still report missing DSNs and inactive services until you wire the real deployment environment.

## Why This Matters

Before the profile split, the repository exposed one broad reference config and expected users to subtract assumptions from it. That made deployment friction higher than it needed to be.

The new profile model makes the intended posture explicit:

- safe local defaults are not mixed with live-service defaults,
- file-backed demo data is first-class rather than an afterthought,
- the reference deployment remains available without being the default assumption,
- alpha-lab, Confinia, and the data-source contract move together.

## Demo Validation Path

Run alpha-lab on the file-backed demo profile:

```bash
uv run --directory alpha-lab alpha-lab run-once --config config/alpha_lab.demo.toml
```

Then inspect the Confinia-side demo profile:

```bash
uv run confinia doctor --program ops/confinia/profiles/demo/program.toml --format json
```
