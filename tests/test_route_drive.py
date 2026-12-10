# SPDX-License-Identifier: Apache-2.0
"""The adapter's ``drive`` command along a route (robot-capability-specs#40, 11b).

sim-mujoco 5 does not run the old evidence runner or vendor scenario files. A full
trial with the registered MuJoCo backend is livingproof#318. These tests keep the
command law and check that ``drive`` is what the manifest's no-command scenario uses.
This file names the declared scenarios, so it is on the scenario-neutral allowlist.
"""

import importlib.util
import json

import numpy as np
import pytest

from lpl_g1 import ROOT, route
from lpl_g1.adapter import ROBOT


def test_manifest_declares_walk_corner_and_the_adapter_drives():
    assert json.loads((ROOT / "manifest.json").read_text())["scenarios"] == [
        "walk-hallway",
        "walk-corner",
        "walk-corner-left",
        "walk-corner-right",
    ]
    assert callable(ROBOT.drive)


def _straight_then_left():
    return route._route([[-3.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 3.0, 0.0]])


def test_on_a_straight_route_the_command_is_forward_only():
    xy, arc = _straight_then_left()
    vx, vy, wz = route.command(xy, arc, np.array([-2.5, 0.0]), 0.0)
    assert vx == pytest.approx(route.SPEED) and vy == pytest.approx(0.0) and wz == 0.0


def test_at_a_left_turn_the_command_turns_left_and_slows():
    xy, arc = _straight_then_left()
    vx, _, wz = route.command(xy, arc, np.array([-0.1, 0.0]), 0.0)
    assert wz > 0.0 and vx < route.SPEED


def test_off_the_route_the_command_steps_back_toward_it():
    xy, arc = _straight_then_left()
    _, vy, _ = route.command(xy, arc, np.array([-2.0, 0.2]), 0.0)
    assert -route.CROSS_MAX <= vy < 0.0  # the route is to the robot's right


def test_commands_stay_inside_the_published_command_range():
    stock = json.loads((ROOT / "configurations/stock.json").read_text())
    vx_max, vy_max, wz_max = stock["settings"]["deploy"]["max_cmd"]
    assert route.SPEED <= vx_max and route.CROSS_MAX <= vy_max and route.YAW_RATE_MAX <= wz_max


def test_the_simulator_no_longer_vendors_the_scenario_runner():
    """A full registered-backend trial is livingproof#318, not this package."""
    for name in ("evidence", "walk"):
        assert importlib.util.find_spec(f"livingproof_sim_mujoco.{name}") is None
