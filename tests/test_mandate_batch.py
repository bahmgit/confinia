from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from confinia.mandate_batch import run_mandate_batch


class MandateBatchTests(unittest.TestCase):
    def test_run_mandate_batch_writes_results_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "batch.jsonl"
            output_path = root / "results.jsonl"
            runtime_path = root / "runtime.toml"
            data_sources_path = root / "data_sources.toml"
            runtime_path.write_text("", encoding="utf-8")
            data_sources_path.write_text("", encoding="utf-8")
            input_path.write_text(
                "\n".join(
                    [
                        json.dumps({"label": "a", "run_id_prefix": "batch-a"}),
                        json.dumps({"label": "b", "run_id_prefix": "batch-b"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            calls = []

            def fake_run_mandate(**kwargs):
                calls.append(kwargs["run_id_prefix"])
                return str(root / "runs" / f"{kwargs['run_id_prefix']}_001")

            with patch("confinia.mandate_batch.run_mandate", side_effect=fake_run_mandate):
                payload = run_mandate_batch(
                    runtime_program_path=runtime_path,
                    data_sources_path=data_sources_path,
                    input_path=input_path,
                    output_path=output_path,
                )

            self.assertEqual(payload["completed_count"], 2)
            self.assertTrue(output_path.exists())
            checkpoint = output_path.with_suffix(output_path.suffix + ".checkpoint.json")
            self.assertTrue(checkpoint.exists())
            rows = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([row["status"] for row in rows], ["completed", "completed"])
            self.assertEqual(calls, ["batch-a", "batch-b"])


if __name__ == "__main__":
    unittest.main()
