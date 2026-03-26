# alpha-lab

alpha-lab is the deterministic empirical substrate used by Confinia.

It derives event observations, replays policy variants, scores candidate families, constructs sleeves, and publishes live attention surfaces. It exists so the desk does not have to invent empirical confidence in prose.

## What It Does

- builds policy input sets from market and feature state,
- derives event observations from touched levels,
- replays stop-distance and holding-horizon grids deterministically,
- scores candidate families under bounded predicate search,
- constructs candidates, sleeves, and attention rows,
- writes compact published lab payloads and study outputs.

## Run Once

```bash
uv sync
uv run alpha-lab run-once --config config/alpha_lab.toml
```

## Tests

```bash
uv sync
uv run pytest
```

## Main Outputs

- `var/control_plane/latest_lab.json`
- `var/control_plane/latest_research.json`
- `var/control_plane/hl_alpha_lab_health.json`

## Read More

For the full architectural context, read:

- [root README](../README.md)
- [Alpha-Lab docs](../docs/alpha-lab.md)
- [Architecture docs](../docs/architecture.md)
