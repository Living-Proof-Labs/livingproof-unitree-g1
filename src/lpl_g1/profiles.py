# SPDX-License-Identifier: Apache-2.0
"""Robot and configuration profiles (robot-capability-specs v2.3.0), validated against
the pinned schemas, and the runner spec built from the selected configuration."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path

import numpy as np
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from lpl_g1 import ROOT
from lpl_g1.pins import load_pins, local, sha256
from lpl_g1.policy import ObsTerm, PolicySpec
from lpl_g1.scene import Scene

SCHEMAS = {
    "robot": "specs/robots/robot-profile.schema.json",
    "configuration": "specs/robots/configuration-profile.schema.json",
    "manifest": "specs/robots/run-manifest.schema.json",
    "robot_manifest": "specs/robots/robot-manifest.schema.json",
}


class Unsupported(Exception):
    """The named configuration is not one this robot offers; ``precondition`` names the check."""

    def __init__(self, precondition: str, detail: str):
        super().__init__(f"{precondition}: {detail}")
        self.precondition, self.detail = precondition, detail


def validate(kind: str, document: dict, root: Path = ROOT) -> None:
    loaded = {k: json.loads(local("specs", v, root).read_text()) for k, v in SCHEMAS.items()}
    registry = Registry().with_resources(
        (s["$id"], Resource.from_contents(s)) for s in loaded.values()
    )  # resolve cross-schema $refs from the pinned files, never the network
    validator = Draft202012Validator(loaded[kind], registry=registry)
    errors = sorted(validator.iter_errors(document), key=str)
    if errors:
        raise ValueError(
            f"{kind} does not match {SCHEMAS[kind]}: "
            + "; ".join(
                f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors[:5]
            )
        )


def robot(root: Path = ROOT) -> dict:
    doc = json.loads((root / "robot.json").read_text())
    validate("robot", doc, root)
    return doc


def configuration_path(name: str, root: Path = ROOT) -> Path:
    offered = {c["name"]: c["path"] for c in robot(root)["configurations"]}
    if name not in offered:
        raise Unsupported(
            "configuration_offered", f"{name!r} is not in robot.json {sorted(offered)}"
        )
    return root / offered[name]


def configuration(name: str, root: Path = ROOT) -> tuple[dict, str]:
    """The configuration profile and the sha256 of its file bytes."""
    path = configuration_path(name, root)
    doc = json.loads(path.read_text())
    validate("configuration", doc, root)
    if doc["name"] != name or doc["robot"] != robot(root)["id"]:
        raise ValueError(f"{path} names {doc['robot']}/{doc['name']}, expected {name}")
    return doc, sha256(path)


def artifact_path(pin: dict, root: Path = ROOT) -> Path:
    """The pins.json file matching a profile's pinned artifact; checks commit and sha256."""
    for group, g in load_pins(root)["groups"].items():
        if pin["repo"].endswith(g["repository"]) and pin["path"] in g["files"]:
            if g["commit"] != pin["commit"] or g["files"][pin["path"]]["sha256"] != pin["sha256"]:
                raise ValueError(f"{pin['path']}: profile pin differs from pins.json")
            path = local(group, pin["path"], root)
            if sha256(path) != pin["sha256"]:
                raise RuntimeError(
                    f"{path} sha256 mismatch; run uv run pytest (its session fixture fetches the pins)"
                )
            return path
    raise KeyError(f"{pin['repo']} {pin['path']} is not in pins.json")


@dataclass
class Controller:
    configuration: dict
    sha256: str
    policy_path: Path
    spec: PolicySpec
    initial_qpos: np.ndarray  # full qpos, base at the origin; spawn pose applied later


def controller(
    name: str, scene: Scene, root: Path = ROOT, actuation: str = "pd_torque"
) -> Controller:
    """Runner spec for one configuration; gains and limits come from the profile.

    ``actuation="position"`` (Playground only) drives the MJCF <position> actuators instead,
    used to show the in-step torque PD reproduces them."""
    conf, digest = configuration(name, root)
    s = conf["settings"]
    path = artifact_path(conf["controller"]["artifact"], root)
    model = scene.model
    qpos = model.key_qpos[model.key(s["initial_keyframe"]).id].copy()
    dt = float(model.opt.timestep)
    by_joint = {
        model.joint(model.actuator_trnid[i][0]).name: model.actuator(i).name
        for i in range(model.nu)
    }
    if s["adapter"] == "playground_joystick":
        joints = list(by_joint)
        gains, limits = s["gains"], s["limits"]
        spec = _playground_spec(
            physics_dt=dt,
            ctrl_dt=s["ctrl_dt_s"],
            joints=joints,
            actuators=[by_joint[j] for j in joints],
            default_pose=[qpos[model.joint(j).qposadr[0]] for j in joints],
            action_scale=s["action_scale"],
            gait_hz=s["gait_hz"],
            gait_offsets=s["gait_offsets_rad"],
            linvel_sensor=s["observation"]["linvel_sensor"],
            gyro_sensor=s["observation"]["gyro_sensor"],
            imu_site=s["observation"]["imu_site"],
            actuation=actuation,
            kp=[gains["kp"][j] for j in joints] if actuation == "pd_torque" else (),
            kd=[gains["kd"][j] for j in joints] if actuation == "pd_torque" else (),
            target_range=[tuple(limits["target_range_rad"][j]) for j in joints],
        )
    elif s["adapter"] == "rl_gym":
        if actuation != "pd_torque":
            raise ValueError("the rl_gym controller is a torque PD controller")
        legs, arms = s["leg_joints"], s["arm_waist_joints"]
        spec = _stock_spec(
            s["deploy"],
            physics_dt=dt,
            joints=legs,
            actuators=[by_joint[j] for j in legs],
            hold_joints=arms,
            hold_actuators=[by_joint[j] for j in arms],
            gait_period=s["gait_period_s"],
            first_tick=s["first_tick"],
        )
        for joint, target in zip(arms, s["deploy"]["arm_waist_target"]):
            qpos[model.joint(joint).qposadr[0]] = target
    else:
        raise ValueError(f"unknown adapter {s['adapter']!r}")
    qpos[0:2] = 0.0
    return Controller(conf, digest, path, spec, qpos)


def joint_dofs(model) -> tuple[np.ndarray, np.ndarray]:
    """qpos and qvel addresses of every hinge joint."""
    import mujoco

    hinge = [
        joint
        for joint in range(model.njnt)
        if int(model.jnt_type[joint]) == int(mujoco.mjtJoint.mjJNT_HINGE)
    ]
    return model.jnt_qposadr[hinge], model.jnt_dofadr[hinge]


def _decimation(control_dt: float, physics_dt: float) -> int:
    steps = round(control_dt / physics_dt)
    if not math.isclose(steps * physics_dt, control_dt):
        raise ValueError("the control period is not a whole number of physics steps")
    return steps


def _playground_spec(
    *,
    physics_dt: float,
    ctrl_dt: float,
    joints,
    actuators,
    default_pose,
    action_scale: float,
    gait_hz: float,
    gait_offsets,
    linvel_sensor: str,
    gyro_sensor: str,
    imu_site: str,
    actuation: str,
    kp,
    kd,
    target_range,
) -> PolicySpec:
    """Playground joystick observation. Gravity is the IMU site frame, as the publisher reads it."""
    decimation = _decimation(ctrl_dt, physics_dt)
    return PolicySpec(
        joints=list(joints),
        actuators=list(actuators),
        default_pose=list(default_pose),
        action_scale=action_scale,
        decimation=decimation,
        first_tick=decimation - 1,  # the publisher acts when counter % n == 0 after counter += 1
        obs=[
            ObsTerm("sensor", linvel_sensor),
            ObsTerm("sensor", gyro_sensor),
            ObsTerm("gravity", imu_site),
            ObsTerm("command"),
            ObsTerm("joint_pos"),
            ObsTerm("joint_vel"),
            ObsTerm("last_action"),
            ObsTerm("phase"),
        ],
        gait_hz=gait_hz,
        gait_offsets=list(gait_offsets),
        phase_order="cos_sin",
        actuation=actuation,
        kp=list(kp),
        kd=list(kd),
        target_range=list(target_range),
    )


def _stock_spec(
    deploy: dict,
    *,
    physics_dt: float,
    joints,
    actuators,
    hold_joints,
    hold_actuators,
    gait_period: float,
    first_tick: int,
) -> PolicySpec:
    """unitree_rl_gym deploy observation. Numbers stay in the configuration's deploy block."""
    count = int(deploy["num_actions"])
    if len(joints) != count or len(actuators) != count:
        raise ValueError(f"num_actions is {count}; got {len(joints)} joints")
    decimation = _decimation(float(deploy["control_dt"]), physics_dt)
    targets, kps, kds = (
        deploy[key] for key in ("arm_waist_target", "arm_waist_kps", "arm_waist_kds")
    )
    if not (len(hold_joints) == len(hold_actuators) == len(targets)):
        raise ValueError("hold joints must match arm_waist_target")
    hold = [
        (joint, actuator, float(target), float(kp), float(kd))
        for joint, actuator, target, kp, kd in zip(hold_joints, hold_actuators, targets, kps, kds)
    ]
    rate = 1.0 / gait_period
    first = 2 * math.pi * rate * float(deploy["control_dt"])
    spec = PolicySpec(
        joints=list(joints),
        actuators=list(actuators),
        default_pose=[float(value) for value in deploy["default_angles"]],
        action_scale=float(deploy["action_scale"]),
        decimation=decimation,
        obs=[
            ObsTerm("base_angvel", scale=float(deploy["ang_vel_scale"])),
            ObsTerm("gravity", "body:" + deploy.get("imu_body", "pelvis")),
            ObsTerm("command", scale=[float(value) for value in deploy["cmd_scale"]]),
            ObsTerm("joint_pos", scale=float(deploy["dof_pos_scale"])),
            ObsTerm("joint_vel", scale=float(deploy["dof_vel_scale"])),
            ObsTerm("last_action"),
            ObsTerm("phase"),
        ],
        gait_hz=rate,
        gait_offsets=[math.remainder(first, 2 * math.pi)],
        phase_order="sin_cos",
        actuation="pd_torque",
        kp=[float(value) for value in deploy["kps"]],
        kd=[float(value) for value in deploy["kds"]],
        hold=hold,
        first_tick=first_tick,
    )
    if 9 + 3 * count + 2 != int(deploy["num_obs"]):
        raise ValueError("num_obs does not match the rl_gym observation layout")
    return spec
