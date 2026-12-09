# SPDX-License-Identifier: Apache-2.0
"""The recovered policy machinery (``lpl_g1.policy``) on plain numbers, without the Playground files."""

from __future__ import annotations

import numpy as np
import pytest

from lpl_g1 import policy
from lpl_g1.policy import (
    ObsTerm,
    PolicyError,
    PolicyRunner,
    PolicySpec,
    playground_joystick,
    quaternion_gravity,
)

NETS: dict[str, "_Net"] = {}


class _Net:
    """action = obs @ W + b with W filled by ``weight``; stands in for an ONNX session."""

    def __init__(self, n_in, n_out, weight, bias, input_name):
        self.n_in, self.n_out, self.weight, self.bias = n_in, n_out, weight, bias
        self.input_name = input_name


class _FakeBackend:
    """Replaces OnnxBackend here. The real one runs the pinned policy in test_robot_provider."""

    def __init__(self, path, input_name, output_name):
        net = NETS[str(path)]
        if input_name != net.input_name:
            raise PolicyError(f"ONNX model has no input {input_name!r} ([{net.input_name!r}])")
        self.net, self.input_size = net, net.n_in

    def reset(self):
        pass

    def __call__(self, obs):
        n = self.net
        return (obs @ np.full((n.n_in, n.n_out), n.weight, dtype=np.float32) + n.bias).astype(
            np.float32
        )


@pytest.fixture(autouse=True)
def fake_backend(monkeypatch):
    monkeypatch.setattr(policy, "OnnxBackend", _FakeBackend)
    NETS.clear()


def _model(tmp_path, n_in, n_out, weight=0.0, bias=0.25, input_name="obs"):
    path = tmp_path / f"policy-{len(NETS)}.onnx"
    NETS[str(path)] = _Net(n_in, n_out, weight, bias, input_name)
    return path


def _spec(**overrides):
    base = dict(
        joints=["a", "b"],
        actuators=["act_a", "act_b"],
        default_pose=[0.1, -0.2],
        action_scale=0.5,
        decimation=1,
        obs=[ObsTerm("joint_pos"), ObsTerm("joint_vel"), ObsTerm("last_action"), ObsTerm("phase")],
        gait_hz=1.0,
        gait_offsets=[0.0, np.pi],
    )
    base.update(overrides)
    return PolicySpec(**base)


def _sensors(position=(0.1, -0.2), velocity=(0.0, 0.0)):
    return {
        "sensors": {"imu": [1.0, 2.0, 3.0], "quat": [1.0, 0.0, 0.0, 0.0]},
        "joints": {
            "a": {"position": position[0], "velocity": velocity[0]},
            "b": {"position": position[1], "velocity": velocity[1]},
        },
    }


def test_act_returns_default_plus_scaled_action_by_actuator_name(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 2 + 2 + 2 + 4, 2, bias=0.5), _spec(), 0.02)
    assert runner.act(_sensors(), []) == pytest.approx({"act_a": 0.1 + 0.25, "act_b": -0.2 + 0.25})


def test_targets_are_clamped_to_the_target_range(tmp_path):
    spec = _spec(target_range=[(-1.0, 0.2), (-1.0, 1.0)])
    runner = PolicyRunner(_model(tmp_path, 10, 2, bias=2.0), spec, 0.02)
    assert runner.act(_sensors(), []) == pytest.approx({"act_a": 0.2, "act_b": 0.8})


def test_phase_advances_each_tick_and_wraps_to_minus_pi_pi(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 10, 2), _spec(gait_hz=1.5), 0.02)
    start = runner.phase.copy()
    runner.act(_sensors(), [])
    step = 2 * np.pi * 1.5 * 0.02
    assert runner.phase == pytest.approx(np.fmod(start + step + np.pi, 2 * np.pi) - np.pi)
    for _ in range(100):
        runner.act(_sensors(), [])
    assert np.all(np.abs(runner.phase) <= np.pi)


def test_the_last_action_feeds_the_next_observation(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 10, 2, bias=0.5), _spec(), 0.02)
    first = runner.observation(_sensors(), [])
    runner.act(_sensors(), [])
    second = runner.frame(_sensors(), [])
    assert np.all(first[4:6] == 0.0) and np.all(second[4:6] == 0.5)


def test_reset_restores_the_initial_state(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 10, 2, bias=0.5), _spec(), 0.02)
    runner.act(_sensors(), [])
    runner.reset()
    assert np.all(runner.last_action == 0.0) and runner.policy_steps == 0
    assert np.array_equal(runner.phase, [0.0, np.pi])


def test_history_stacks_frames_oldest_first_repeating_the_first(tmp_path):
    spec = _spec(history=3, obs=[ObsTerm("last_action")])
    runner = PolicyRunner(_model(tmp_path, 6, 2, bias=0.5), spec, 0.02)
    assert np.all(runner.observation(_sensors(), []) == 0.0)
    runner.act(_sensors(), [])
    assert list(runner.observation(_sensors(), [])) == [0.0, 0.0, 0.0, 0.0, 0.5, 0.5]


def test_term_scale_and_command_and_sensor_terms(tmp_path):
    spec = _spec(
        obs=[ObsTerm("sensor", "imu", scale=2.0), ObsTerm("command")],
        command_size=2,
        gait_offsets=[],
    )
    runner = PolicyRunner(_model(tmp_path, 5, 2), spec, 0.02)
    assert list(runner.frame(_sensors(), [7.0, 8.0])) == [2.0, 4.0, 6.0, 7.0, 8.0]
    with pytest.raises(PolicyError, match="command must have 2 values"):
        runner.frame(_sensors(), [1.0])


def test_quaternion_gravity_matches_the_rotation_matrix_form():
    rng = np.random.default_rng(0)
    for _ in range(20):
        q = rng.normal(size=4)
        w, x, y, z = q / np.linalg.norm(q)
        rotation = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
            ]
        )
        assert quaternion_gravity(q) == pytest.approx(rotation.T @ [0.0, 0.0, -1.0])
    assert quaternion_gravity([1, 0, 0, 0]) == pytest.approx([0, 0, -1])


@pytest.mark.parametrize("bad", [[0, 0, 0, 0], [1, 0, 0], [np.nan, 0, 0, 1]])
def test_quaternion_gravity_refuses_a_bad_quaternion(bad):
    with pytest.raises(PolicyError, match="quaternion"):
        quaternion_gravity(bad)


@pytest.mark.parametrize(
    "overrides,match",
    [
        (dict(actuators=["x"]), "same length"),
        (dict(actuation="pd_torque", kp=[1, 1], kd=[0, 0]), "position targets"),
        (dict(hold=[("h", "act_h", 0.0, 1.0, 0.0)]), "hold joints"),
        (dict(phase_order="sideways"), "phase_order"),
        (dict(obs=[ObsTerm("telepathy")]), "unknown observation term"),
        (dict(obs=[ObsTerm("base_angvel")]), "base_angvel"),
        (dict(obs=[ObsTerm("sensor")]), "needs a sensor name"),
        (dict(target_range=[(0.0, 1.0)]), "one \\(low, high\\) per policy joint"),
    ],
)
def test_a_spec_that_does_not_fit_is_refused(tmp_path, overrides, match):
    with pytest.raises(PolicyError, match=match):
        PolicyRunner(_model(tmp_path, 10, 2), _spec(**overrides), 0.02)


def test_a_nonpositive_control_period_is_refused(tmp_path):
    with pytest.raises(PolicyError, match="control_dt_s"):
        PolicyRunner(_model(tmp_path, 10, 2), _spec(), 0.0)


def test_an_onnx_input_of_the_wrong_size_is_named(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 3, 2), _spec(), 0.02)
    with pytest.raises(PolicyError, match="ONNX input expects 3"):
        runner.act(_sensors(), [])


def test_a_policy_with_the_wrong_number_of_actions_is_refused(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 10, 3), _spec(), 0.02)
    with pytest.raises(PolicyError, match="3 actions, spec has 2"):
        runner.act(_sensors(), [])


def test_a_non_finite_action_is_refused_and_leaves_state_unchanged(tmp_path):
    runner = PolicyRunner(_model(tmp_path, 10, 2, bias=float("nan")), _spec(), 0.02)
    with pytest.raises(PolicyError, match="non-finite"):
        runner.act(_sensors(), [])
    assert np.all(runner.last_action == 0.0) and runner.policy_steps == 0


def test_a_missing_input_name_is_named(tmp_path):
    with pytest.raises(PolicyError, match="no input 'obs'"):
        PolicyRunner(_model(tmp_path, 10, 2, input_name="other"), _spec(), 0.02)


@pytest.mark.parametrize(
    "sensors,match",
    [({"joints": {}}, "no sensor"), ({"sensors": {"imu": [0.0] * 3}}, "no joint position")],
)
def test_a_missing_part_of_the_step_observation_is_named(tmp_path, sensors, match):
    spec = _spec(obs=[ObsTerm("sensor", "imu"), ObsTerm("joint_pos")], gait_offsets=[])
    runner = PolicyRunner(_model(tmp_path, 5, 2), spec, 0.02)
    with pytest.raises(PolicyError, match=match):
        runner.act(sensors, [])


def test_playground_joystick_is_the_recovered_observation_layout():
    spec = playground_joystick(
        ctrl_dt=0.02,
        joints=["a"],
        actuators=["act"],
        default_pose=[0.0],
        action_scale=0.5,
        gait_hz=1.5,
        gait_offsets=[0.0, np.pi],
        linvel_sensor="lin",
        gyro_sensor="gyro",
        orientation_sensor="quat",
    )
    assert [(t.kind, t.source) for t in spec.obs] == [
        ("sensor", "lin"),
        ("sensor", "gyro"),
        ("gravity", "quat"),
        ("command", None),
        ("joint_pos", None),
        ("joint_vel", None),
        ("last_action", None),
        ("phase", None),
    ]
    assert spec.phase_order == "cos_sin" and spec.actuation == "position"
    assert (spec.decimation, spec.first_tick) == (1, 0)
    with pytest.raises(ValueError, match="ctrl_dt"):
        playground_joystick(
            ctrl_dt=0.0, joints=[], actuators=[], default_pose=[], action_scale=1.0,
            gait_hz=1.0, gait_offsets=[], linvel_sensor="l", gyro_sensor="g",
            orientation_sensor="q",
        )  # fmt: skip
