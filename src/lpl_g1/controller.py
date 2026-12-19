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

import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from lpl_g1 import ROOT, RUNTIME_ROOT_ENV
from lpl_g1.pins import load_pins, local, sha256
from lpl_g1.policy import PolicyRunner, PolicySpec, playground_joystick
from lpl_g1.steering import RANGE_SENSOR_BODY, RANGE_SENSOR_SITES, RANGE_SENSORS, RANGE_SITE_POS

CONFIGURATION = "playground"
POLICY = "mujoco_playground/experimental/sim2sim/onnx/g1_policy.onnx"
MODEL = "mujoco_playground/_src/locomotion/g1/xmls/g1_mjx_feetonly.xml"
# Written under the runtime root. The pinned robot file stays unchanged.
MODEL_DESCRIPTION_DIR = Path(".cache") / "g1-model"
PIN_GROUP = "playground"
BASE_BODY = "pelvis"
KEYFRAME = "knees_bent"

# Model sensors the controller reads (names in g1_mjx_feetonly.xml): the pelvis IMU's
# velocimeter and gyro, and the IMU frame's orientation, from which gravity is computed.
LINVEL_SENSOR = "local_linvel_pelvis"
GYRO_SENSOR = "gyro_pelvis"
ORIENTATION_SENSOR = "orientation_pelvis"
IMU_SENSORS = (LINVEL_SENSOR, GYRO_SENSOR, ORIENTATION_SENSOR)
SENSORS = (*IMU_SENSORS, *RANGE_SENSORS)

# Free-joint pose (x, y, z, quaternion) of the Playground ``knees_bent`` keyframe.
# The keyframe is defined in scene_mjx_feetonly_flat_terrain.xml. The robot MJCF it
# includes has none, so the model description adds this pose in front of the joint angles.
KNEES_BENT_FREE = (0.0, 0.0, 0.755, 1.0, 0.0, 0.0, 0.0)

# qpos[7:] of that keyframe, in joint (= actuator) order: legs, waist, left arm, right arm.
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


def _numbers(values) -> str:
    return " ".join(format(float(value), ".12g") for value in values)


def _described_xml_from_pinned(robot_xml: Path, qpos: str, ctrl: str) -> str:
    """Build the self-contained MJCF adding rangefinder sites/sensors and the keyframe."""
    tree = ET.parse(robot_xml)
    xml_root = tree.getroot()
    xml_dir = robot_xml.parent.resolve()
    for element in xml_root.iter():
        file_attr = element.attrib.get("file")
        if file_attr and not Path(file_attr).is_absolute():
            element.attrib["file"] = (xml_dir / file_attr).resolve().as_posix()

    sensor_body = xml_root.find(f".//body[@name={RANGE_SENSOR_BODY!r}]")
    if sensor_body is None:
        raise ValueError(f"pinned model {robot_xml} has no body named {RANGE_SENSOR_BODY!r}")
    for name, zaxis in RANGE_SENSOR_SITES:
        ET.SubElement(
            sensor_body,
            "site",
            name=name,
            pos=RANGE_SITE_POS,
            zaxis=zaxis,
            size="0.01",
        )

    sensor_block = xml_root.find("sensor")
    if sensor_block is None:
        sensor_block = ET.SubElement(xml_root, "sensor")
    for name, _ in RANGE_SENSOR_SITES:
        ET.SubElement(sensor_block, "rangefinder", name=name, site=name)

    keyframe_block = ET.SubElement(xml_root, "keyframe")
    ET.SubElement(keyframe_block, "key", name=KEYFRAME, qpos=qpos, ctrl=ctrl)

    serialized = ET.tostring(xml_root, encoding="unicode")
    return f"<!-- source: {robot_xml.resolve().as_posix()} -->\n{serialized}\n"


def described_model(root: Path = ROOT) -> tuple[Path, str]:
    """The MJCF a simulator loads: the pinned robot file plus the ``knees_bent`` keyframe.

    The pinned ``g1_mjx_feetonly.xml`` has no keyframes. Playground defines ``knees_bent``
    on the scene that includes that file. This description includes the pinned file and
    adds the keyframe. A simulator that loads the returned path finds the keyframe the
    model names. The description is written under the runtime root. The pinned robot
    file is not copied, and it does not have to be on disk yet.
    """
    robot_xml, _digest = pinned(MODEL, root)
    qpos = _numbers((*KNEES_BENT_FREE, *KNEES_BENT_POSE))
    ctrl = _numbers(KNEES_BENT_POSE)
    if robot_xml.is_file():
        body = _described_xml_from_pinned(robot_xml, qpos, ctrl)
    else:
        body = (
            '<mujoco model="g1">\n'
            f"  <include file={quoteattr(robot_xml.resolve().as_posix())}/>\n"
            "  <keyframe>\n"
            f"    <key name={quoteattr(KEYFRAME)} qpos={quoteattr(qpos)} ctrl={quoteattr(ctrl)}/>\n"
            "  </keyframe>\n"
            "</mujoco>\n"
        )
    raw = body.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path(root) / MODEL_DESCRIPTION_DIR
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{digest}.xml"
    if not dest.is_file() or sha256(dest) != digest:
        temporary = dest.with_suffix(".xml.tmp")
        temporary.write_bytes(raw)
        temporary.replace(dest)
    return dest, digest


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
