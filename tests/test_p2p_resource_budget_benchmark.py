import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "benchmark_p2p_resource_budget.py"


class P2PResourceBudgetBenchmarkTests(unittest.TestCase):
    def test_benchmark_reports_contention_and_zero_final_reservations(self):
        result = subprocess.run(
            [
                sys.executable, str(SCRIPT),
                "--workers", "4",
                "--iterations", "3",
                "--max-items", "1",
                "--max-bytes", "64",
                "--charge-bytes", "16",
                "--hold-yields", "1",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        report = json.loads(result.stdout)
        self.assertEqual(report["attempted"], 12)
        self.assertGreater(report["admitted"], 0)
        self.assertGreater(report["rejected"], 0)
        self.assertLessEqual(report["peak_items_in_use"], 1)
        self.assertLessEqual(report["peak_bytes_in_use"], 64)
        self.assertEqual(report["final_items_in_use"], 0)
        self.assertEqual(report["final_bytes_in_use"], 0)
        self.assertIn("no network I/O", report["scope"])

    def test_benchmark_requires_explicit_workload_parameters(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--workers", result.stderr)


if __name__ == "__main__":
    unittest.main()
