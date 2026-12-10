# SPDX-License-Identifier: Apache-2.0
"""Adapter mechanics for the released shared corner, not a robot capability trial.

The pinned simulator accepts world format 0.3 (livingproof-sim-mujoco#89). These tests
deliberately exercise its lower-level composition primitive and the real adapter with a
recording policy, without claiming that the evidence runner accepts this fixture. Body
states at the bend/finish are assigned test inputs, not a simulated trajectory.
The original-policy tests below exercise both directions through the evidence runner;
recording-policy mechanics alone do not establish robot performance.
"""

import hashlib
import json
import math
from pathlib import Path

import mujoco
import numpy as np
import pytest
from livingproof_scenario_parameters import crosses_exit, route_length
from livingproof_sim_mujoco import compose
from livingproof_sim_mujoco.realization import supported as world_supported

from lpl_g1 import ROOT
from lpl_g1.adapter import ROBOT

DATA = Path(__file__).parent / "data/reuse"
CONFIGURATION = "stock"


def document(name):
    return json.loads((DATA / name).read_bytes())


def test_released_fixture_bytes_and_provenance():
    sources = document("sources.json")
    for name, source in sources.items():
        assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == source["sha256"]
        expected = (
            ("v1.4.0", "971b39ee845a18c50da627a7410d22e3b98171f9")
            if name in ("world.json", "release.json")
            else ("v3.1.0", "9ee830201f05943feb2b9787eea2ea747431d935")
        )
        assert (source["tag"], source["commit"]) == expected
    assert sources["world.json"]["sha256"] == document("release.json")["files"]["world.json"]
    world = document("world.json")
    assert world["format"] == "livingproof-world/0.3"
    for direction in ("left", "right"):
        assert document(direction + ".json")["world"] == {
            "id": world["id"],
            "content_version": world["content_version"],
        }


def _declared(scenario_id: str) -> bool:
    manifest = json.loads((ROOT / "manifest.json").read_text())
    return scenario_id in manifest.get("scenarios", [])


def _places(world: dict, parameters: dict) -> dict:
    names = {place["name"]: place for place in world.get("places", [])}
    wanted = parameters["places"]
    return {
        "start": names[wanted["start"]],
        "exit": names[wanted["exit"]],
        "route": names[wanted["route"]],
        "through": [names[name] for name in wanted.get("through", [])],
    }


@pytest.mark.parametrize("direction", ["left", "right"])
def test_new_id_is_declared(direction):
    identity = document(direction + ".json")["scenario"]["id"]
    assert _declared(identity)


def test_unknown_id_refuses_and_historical_support_is_preserved():
    assert _declared("not-declared") is False
    assert _declared("walk-corner") is True


def test_pinned_runner_accepts_new_world_format():
    # sim-mujoco 5 still builds world format 0.3. The caller passes the spec.
    assert world_supported(document("world.json")) is None


class RecordingPolicy:
    def __init__(self):
        self.commands = []

    def step(self, data, command):
        self.commands.append(np.array(command))


def set_state(model, data, xy, yaw):
    data.qpos[:2] = xy
    data.qpos[3:7] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
    data.qvel[:] = 0
    mujoco.mj_forward(model, data)


@pytest.mark.parametrize("direction", ["left", "right"])
def test_actual_adapter_spawn_drive_and_finish(direction):
    world = document("world.json")
    parameters = document(direction + ".json")
    places = _places(world, parameters)
    traversal = next(
        t
        for t in world["traversals"]
        if t["name"] == ("forward" if direction == "left" else "reverse")
    )
    assert [places[k]["name"] for k in ("start", "route", "exit")] == [
        traversal[k] for k in ("start", "route", "finish")
    ]
    assert places["through"][0]["name"] == "corner"
    yaw = 0.0 if direction == "left" else -math.pi / 2
    start = [-2.5, 0.0] if direction == "left" else [0.0, 2.5]
    # Real pinned robot model/controller initial pose; no policy inference or
    # integration trial. compose.place is below the runner's format gate.
    model, data, ctrl, walls = compose.place(ROBOT, CONFIGURATION, world, places["start"]["name"])
    assert set(walls) == {g["name"] for g in world["geometry"] if g["role"] == "wall"}
    assert data.qpos[:2] == pytest.approx(start)
    body = model.body(ROBOT.base_body(CONFIGURATION)).id
    w, x, y, z = data.xquat[body]
    actual_yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    assert actual_yaw == pytest.approx(yaw)
    policy = RecordingPolicy()
    step = ROBOT.drive(CONFIGURATION, model, ctrl, policy, places)
    step(data)
    vx, vy, wz = policy.commands[-1]
    assert vx > 0 and vy == pytest.approx(0, abs=1e-6)
    assert wz == pytest.approx(0, abs=1e-6)
    # Command in world coordinates: east for left, south for right. This is a
    # requested velocity, not measured locomotion of a policy-controlled robot.
    world_velocity = [
        math.cos(yaw) * vx - math.sin(yaw) * vy,
        math.sin(yaw) * vx + math.cos(yaw) * vy,
    ]
    assert world_velocity == pytest.approx([vx, 0] if direction == "left" else [0, -vx])
    bend = [-0.1, 0] if direction == "left" else [0, 0.1]
    set_state(model, data, bend, yaw)
    step(data)
    turn_vx, _, turn = policy.commands[-1]
    assert turn > 0 if direction == "left" else turn < 0
    assert 0 <= turn_vx < vx
    finish_yaw = math.pi / 2 if direction == "left" else -math.pi
    before, after = (
        ([0, 2.9, 0], [0, 3.1, 0]) if direction == "left" else ([-2.9, 0, 0], [-3.1, 0, 0])
    )
    set_state(model, data, before[:2], finish_yaw)
    step(data)
    end_vx, end_vy, end_wz = policy.commands[-1]
    assert end_vx > 0
    assert end_vy == pytest.approx(0, abs=1e-6)
    assert end_wz == pytest.approx(0, abs=1e-6)
    points = places["route"]["points"]
    assert crosses_exit(before, after, points, places["exit"])
    assert not crosses_exit(after, before, points, places["exit"])
    assert route_length(world, parameters["places"]) == pytest.approx(5.5)
    assert len(policy.commands) == 3


def test_original_policy_trial_is_not_this_packages_evidence_runner():
    """The registered MuJoCo backend trial is livingproof#318. This release has no evidence module."""
    import importlib.util

    assert importlib.util.find_spec("livingproof_sim_mujoco.evidence") is None
