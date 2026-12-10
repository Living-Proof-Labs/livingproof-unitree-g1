# SPDX-License-Identifier: Apache-2.0
"""The ``g1`` provider for ``livingproof.robots`` (#198): model(), control(), no simulator.

Acceptance criteria 1-5 of the issue, plus the guards around them. The reference is
``lpl_g1.reference.OnnxController``, the Playground ``play_g1_joystick.py`` loop
(mujoco_playground 12ad7f3) that the repository already checks tick by tick.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
import textwrap
import tomllib

import mujoco
import numpy as np
import pytest
from livingproof_robot import (
    ControllableRobot,
    Robot,
    RobotModel,
    available_robots,
    load_robot,
)

from lpl_g1 import ROOT, controller
from lpl_g1.pins import sha256
from lpl_g1.robot import G1Robot, make_robot
from lpl_g1.scene import build

TICKS = 5
ATOL = 1e-6  # radians. The policy runs in float32 and gravity is rebuilt from a quaternion.
FORBIDDEN = ("mujoco", "torch", "livingproof_sim", "livingproof_sim_mujoco")
SCENE_FILE = "mujoco_playground/_src/locomotion/g1/xmls/scene_mjx_feetonly_flat_terrain.xml"


def _limits():
    table = controller.configuration()["settings"]["limits"]["target_range_rad"]
    return np.array([table[n] for n in controller.actuators()])


def _expected_targets(prediction):
    """What the Playground loop writes into data.ctrl, clamped as the actuators' ctrlrange does."""
    raw = np.asarray(controller.KNEES_BENT_POSE) + 0.5 * np.asarray(prediction, dtype=np.float64)
    return np.clip(raw, _limits()[:, 0], _limits()[:, 1])


def _record_reference(command, ticks):
    """Run the Playground reference loop; record the sensors each policy tick reads.

    Returns (recorded step observations, the loop's own raw actions).
    """
    from lpl_g1.reference import OnnxController

    scene = build("position")
    model = scene.model
    data = mujoco.MjData(model)
    key = model.key(controller.KEYFRAME).id
    mujoco.mj_resetDataKeyframe(model, data, key)
    policy_path, _ = controller.pinned(controller.POLICY)
    names = controller.actuators()
    recorded = []

    class Recording(OnnxController):
        def get_control(self, model, data):
            if (self._counter + 1) % self._n_substeps == 0:
                recorded.append(
                    {
                        "sensors": {n: data.sensor(n).data.tolist() for n in controller.SENSORS},
                        "joints": {
                            n: {
                                "position": float(data.qpos[model.joint(n).qposadr[0]]),
                                "velocity": float(data.qvel[model.joint(n).dofadr[0]]),
                            }
                            for n in names
                        },
                    }
                )
            super().get_control(model, data)

    pol = Recording(str(policy_path), np.array(model.key_qpos[key][7:]), 0.02, 10, command)
    mujoco.set_mjcb_control(pol.get_control)
    try:
        while len(pol.log) < ticks:
            mujoco.mj_step(model, data)
    finally:
        mujoco.set_mjcb_control(None)
    return recorded[:ticks], [pred for _, _, pred in pol.log[:ticks]]


def _targets_array(targets):
    assert list(targets) == list(controller.actuators())
    return np.array([targets[n] for n in controller.actuators()])


# --- AC1: the provider resolves by name ---------------------------------------------------


def test_load_robot_g1_is_a_robot_and_a_controllable_robot():
    assert "g1" in available_robots()
    robot = load_robot("g1")
    assert isinstance(robot, Robot) and isinstance(robot, ControllableRobot)
    assert isinstance(robot, G1Robot)


def test_the_entry_point_is_declared_in_the_package_metadata():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["entry-points"]["livingproof.robots"] == {"g1": "lpl_g1.robot:make_robot"}


def test_make_robot_takes_no_arguments_and_returns_a_fresh_robot():
    first, second = make_robot(), make_robot()
    assert first is not second
    with pytest.raises(TypeError):
        make_robot("g1")


def test_the_distribution_proof_loads_g1_from_the_installed_wheel():
    script = (ROOT / "tools/check_distributions.sh").read_text()
    assert 'load_robot("g1")' in script and "available_robots()" in script


# --- AC2: the model description matches the pinned files ----------------------------------


def test_the_described_model_stays_inside_the_runtime_root(tmp_path):
    """``model().path`` is a file under the runtime root the robot was given.

    A path in the system temp directory is outside the prepared runtime the
    archive check requires.
    """
    (tmp_path / "pins.json").write_bytes((ROOT / "pins.json").read_bytes())
    (tmp_path / "configurations").mkdir()
    (tmp_path / "configurations/playground.json").write_bytes(
        (ROOT / "configurations/playground.json").read_bytes()
    )
    model = G1Robot(tmp_path).model()
    path = Path(model.path)
    assert path.is_file()
    assert path.is_relative_to(tmp_path)
    assert controller.MODEL_DESCRIPTION_DIR in path.relative_to(tmp_path).parents
    assert controller.KEYFRAME in path.read_text(encoding="utf-8")
    robot_xml, _pinned = controller.pinned(controller.MODEL, tmp_path)
    assert path.resolve() != robot_xml.resolve()


def test_model_sha256_is_the_digest_of_the_file_the_simulator_loads():
    """The loaded file includes the pinned robot MJCF and hashes to the digest it names."""
    model = G1Robot().model()
    assert isinstance(model, RobotModel)
    path = Path(model.path)
    assert path.is_file()
    assert sha256(path) == model.sha256
    robot_xml, pinned = controller.pinned(controller.MODEL)
    assert robot_xml.name == "g1_mjx_feetonly.xml"
    assert sha256(robot_xml) == pinned
    assert robot_xml.resolve().as_posix() in path.read_text(encoding="utf-8")


def test_model_fields_describe_the_playground_g1():
    model = G1Robot().model()
    assert (model.format, model.base_body, model.keyframe) == ("mjcf", "pelvis", "knees_bent")
    assert model.control_dt_s == 0.02
    assert model.sensors == ("local_linvel_pelvis", "gyro_pelvis", "orientation_pelvis")
    assert len(model.actuators) == 29 == len(set(model.actuators))
    assert model.to_config()["actuators"] == list(model.actuators)


def test_model_names_exist_in_the_pinned_mjcf_in_actuator_order():
    scene = build("position")
    compiled = scene.model
    actuators = tuple(compiled.actuator(i).name for i in range(compiled.nu))
    model = G1Robot().model()
    assert model.actuators == actuators
    for name in model.sensors:
        assert compiled.sensor(name).id >= 0
    orientation = compiled.sensor("orientation_pelvis")
    assert int(orientation.type[0]) == int(mujoco.mjtSensor.mjSENS_FRAMEQUAT)
    assert compiled.site(int(orientation.objid[0])).name == "imu_in_pelvis"
    assert compiled.body(controller.BASE_BODY).id >= 0


def test_default_pose_is_the_knees_bent_keyframe_of_the_pinned_scene():
    scene_path, _ = controller.pinned(SCENE_FILE)
    compiled = mujoco.MjModel.from_xml_path(str(scene_path))
    key = compiled.key(controller.KEYFRAME).id
    assert np.array_equal(compiled.key_qpos[key][7:], controller.KNEES_BENT_POSE)
    assert np.array_equal(compiled.key_qpos[key][:7], controller.KNEES_BENT_FREE)


def test_the_named_keyframe_is_in_the_model_the_simulator_loads():
    """A simulator loads ``model().path`` and must find the keyframe that model names.

    The load is the simulator's: read the file, attach it into a world, compile.
    The pinned robot file has no keyframes, so pointing the model at that file fails.
    """
    described = G1Robot().model()
    assert described.keyframe
    child = mujoco.MjSpec.from_file(described.path)
    world = mujoco.MjSpec.from_string(
        '<mujoco><worldbody><geom name="floor" type="plane" size="0 0 1"/></worldbody></mujoco>'
    )
    frame = world.worldbody.add_frame(pos=[0.0, 0.0, 0.0], quat=[1.0, 0.0, 0.0, 0.0])
    world.attach(child, frame=frame, prefix="")
    compiled = world.compile()
    key_id = mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_KEY, described.keyframe)
    assert key_id >= 0
    assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_BODY, "probe") < 0
    assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_BODY, described.base_body) >= 0
    for name in described.actuators:
        assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_ACTUATOR, name) >= 0
    scene_path, _ = controller.pinned(SCENE_FILE)
    scene = mujoco.MjModel.from_xml_path(str(scene_path))
    scene_key = scene.key(described.keyframe).id
    assert np.allclose(compiled.key_qpos[key_id], scene.key_qpos[scene_key])


def test_the_policy_joints_are_the_actuators_and_the_clamps_come_from_the_profile():
    spec = controller.spec()
    assert tuple(spec.joints) == tuple(spec.actuators) == controller.actuators()
    assert [tuple(r) for r in spec.target_range] == [tuple(r) for r in _limits()]
    assert (spec.action_scale, spec.gait_hz, tuple(spec.gait_offsets)) == (0.5, 1.5, (0.0, np.pi))
    assert spec.history == 1 and spec.actuation == "position"


# --- AC3: control equals the Playground reference loop ------------------------------------


def test_control_equals_the_reference_loop_on_its_first_five_policy_ticks():
    command = (0.5, 0.0, 0.0)
    recorded, actions = _record_reference(command, TICKS)
    assert len(recorded) == len(actions) == TICKS
    robot = G1Robot()
    for tick, (sensors, action) in enumerate(zip(recorded, actions)):
        targets = robot.control(sensors, {"velocity_command": list(command)})
        got, want = _targets_array(targets), _expected_targets(action)
        assert np.abs(got - want).max() <= ATOL, f"tick {tick}"


def test_control_equals_the_committed_reference_trace_over_100_ticks():
    """tests/data/playground-reference-100.npz is the reference loop's own log (see
    test_playground_exact.py). Its observation rows hold the sensor numbers, so rebuild the
    step observation from each row; the IMU orientation is any quaternion with that gravity."""
    trace = np.load(ROOT / "tests/data/playground-reference-100.npz")
    names = controller.actuators()
    default = np.asarray(controller.KNEES_BENT_POSE)
    robot = G1Robot()
    worst = 0.0
    for row, action in zip(trace["obs"], trace["actions"]):
        sensors = {
            "sensors": {
                "local_linvel_pelvis": row[0:3].tolist(),
                "gyro_pelvis": row[3:6].tolist(),
                "orientation_pelvis": _quaternion_with_gravity(row[6:9]).tolist(),
            },
            "joints": {
                n: {"position": float(p), "velocity": float(v)}
                for n, p, v in zip(names, row[12:41] + default, row[41:70])
            },
        }
        got = _targets_array(robot.control(sensors, {"velocity_command": row[9:12].tolist()}))
        worst = max(worst, np.abs(got - _expected_targets(action)).max())
    assert worst <= ATOL


def _quaternion_with_gravity(gravity):
    """A w x y z quaternion whose frame sees world -z as ``gravity``."""
    down, g = np.array([0.0, 0.0, -1.0]), np.asarray(gravity, dtype=np.float64)
    g = g / np.linalg.norm(g)
    q = np.array([1.0 + down @ g, *np.cross(down, g)])  # rotation taking down to g is R.T
    q /= np.linalg.norm(q)
    return np.array([q[0], -q[1], -q[2], -q[3]])  # R is its inverse


# --- AC4: the command reaches the policy --------------------------------------------------


@pytest.fixture(scope="module")
def sensors():
    recorded, _ = _record_reference((0.0, 0.0, 0.0), 1)
    return recorded[0]


def test_zero_and_forward_commands_give_different_targets_on_the_same_sensors(sensors):
    still = _targets_array(G1Robot().control(sensors, {"velocity_command": [0.0, 0.0, 0.0]}))
    forward = _targets_array(G1Robot().control(sensors, {"velocity_command": [0.5, 0.0, 0.0]}))
    assert np.abs(still - forward).max() > 1e-3


def test_a_missing_command_means_zero(sensors):
    explicit = G1Robot().control(sensors, {"velocity_command": [0.0, 0.0, 0.0]})
    assert G1Robot().control(sensors, {}) == explicit
    assert G1Robot().control(sensors, None) == explicit


@pytest.mark.parametrize(
    "bad", [[0.5], [0.5, 0.0, 0.0, 0.0], "fast", [0.5, float("nan"), 0.0], 3.0]
)
def test_a_malformed_velocity_command_is_refused(sensors, bad):
    with pytest.raises(Exception, match="velocity_command"):
        G1Robot().control(sensors, {"velocity_command": bad})


# --- AC5: no simulation, physics or torch import ------------------------------------------


def test_importing_the_robot_in_a_fresh_interpreter_loads_no_simulator_or_torch(sensors):
    code = textwrap.dedent(
        f"""
        import json, sys
        import lpl_g1.robot
        robot = lpl_g1.robot.make_robot()
        robot.model()
        robot.control(json.loads(sys.argv[1]), {{"velocity_command": [0.5, 0.0, 0.0]}})
        loaded = sorted(
            m for m in sys.modules
            if m.split(".")[0] in {FORBIDDEN!r}
        )
        print(json.dumps(loaded))
        """
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, json.dumps(sensors)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == []


def test_the_forbidden_modules_are_really_importable_here():
    """The fresh-interpreter check above only means something where those packages exist."""
    code = "import mujoco, torch, livingproof_sim_mujoco"
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# --- the robot contract around model() and control() -------------------------------------


def test_capabilities_apply_and_observe():
    robot = G1Robot()
    assert [(c.name, c.version) for c in robot.capabilities()] == [("locomotion", "1.0")]
    assert robot.apply({"anything": 1}) is None
    first = robot.observe()
    assert first.time_s == 0.0 and first.values == {"targets": {}, "tick": 0}


def test_observe_returns_the_last_targets_and_tick(sensors):
    robot = G1Robot()
    targets = robot.control(sensors, {})
    robot.control(sensors, {})
    seen = robot.observe()
    assert seen.values["tick"] == 2 and seen.time_s == pytest.approx(0.04)
    assert set(seen.values["targets"]) == set(targets)
    assert seen.values["targets"] != targets  # the second tick's targets, not the first's


def test_targets_are_keyed_by_actuator_name_and_clamped_to_the_profile(sensors):
    targets = G1Robot().control(sensors, {"velocity_command": [1.0, 0.0, 0.0]})
    assert list(targets) == list(G1Robot().model().actuators)
    values = np.array(list(targets.values()))
    assert np.all(values >= _limits()[:, 0]) and np.all(values <= _limits()[:, 1])
    assert all(type(v) is float for v in targets.values())


def test_robots_do_not_share_state(sensors):
    one, other = G1Robot(), G1Robot()
    one.control(sensors, {})
    first = other.control(sensors, {})
    assert first == G1Robot().control(sensors, {})  # a new robot starts from the same state


def test_a_missing_sensor_is_named(sensors):
    broken = {
        **sensors,
        "sensors": {k: v for k, v in sensors["sensors"].items() if "gyro" not in k},
    }
    with pytest.raises(Exception, match="gyro_pelvis"):
        G1Robot().control(broken, {})


def test_a_missing_policy_file_says_how_to_prepare_the_runtime(tmp_path):
    for name in ("pins.json",):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    (tmp_path / "configurations").mkdir()
    (tmp_path / "configurations/playground.json").write_bytes(
        (ROOT / "configurations/playground.json").read_bytes()
    )
    robot = G1Robot(tmp_path)
    assert robot.model().sha256  # model() needs no file
    with pytest.raises(FileNotFoundError, match="lpl_g1.runtime"):
        robot.control({}, {})


def test_an_altered_policy_file_is_refused(tmp_path):
    for name in ("pins.json", "configurations/playground.json"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    policy, _ = controller.pinned(controller.POLICY, tmp_path)
    policy.parent.mkdir(parents=True)
    policy.write_bytes(b"not the pinned policy")
    with pytest.raises(RuntimeError, match="sha256"):
        G1Robot(tmp_path).control({}, {})


# --- dependency floors and provenance (floors, never exact versions) ----------------------


def _requirement(prefix):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    (found,) = [d for d in project["dependencies"] if d.startswith(prefix)]
    return found


def test_livingproof_robot_floor_is_the_release_with_robotmodel():
    requirement = _requirement("livingproof-robot")
    assert ">=1.3.0" in requirement and "==" not in requirement
    assert "python_version" not in requirement  # requires-python is already >=3.12


def test_onnxruntime_is_a_direct_floor_not_an_exact_pin():
    requirement = _requirement("onnxruntime")
    assert ">=" in requirement and "==" not in requirement


@pytest.mark.parametrize("module", ["pins", "policy"])
def test_recovered_modules_name_their_source_commit(module):
    source = (ROOT / f"src/lpl_g1/{module}.py").read_text()
    assert "livingproof-sim-mujoco@124a0306e3acf1a30be2ac17a624f43eb6c931b3" in source
