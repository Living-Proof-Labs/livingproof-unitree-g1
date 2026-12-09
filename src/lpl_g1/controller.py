# SPDX-License-Identifier: Apache-2.0
"""The Playground G1 controller from plain numbers: no simulator, no ``mujoco``, no ``torch``.

The pinned ``g1_policy.onnx`` (``pins.json``) runs through :class:`lpl_g1.policy.PolicyRunner`,
configured from ``configurations/playground.json``: control period, action scale, gait,
joint order and target clamps. The default pose is the Playground ``knees_bent`` keyframe's
``qpos[7:]``; a test compares it with the pinned MJCF. The IMU gravity vector comes from the
``orientation_pelvis`` sensor (a ``framequat`` of the ``imu_in_pelvis`` site), which is why
``orientation_pelvis`` is among the sensors the model asks the simulator to return.
"""

from __future__ import annotations

import json
from pathlib import Path

from lpl_g1 import ROOT, RUNTIME_ROOT_ENV
from lpl_g1.pins import load_pins, local, sha256
from lpl_g1.policy import PolicyRunner, PolicySpec, playground_joystick

CONFIGURATION = "playground"
POLICY = "mujoco_playground/experimental/sim2sim/onnx/g1_policy.onnx"
MODEL = "mujoco_playground/_src/locomotion/g1/xmls/g1_mjx_feetonly.xml"
PIN_GROUP = "playground"
BASE_BODY = "pelvis"
KEYFRAME = "knees_bent"

# Model sensors the controller reads (names in g1_mjx_feetonly.xml): the pelvis IMU's
# velocimeter and gyro, and the IMU frame's orientation, from which gravity is computed.
LINVEL_SENSOR = "local_linvel_pelvis"
GYRO_SENSOR = "gyro_pelvis"
ORIENTATION_SENSOR = "orientation_pelvis"
SENSORS = (LINVEL_SENSOR, GYRO_SENSOR, ORIENTATION_SENSOR)

# qpos[7:] of the Playground ``knees_bent`` keyframe (scene_mjx_feetonly_flat_terrain.xml),
# in joint (= actuator) order: legs, waist, left arm, right arm.
KNEES_BENT_POSE = (
    -0.312, 0.0, 0.0, 0.669, -0.363, 0.0,
    -0.312, 0.0, 0.0, 0.669, -0.363, 0.0,
    0.0, 0.0, 0.073,
    0.2, 0.2, 0.0, 0.6, 0.0, 0.0, 0.0,
    0.2, -0.2, 0.0, 0.6, 0.0, 0.0, 0.0,
)  # fmt: skip


def configuration(root: Path = ROOT) -> dict:
    """The Playground configuration profile, read as data."""
    return json.loads((Path(root) / "configurations" / f"{CONFIGURATION}.json").read_text())


def pinned(path: str, root: Path = ROOT) -> tuple[Path, str]:
    """The local path of a pinned Playground file and the sha256 ``pins.json`` records."""
    group = load_pins(root)["groups"][PIN_GROUP]
    return local(PIN_GROUP, path, root), group["files"][path]["sha256"]


def actuators(root: Path = ROOT) -> tuple[str, ...]:
    """Actuator names in policy order (each actuator drives the joint of the same name)."""
    return tuple(configuration(root)["settings"]["gains"]["kp"])


def spec(root: Path = ROOT) -> PolicySpec:
    conf = configuration(root)
    s = conf["settings"]
    joints = list(actuators(root))
    if len(joints) != len(KNEES_BENT_POSE):
        raise ValueError("the configuration's joints do not match the knees_bent pose")
    built = playground_joystick(
        ctrl_dt=s["ctrl_dt_s"],
        joints=joints,
        actuators=joints,
        default_pose=KNEES_BENT_POSE,
        action_scale=s["action_scale"],
        gait_hz=s["gait_hz"],
        gait_offsets=s["gait_offsets_rad"],
        linvel_sensor=s["observation"]["linvel_sensor"],
        gyro_sensor=s["observation"]["gyro_sensor"],
        orientation_sensor=ORIENTATION_SENSOR,
    )
    limits = s["limits"]["target_range_rad"]
    return PolicySpec(**{**built.__dict__, "target_range": [tuple(limits[j]) for j in joints]})


def control_dt_s(root: Path = ROOT) -> float:
    return float(configuration(root)["settings"]["ctrl_dt_s"])


def runner(root: Path = ROOT) -> PolicyRunner:
    """A fresh runner for the pinned policy; refuses a missing or altered policy file."""
    path, digest = pinned(POLICY, root)
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} is missing. Prepare the G1 runtime with "
            f"`python -m lpl_g1.runtime <new directory> --fetch` and set {RUNTIME_ROOT_ENV} "
            "to it."
        )
    if sha256(path) != digest:
        raise RuntimeError(f"{path} does not match its pins.json sha256")
    return PolicyRunner(path, spec(root), control_dt_s(root))
