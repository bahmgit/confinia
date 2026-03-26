from __future__ import annotations

import argparse
import json
from pathlib import Path

from .lab_research import run_lab_research
from .config import AlphaLabConfig, load_config
from .sequence_model import save_sequence_model, train_sequence_model_from_frame
from .service import backfill_eval, daemon, run_once, runtime_paths
from .store import AlphaLabStore
from .util import load_json
from .features import build_policy_input_set


def main() -> None:
    parser = argparse.ArgumentParser(prog="alpha-lab")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run-once")
    run.add_argument("--config", required=True)
    run.add_argument("--as-of-ms", type=int)
    run.add_argument("--mode", default="live")

    dae = sub.add_parser("daemon")
    dae.add_argument("--config", required=True)
    dae.add_argument("--max-runtime-seconds", type=int)

    backfill = sub.add_parser("backfill-eval")
    backfill.add_argument("--config", required=True)
    backfill.add_argument("--hours", type=int, required=True)

    research = sub.add_parser("research-run")
    research.add_argument("--config", required=True)
    research.add_argument("--request-json", required=True)
    research.add_argument("--output-json")

    train_sequence = sub.add_parser("train-sequence-model")
    train_sequence.add_argument("--config", required=True)
    train_sequence.add_argument("--as-of-ms", type=int)

    args = parser.parse_args()
    config = load_config(Path(args.config).resolve())
    if args.cmd == "run-once":
        print(json.dumps(run_once(config, as_of_ms=args.as_of_ms, mode=args.mode), indent=2, sort_keys=True))
        return
    if args.cmd == "daemon":
        daemon(config, max_runtime_seconds=args.max_runtime_seconds)
        return
    if args.cmd == "backfill-eval":
        print(json.dumps(backfill_eval(config, hours=args.hours), indent=2, sort_keys=True))
        return
    if args.cmd == "research-run":
        paths = runtime_paths(config)
        runtime = config.runtime
        store = AlphaLabStore(
            paths.state_db,
            busy_timeout_ms=int(runtime["sqlite_busy_timeout_ms"]),
            journal_mode=str(runtime["sqlite_journal_mode"]),
            synchronous=str(runtime["sqlite_synchronous"]),
        )
        try:
            request_payload = load_json(Path(args.request_json).resolve())
            output_path = paths.latest_research_json if args.output_json is None else Path(args.output_json).resolve()
            result = run_lab_research(
                config=config,
                store=store,
                request_payload=request_payload,
                output_path=output_path,
            )
        finally:
            store.close()
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    if args.cmd == "train-sequence-model":
        sequence_cfg = dict(config.sequence_model)
        disabled_sequence_raw = dict(config.raw)
        disabled_sequence_raw["sequence_model"] = {**sequence_cfg, "enabled": False}
        inputs = build_policy_input_set(
            config=AlphaLabConfig(root=config.root, raw=disabled_sequence_raw),
            as_of_ms=args.as_of_ms,
        )
        import pandas as pd

        frame = pd.DataFrame(inputs.feature_rows)
        artifact = train_sequence_model_from_frame(frame, sequence_cfg, as_of_ms=inputs.as_of_ms)
        model_path = config.resolve_path(str(sequence_cfg["model_path"]))
        save_sequence_model(model_path, artifact)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "model_path": str(model_path),
                    "model_signature": artifact.get("model_signature"),
                    "model_id": artifact.get("model_id"),
                    "training": artifact.get("training"),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return


if __name__ == "__main__":
    main()
