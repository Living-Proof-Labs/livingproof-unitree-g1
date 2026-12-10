# SPDX-License-Identifier: Apache-2.0
"""The adapter-driven scenario is the robot's ``drive``, not a vendored simulator runner.

sim-mujoco 5 removed the evidence runner and the vendored scenario catalog (#381).
A repeated trial through the registered MuJoCo backend is livingproof#318.
"""

import importlib.util
import json

from lpl_g1 import ROOT
from lpl_g1.adapter import ROBOT


def test_manifest_still_declares_a_scenario_and_drive_is_the_adapter():
    manifest = json.loads((ROOT / "manifest.json").read_text())
    assert manifest["scenarios"]
    assert callable(ROBOT.drive)


def test_installed_simulator_does_not_vendor_scenarios_or_worlds():
    from importlib.resources import files

    root = files("livingproof_sim_mujoco")
    assert not (root / "scenarios").exists()
    assert not (root / "worlds").exists()
    assert importlib.util.find_spec("livingproof_sim_mujoco.evidence") is None
