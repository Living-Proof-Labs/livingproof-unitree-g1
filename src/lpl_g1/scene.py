# SPDX-License-Identifier: Apache-2.0
"""The Playground G1 scene.

The Playground MJCF is loaded unchanged: its solver options and its feet-only collision
pairs are not touched. This package does not add a world: the simulator adds the
world, its walls and its places. The caller passes that world spec.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import mujoco

from lpl_g1 import ROOT
from lpl_g1.pins import load_pins, local

SCENE = "mujoco_playground/_src/locomotion/g1/xmls/scene_mjx_feetonly_flat_terrain.xml"


@dataclass
class Scene:
    model: mujoco.MjModel
    position_kp: dict[str, float]  # published <position> gains, by actuator name
    ctrlrange: dict[str, tuple[float, float]]


def _actuator_table(model: mujoco.MjModel) -> tuple[dict[str, float], dict[str, tuple]]:
    """Published <position> gains and control ranges, by actuator name."""
    kp, ctrlrange = {}, {}
    for index in range(model.nu):
        name = model.actuator(index).name
        kp[name] = float(model.actuator_gainprm[index][0])
        ctrlrange[name] = tuple(float(value) for value in model.actuator_ctrlrange[index])
    return kp, ctrlrange


def _to_pd_torque(spec: mujoco.MjSpec) -> None:
    """Turn every <position> actuator into a <motor>. Torque limits stay on the joint."""
    for actuator in spec.actuators:
        actuator.set_to_motor()
        actuator.inheritrange = 0
        actuator.ctrllimited = mujoco.mjtLimited.mjLIMITED_FALSE


def build(actuation: str = "pd_torque", root: Path = ROOT) -> Scene:
    """Compile the robot scene. ``pd_torque`` turns every <position> actuator into a <motor>."""
    load_pins(root)
    spec = mujoco.MjSpec.from_file(str(local("playground", SCENE, root)))
    position_kp, ctrlrange = _actuator_table(spec.compile())
    if actuation == "pd_torque":
        _to_pd_torque(spec)
    elif actuation != "position":
        raise ValueError(f"unknown actuation {actuation!r}")
    return Scene(spec.compile(), position_kp, ctrlrange)
