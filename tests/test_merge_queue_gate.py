# SPDX-License-Identifier: Apache-2.0
"""The queue gate must fail closed on every incomplete matrix result."""

import itertools
import os
import yaml
import subprocess
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/test.yml"


class MergeQueueGateTests(unittest.TestCase):
    def test_queue_trigger_and_gate_contract(self):
        text = WORKFLOW.read_text()
        self.assertIn("  merge_group:\n    types: [checks_requested]", text)
        gate = text.split("  verification-gate:\n", 1)[1]
        self.assertIn("    name: Robot verification gate\n", gate)
        self.assertIn("    if: always()\n", gate)
        self.assertIn("    needs: [test, verify]\n", gate)
        self.assertIn("TEST_RESULT: ${{ needs.test.result }}", gate)
        self.assertNotIn("REPORT_RESULT", gate)
        self.assertNotIn("SITE_RESULT", gate)
        self.assertIn("VERIFY_RESULT: ${{ needs.verify.result }}", gate)
        self.assertNotIn("continue-on-error", text)
        self.assertNotIn("paths:", text)
        self.assertNotIn("paths-ignore:", text)

    def test_actual_gate_command_rejects_incomplete_results(self):
        command = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]["steps"][0][
            "run"
        ]
        results = ("success", "failure", "cancelled", "skipped", "neutral", "", "unknown")
        for test, verify in itertools.product(results, repeat=2):
            with self.subTest(test=test, verify=verify):
                process = subprocess.run(
                    ["bash", "-eu", "-c", command],
                    env={
                        **os.environ,
                        "EVENT_NAME": "merge_group",
                        "TEST_RESULT": test,
                        "VERIFY_RESULT": verify,
                    },
                    check=False,
                )
                self.assertEqual(process.returncode == 0, (test, verify) == ("success", "success"))


if __name__ == "__main__":
    unittest.main()
