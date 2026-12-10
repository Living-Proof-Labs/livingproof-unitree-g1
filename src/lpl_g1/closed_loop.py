# SPDX-License-Identifier: Apache-2.0
"""Step a published G1 controller on a MuJoCo model.

sim-mujoco 5.x loads a model and steps physics. It does not own a robot policy.
This module is the robot's closed loop: one physics step, the published observation,
and either position targets or the in-step torque PD. The provider in ``lpl_g1.robot``
does not import it; a simulator calls ``control`` instead of stepping here.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
import math
import os
import sys
from pathlib import Path

import mujoco
import numpy as np

from lpl_g1.policy import OnnxBackend, PolicyError, PolicySpec

# Same dispatch the published stock evidence used, so a TorchScript policy does not
# follow the host CPU. Set before torch is imported.
_CPU = {"MKL_ENABLE_INSTRUCTIONS": "SSE4_2", "ATEN_CPU_CAPABILITY": "avx2"}


def pin_cpu() -> None:
    """Pin torch's CPU kernels. Refuse if torch was already imported on another dispatch."""
    stale = "torch" in sys.modules and any(
        os.environ.get(key) != value for key, value in _CPU.items()
    )
    if stale:
        raise RuntimeError(
            "torch was imported before the G1 CPU dispatch was pinned "
            f"({', '.join(f'{key}={value}' for key, value in _CPU.items())})"
        )
    os.environ.update(_CPU)


class _TorchBackend:
    """TorchScript on CPU. ``reset`` reloads the module so an LSTM starts from its file."""

    def __init__(self, path: Path):
        pin_cpu()
        import torch

        torch.set_num_threads(1)
        self._torch, self._path = torch, path
        self.input_size = None
        self.reset()

    def reset(self) -> None:
        self._module = self._torch.jit.load(str(self._path), map_location="cpu").eval()

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        with self._torch.no_grad():
            out = self._module(self._torch.from_numpy(obs).unsqueeze(0))
        return out.numpy().reshape(-1)


def _backend(path: Path, input_name: str, output_name: str | None):
    if path.suffix in (".pt", ".jit"):
        return _TorchBackend(path)
    return OnnxBackend(path, input_name, output_name)


class OnnxPolicy:
    """Bind a published policy to a MuJoCo model. ``step`` advances one physics step."""

    def __init__(self, model: mujoco.MjModel, policy_path: str | Path, spec: PolicySpec):
        self.model, self.spec = model, spec
        n = len(spec.joints)
        if not (len(spec.actuators) == len(spec.default_pose) == n):
            raise PolicyError("joints, actuators and default_pose must have the same length")
        if spec.decimation < 1:
            raise PolicyError("decimation must be >= 1")
        if spec.first_tick < 0:
            raise PolicyError("first_tick must be >= 0")
        if spec.actuation not in ("position", "pd_torque"):
            raise PolicyError(f"unknown actuation {spec.actuation!r}")
        if spec.phase_order not in ("cos_sin", "sin_cos"):
            raise PolicyError(f"unknown phase_order {spec.phase_order!r}")
        torque = spec.actuation == "pd_torque"
        if torque and not (len(spec.kp) == len(spec.kd) == n):
            raise PolicyError("pd_torque needs kp and kd for every policy joint")
        if not torque and spec.hold:
            raise PolicyError("hold joints need actuation='pd_torque'")
        self._qpos, self._qvel, self._act = [], [], []
        joints = list(spec.joints) + [hold[0] for hold in spec.hold]
        actuators = list(spec.actuators) + [hold[1] for hold in spec.hold]
        for joint, actuator in zip(joints, actuators):
            joint_id = self._id(mujoco.mjtObj.mjOBJ_JOINT, joint)
            actuator_id = self._id(mujoco.mjtObj.mjOBJ_ACTUATOR, actuator)
            if int(model.jnt_type[joint_id]) not in (
                int(mujoco.mjtJoint.mjJNT_HINGE),
                int(mujoco.mjtJoint.mjJNT_SLIDE),
            ):
                raise PolicyError(f"joint {joint!r} is not a hinge or slide joint")
            if model.actuator_trnid[actuator_id][0] != joint_id:
                raise PolicyError(f"actuator {actuator!r} does not drive joint {joint!r}")
            if torque and not self.is_motor_actuator(model, actuator_id):
                raise PolicyError(f"actuator {actuator!r} is not a motor; pd_torque writes torque")
            if not torque and not self.is_position_actuator(model, actuator_id):
                raise PolicyError(
                    f"actuator {actuator!r} is not a position actuator; the PD must run "
                    "inside mj_step"
                )
            self._qpos.append(model.jnt_qposadr[joint_id])
            self._qvel.append(model.jnt_dofadr[joint_id])
            self._act.append(actuator_id)
        self.n = n
        self.default_pose = np.asarray(spec.default_pose, dtype=np.float64)
        self._kp = np.array(list(spec.kp) + [hold[3] for hold in spec.hold], dtype=np.float64)
        self._kd = np.array(list(spec.kd) + [hold[4] for hold in spec.hold], dtype=np.float64)
        if spec.target_range and len(spec.target_range) != n:
            raise PolicyError("target_range needs one (low, high) per policy joint")
        limits = np.asarray(spec.target_range, dtype=np.float64).reshape(-1, 2)
        self._lo, self._hi = (limits[:, 0], limits[:, 1]) if len(limits) else (-np.inf, np.inf)
        self._hold_target = np.array([hold[2] for hold in spec.hold], dtype=np.float64)
        self._free = next(
            (
                index
                for index in range(model.njnt)
                if int(model.jnt_type[index]) == int(mujoco.mjtJoint.mjJNT_FREE)
            ),
            None,
        )
        self.action_scale = np.broadcast_to(
            np.asarray(spec.action_scale, dtype=np.float64), (n,)
        ).copy()
        self.backend = _backend(Path(policy_path), spec.input_name, spec.output_name)
        want = self.backend.input_size
        self.frame_size = sum(self._term_size(term) for term in spec.obs)
        size = self.frame_size * spec.history
        if want is not None and want != size:
            raise PolicyError(
                f"observation spec gives {self.frame_size} x {spec.history} history = "
                f"{size}, ONNX input expects {want}"
            )
        if want is None:
            try:
                probe = self.backend(np.zeros(size, dtype=np.float32))
            except Exception as error:
                raise PolicyError(f"policy rejects a {size}-value observation: {error}") from error
            if probe.shape != (n,):
                raise PolicyError(f"policy returns {probe.shape[0]} actions, spec has {n} joints")
            self.backend.reset()
        self.policy_dt = spec.decimation * model.opt.timestep
        self.reset()

    @staticmethod
    def is_position_actuator(model: mujoco.MjModel, actuator_id: int) -> bool:
        """gain kp, bias [0, -kp, -kv]: MuJoCo's <position> actuator."""
        kp = model.actuator_gainprm[actuator_id][0]
        return (
            int(model.actuator_gaintype[actuator_id]) == int(mujoco.mjtGain.mjGAIN_FIXED)
            and int(model.actuator_biastype[actuator_id]) == int(mujoco.mjtBias.mjBIAS_AFFINE)
            and int(model.actuator_dyntype[actuator_id]) == int(mujoco.mjtDyn.mjDYN_NONE)
            and kp > 0
            and math.isclose(model.actuator_biasprm[actuator_id][1], -kp)
        )

    @staticmethod
    def is_motor_actuator(model: mujoco.MjModel, actuator_id: int) -> bool:
        """gain 1, no bias: MuJoCo's <motor> actuator (ctrl is torque)."""
        return (
            int(model.actuator_gaintype[actuator_id]) == int(mujoco.mjtGain.mjGAIN_FIXED)
            and int(model.actuator_biastype[actuator_id]) == int(mujoco.mjtBias.mjBIAS_NONE)
            and int(model.actuator_dyntype[actuator_id]) == int(mujoco.mjtDyn.mjDYN_NONE)
            and model.actuator_gainprm[actuator_id][0] == 1.0
        )

    def _id(self, kind, name: str) -> int:
        found = mujoco.mj_name2id(self.model, kind, name)
        if found < 0:
            raise PolicyError(f"model has no {name!r}")
        return found

    def _term_size(self, term) -> int:
        n = len(self.spec.joints)
        if term.kind == "sensor":
            return int(self.model.sensor_dim[self._id(mujoco.mjtObj.mjOBJ_SENSOR, term.source)])
        if term.kind == "gravity":
            if term.source.startswith("body:"):
                self._id(mujoco.mjtObj.mjOBJ_BODY, term.source[5:])
            else:
                self._id(mujoco.mjtObj.mjOBJ_SITE, term.source)
            return 3
        if term.kind == "base_angvel":
            if self._free is None:
                raise PolicyError("base_angvel needs a free joint")
            return 3
        if term.kind == "command":
            return self.spec.command_size
        if term.kind == "phase":
            return 2 * len(self.spec.gait_offsets)
        return n

    def reset(self) -> None:
        self.backend.reset()
        self.counter = 0
        self.policy_steps = 0
        self.last_action = np.zeros(len(self.spec.joints), dtype=np.float32)
        self.target = np.concatenate([self.default_pose, self._hold_target])
        self.phase = np.asarray(self.spec.gait_offsets, dtype=np.float64)
        self._history: deque[np.ndarray] = deque(maxlen=self.spec.history)

    def frame(self, data: mujoco.MjData, command: Sequence[float]) -> np.ndarray:
        """One observation frame (no history), float32, in spec order."""
        parts = []
        for term in self.spec.obs:
            if term.kind == "sensor":
                value = data.sensor(term.source).data
            elif term.kind == "gravity":
                if term.source.startswith("body:"):
                    matrix = data.body(term.source[5:]).xmat.reshape(3, 3)
                else:
                    matrix = data.site(term.source).xmat.reshape(3, 3)
                value = matrix.T @ np.array([0.0, 0.0, -1.0])
            elif term.kind == "base_angvel":
                address = self.model.jnt_dofadr[self._free]
                value = data.qvel[address + 3 : address + 6]
            elif term.kind == "command":
                value = np.asarray(command, dtype=np.float64)
                if value.shape != (self.spec.command_size,):
                    raise PolicyError(f"command must have {self.spec.command_size} values")
            elif term.kind == "joint_pos":
                value = data.qpos[self._qpos[: self.n]] - self.default_pose
            elif term.kind == "joint_vel":
                value = data.qvel[self._qvel[: self.n]]
            elif term.kind == "last_action":
                value = self.last_action
            else:
                cosine, sine = np.cos(self.phase), np.sin(self.phase)
                value = np.concatenate(
                    [cosine, sine] if self.spec.phase_order == "cos_sin" else [sine, cosine]
                )
            parts.append(np.asarray(value, dtype=np.float64) * np.asarray(term.scale))
        return np.concatenate(parts).astype(np.float32)

    def observation(self, data: mujoco.MjData, command: Sequence[float]) -> np.ndarray:
        frame = self.frame(data, command)
        if not self._history:
            self._history.extend([frame] * self.spec.history)
        else:
            self._history.append(frame)
        return np.concatenate(self._history)

    def act(self, data: mujoco.MjData, command: Sequence[float]) -> np.ndarray:
        """Run the policy once and, for position actuation, write targets into ``data.ctrl``."""
        obs = self.observation(data, command)
        out = self.backend(obs)
        self.last_action = np.asarray(out, dtype=np.float32).copy()
        raw = self.default_pose + self.action_scale * self.last_action
        self.target[: self.n] = np.clip(raw, self._lo, self._hi)
        if self.spec.actuation == "position":
            data.ctrl[self._act] = self.target
        if self.spec.gait_offsets:
            step = 2 * math.pi * self.spec.gait_hz * self.policy_dt
            self.phase = np.fmod(self.phase + step + math.pi, 2 * math.pi) - math.pi
        self.policy_steps += 1
        return self.last_action

    def step(self, data: mujoco.MjData, command: Sequence[float]) -> None:
        """One physics step: ``mj_step1``, the policy on its tick, actuator inputs, ``mj_step2``."""
        mujoco.mj_step1(self.model, data)
        tick = self.counter - self.spec.first_tick
        if tick >= 0 and tick % self.spec.decimation == 0:
            self.act(data, command)
        if self.spec.actuation == "pd_torque":
            position, velocity = data.qpos[self._qpos], data.qvel[self._qvel]
            data.ctrl[self._act] = self._kp * (self.target - position) - self._kd * velocity
        mujoco.mj_step2(self.model, data)
        self.counter += 1

    def run(
        self,
        data: mujoco.MjData,
        seconds: float,
        command: Callable[[float], Sequence[float]] | Sequence[float],
        on_step: Callable[[mujoco.MjData], bool | None] | None = None,
    ) -> int:
        """Step for ``seconds`` of simulated time. ``on_step`` returning True stops early."""
        get = command if callable(command) else (lambda _time, held=command: held)
        steps = int(round(seconds / self.model.opt.timestep))
        for index in range(steps):
            self.step(data, get(data.time))
            if on_step is not None and on_step(data):
                return index + 1
        return steps
