# SPDX-License-Identifier: Apache-2.0
"""Unitree G1 health adapter (#267): entry point, declared items, and real G1 recordings.

Real recordings in tests/data/health (copied unchanged; see PROVENANCE.json there):

- `mujoco-g1-*.mcap` / `gazebo-g1-*.mcap`: the livingproof-health 1.8.0 test fixtures
  (tests/fixtures/observations), three samples each of real G1 MuJoCo and Gazebo runs.
- `mujoco-pass`: G1 MuJoCo straight walk, run verdict PASS (livingproof-unitree-g1 CI 50590229809).
- `mujoco-fail`: G1 MuJoCo out-and-back walk with a turn, run verdict FAIL (same CI run). The
  scenario failed (route/wall contact); the robot stayed upright (fall check PASS).
- `gazebo-pass`: G1 Gazebo straight walk, run verdict PASS (livingproof-sim-gazebo CI 50992542581).

No Gazebo G1 run with verdict FAIL is checked in upstream, so the Gazebo FAIL case and the
fallen-posture cases are synthetic: recorded Gazebo/MuJoCo samples with the pelvis lowered
below the 0.5 m fall base height (or laid on its side). They are labelled synthetic.
"""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from livingproof_health import (
    HealthObservation,
    evaluate_health,
    load_health_adapter,
    replay_health,
)
from livingproof_health.bounds import Limits
from livingproof_health.recording import (
    ROBOT_OBSERVATION_TOPIC,
    SIM_OBSERVATION_TOPIC,
    read_mcap,
)
from livingproof_health.snapshots import Replay

from lpl_g1 import ROOT
from lpl_g1.health import G1HealthAdapter, tilt_degrees

DATA = Path(__file__).parent / "data" / "health"
# The longer recordings exceed the default retained-bytes replay budget.
LIMITS = Limits(retained_bytes=64 << 20)
S = 1_000_000_000

REAL_ONLY = (
    "real.battery",
    "real.motor_temperature",
    "real.motor_torque",
    "real.motor_current",
    "real.liveness",
)
SIM_ITEMS = (
    "upright",
    "joint_tracking",
    "contacts",
    "imu.local_linvel_pelvis",
    "imu.gyro_pelvis",
    "imu.orientation_pelvis",
)


def _sim(path):
    return list(read_mcap(path, topic=SIM_OBSERVATION_TOPIC, limits=LIMITS))


def _replay(directory: Path, behavior=None, observation_dir=None):
    replay = read_mcap(
        directory / "sim-observations.mcap", topic=SIM_OBSERVATION_TOPIC, limits=LIMITS
    )
    return list(
        replay_health(
            replay,
            ["lpl_g1"],
            observation_dir=directory if observation_dir is None else observation_dir,
            behavior=behavior,
            include_host_vitals=False,
        )
    )


def _items(snapshot):
    return snapshot["items"]["health/lpl_g1"]


def _evaluate(snapshot, **kwargs):
    obs = HealthObservation(time_ns=snapshot["time_ns"], snapshot=snapshot, **kwargs)
    return _items(evaluate_health(obs, ["lpl_g1"], include_host_vitals=False))


def _fallen(snapshot, height=0.25, on_side=False):
    out = deepcopy(snapshot)
    pose = out["items"]["base_pose"]
    pose["position"]["z"] = height
    if on_side:
        half = math.sqrt(0.5)
        pose["orientation"] = {"w": half, "x": half, "y": 0.0, "z": 0.0}
    return out


# --- registration and declarations ------------------------------------------------------


def test_entry_point_registers_the_g1_adapter():
    lookup = load_health_adapter("lpl_g1")
    assert lookup.found, lookup.reason
    assert isinstance(lookup.adapter, G1HealthAdapter)
    assert lookup.distribution in ("livingproof-unitree-g1", None)


def test_declared_items_cover_the_required_health_items():
    declared = {item.id: item for item in G1HealthAdapter().declared_items()}
    assert set(declared) == set(SIM_ITEMS) | set(REAL_ONLY)
    for item_id in REAL_ONLY:
        assert declared[item_id].real_robot_only is True
    for item_id in SIM_ITEMS:
        assert declared[item_id].real_robot_only is False
        assert declared[item_id].stale_after_ns is not None
    for item_id in ("joint_tracking", "contacts", *IMU_SIGNALS_IDS):
        assert declared[item_id].unit


IMU_SIGNALS_IDS = ("imu.local_linvel_pelvis", "imu.gyro_pelvis", "imu.orientation_pelvis")


def test_upright_thresholds_carry_both_configuration_heights_with_sources():
    (upright,) = [i for i in G1HealthAdapter().declared_items() if i.id == "upright"]
    bounds = {t.name: t for t in upright.thresholds}
    assert bounds["nominal_base_height.playground"].value == 0.73
    assert bounds["nominal_base_height.stock"].value == 0.78
    assert bounds["fall_base_height.playground"].value == 0.5
    assert bounds["fall_base_height.stock"].value == 0.5
    for name, bound in bounds.items():
        if name == "max_tilt_deg":
            continue
        configuration, key = name.split(".")[1], name.split(".")[0]
        profile = json.loads((ROOT / "configurations" / f"{configuration}.json").read_text())
        assert bound.value == profile["locomotion"][key]["value"]
        assert bound.source and configuration in bound.source and key in bound.source
        assert bound.unit == "m" and bound.comparison == ">="


# --- upright / posture ------------------------------------------------------------------


@pytest.mark.parametrize("recording", ["mujoco-g1-sim.mcap", "gazebo-g1-sim.mcap"])
def test_upright_on_real_standing_g1_samples(recording):
    for sample in _sim(DATA / recording):
        upright = _evaluate(sample)["upright"]
        assert upright["status"] == "nominal"
        assert upright["value"]["base_height_m"] == pytest.approx(0.755, abs=0.01)
        assert upright["value"]["tilt_deg"] < 5
        assert upright["unit"] == "m"
        assert upright["observed_at_ns"] == str(sample["time_ns"])


@pytest.mark.parametrize("recording", ["mujoco-g1-sim.mcap", "gazebo-g1-sim.mcap"])
def test_fallen_synthetic_from_real_samples_is_attention(recording):
    sample = _sim(DATA / recording)[-1]
    upright = _evaluate(_fallen(sample))["upright"]
    assert upright["status"] == "attention"
    assert upright["value"]["fallen"] is True
    assert "fallen" in upright["reason"]
    contacts = _evaluate(_fallen(sample))["contacts"]
    assert contacts["status"] == "attention"


def test_on_side_reports_tilt_near_90_degrees():
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    half = math.sqrt(0.5)
    assert tilt_degrees({"w": half, "x": half, "y": 0.0, "z": 0.0}) == pytest.approx(90)
    upright = _evaluate(_fallen(sample, on_side=True))["upright"]
    assert upright["status"] == "attention"
    assert upright["value"]["tilt_deg"] == pytest.approx(90)


def test_stock_configuration_uses_078_nominal_height():
    sample = deepcopy(_sim(DATA / "mujoco-g1-sim.mcap")[0])
    sample["items"]["base_pose"]["position"]["z"] = 0.75  # above 0.73, below 0.78
    playground = _evaluate(sample)["upright"]["value"]
    stock = _evaluate(sample, behavior={"configuration": "stock"})["upright"]["value"]
    assert playground["nominal_base_height_m"] == 0.73
    assert playground["below_nominal_base_height"] is False
    assert stock["nominal_base_height_m"] == 0.78
    assert stock["below_nominal_base_height"] is True
    assert stock["configuration"] == "stock"


def test_unknown_configuration_in_behavior_is_unknown_not_defaulted():
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    upright = _evaluate(sample, behavior={"configuration": "g1-edu"})["upright"]
    assert upright["status"] == "unknown"


def test_missing_orientation_is_partial_not_nominal():
    sample = deepcopy(_sim(DATA / "mujoco-g1-sim.mcap")[0])
    sample["items"]["base_pose"]["orientation"] = None
    assert _evaluate(sample)["upright"]["status"] == "partial"


def test_missing_base_pose_is_unknown_not_healthy():
    sample = deepcopy(_sim(DATA / "mujoco-g1-sim.mcap")[0])
    sample["items"]["base_pose"] = None
    upright = _evaluate(sample)["upright"]
    assert upright["status"] == "unknown" and upright["value"] is None


def test_no_observation_reports_nothing_as_healthy():
    items = _items(
        evaluate_health(HealthObservation(time_ns=0), ["lpl_g1"], include_host_vitals=False)
    )
    assert items
    assert all(item["status"] in ("not_checked", "unknown") for item in items.values())
    for item_id in REAL_ONLY:
        assert items[item_id]["status"] == "unknown"


# --- real recordings: MuJoCo and Gazebo, PASS and FAIL ----------------------------------


@pytest.mark.parametrize(
    ("directory", "verdict", "simulator"),
    [
        ("mujoco-pass", "PASS", "mujoco"),
        ("mujoco-fail", "FAIL", "mujoco"),
        ("gazebo-pass", "PASS", "gazebo"),
    ],
)
def test_real_g1_recordings_end_to_end(directory, verdict, simulator):
    # Verdicts and simulators are the recorded run.json values (see PROVENANCE.json).
    provenance = json.loads((DATA / "PROVENANCE.json").read_text())["recordings"][directory]
    assert provenance["verdict"] == verdict
    assert provenance["simulator"] == simulator
    behavior = {"trial": provenance["trial"], "verdict": verdict, "simulator": simulator}
    out = _replay(DATA / directory, behavior=behavior)
    assert len(out) > 100
    for snapshot in out:
        items = _items(snapshot)
        assert set(items) == set(SIM_ITEMS) | set(REAL_ONLY)
        for item in items.values():
            assert item["behavior"] == behavior
        for item_id in REAL_ONLY:
            assert items[item_id]["status"] == "unknown"
            assert items[item_id]["real_robot_only"] is True
        # These runs stayed upright (scenario fall checks passed).
        assert items["upright"]["status"] == "nominal", items["upright"]
        assert items["upright"]["value"]["fallen"] is False
        for item_id in IMU_SIGNALS_IDS:
            assert items[item_id]["status"] == "nominal"
            assert items[item_id]["age_ns"] == "0"
    tracked = [_items(s)["joint_tracking"] for s in out]
    # Targets are paired from the robot observations recorded beside the simulator ones.
    assert sum(t["status"] == "nominal" for t in tracked) >= len(out) - 2
    for item in tracked:
        if item["status"] == "nominal":
            assert item["unit"] == "rad"
            assert item["value"]["joints_compared"] == 29
            assert item["value"]["max_abs_error_rad"] >= 0
    contacts = [_items(s)["contacts"]["status"] for s in out]
    assert set(contacts) <= {"nominal", "attention"}
    # Round trip through the existing livingproof-health/1 reader.
    replay = Replay(out)
    assert Replay.from_json(replay.to_json()).to_json() == replay.to_json()


def test_gazebo_fail_case_is_synthetic_fallen_gazebo_samples():
    """No Gazebo G1 FAIL recording is checked in; lower recorded Gazebo samples instead."""
    samples = _sim(DATA / "gazebo-pass" / "sim-observations.mcap")
    fallen = [_fallen(s, height=0.3) for s in samples[-20:]]
    for sample in fallen:
        items = _evaluate(sample, observation_dir=DATA / "gazebo-pass")
        assert items["upright"]["status"] == "attention"
        assert items["contacts"]["status"] == "attention"
        # The last Gazebo simulator sample (4.70 s) has no robot observation at its time.
        assert items["joint_tracking"]["status"] in ("nominal", "unknown")
    statuses = [
        _evaluate(s, observation_dir=DATA / "gazebo-pass")["joint_tracking"]["status"]
        for s in fallen
    ]
    assert statuses.count("nominal") >= len(fallen) - 1


def test_health_is_advisory_and_preserves_recorded_snapshots():
    directory = DATA / "mujoco-fail"
    before = _sim(directory / "sim-observations.mcap")
    after = _replay(directory)
    provenance = json.loads((DATA / "PROVENANCE.json").read_text())["recordings"]["mujoco-fail"]
    assert provenance["verdict"] == "FAIL"
    for original, enriched in zip(before, after):
        for key, value in original.items():
            if key != "items":
                assert enriched[key] == value
        for key, value in original["items"].items():
            assert enriched["items"][key] == value
        assert "verdict" not in enriched["items"]["health/lpl_g1"]
    assert enriched["health_adapters"]["advisory"] is True


def test_live_and_replay_paths_agree_on_real_recordings():
    directory = DATA / "gazebo-pass"
    samples = _sim(directory / "sim-observations.mcap")
    out = _replay(directory, behavior={"scenario": "straight-walk"})
    for sample, replayed in zip(samples, out):
        live = evaluate_health(
            HealthObservation(
                time_ns=sample["time_ns"],
                snapshot=sample,
                observation_dir=directory,
                behavior={"scenario": "straight-walk"},
                clock=sample["source"]["clock"],
            ),
            ["lpl_g1"],
            include_host_vitals=False,
        )
        assert live == replayed


# --- livingproof-health fixtures --------------------------------------------------------


@pytest.mark.parametrize("simulator", ["mujoco", "gazebo"])
def test_health_fixture_recordings(simulator):
    sim = _sim(DATA / f"{simulator}-g1-sim.mcap")
    robot = list(read_mcap(DATA / f"{simulator}-g1-robot.mcap", topic=ROBOT_OBSERVATION_TOPIC))
    assert len(sim) == 3 and len(robot) == 3
    targets = {r["time_ns"]: r["items"]["actuator_targets"] for r in robot}
    for sample in sim:
        # Without the sibling robot recording, targets are missing: not healthy.
        alone = _evaluate(sample)["joint_tracking"]
        if not sample["items"].get("actuator_targets"):
            assert alone["status"] == "unknown"
        items = _evaluate(sample, observation_dir=DATA)
        # The fixture directory holds both simulators' robot files under different names,
        # so pairing by the run layout name observations.mcap finds nothing here.
        assert items["joint_tracking"]["status"] == "unknown"
        if targets.get(sample["time_ns"]):
            merged = deepcopy(sample)
            merged["items"]["actuator_targets"] = targets[sample["time_ns"]]
            tracking = _evaluate(merged)["joint_tracking"]
            assert tracking["status"] == "nominal"
            assert tracking["value"]["joints_compared"] == 29
        for item_id in REAL_ONLY:
            assert items[item_id]["status"] == "unknown"


def test_robot_observation_snapshot_pairs_joints_from_sim_recording(tmp_path):
    source = DATA / "mujoco-pass"
    (tmp_path / "sim-observations.mcap").write_bytes(
        (source / "sim-observations.mcap").read_bytes()
    )
    robot = list(
        read_mcap(source / "observations.mcap", topic=ROBOT_OBSERVATION_TOPIC, limits=LIMITS)
    )
    sample = robot[10]
    assert sample["items"]["actuator_targets"] and not sample["items"].get("joints")
    tracking = _evaluate(sample, observation_dir=tmp_path)["joint_tracking"]
    assert tracking["status"] == "nominal"
    assert tracking["reason"] == "joints from /sim/observation"
    # A robot observation carries no posture: upright stays unknown, not healthy.
    assert _evaluate(sample, observation_dir=tmp_path)["upright"]["status"] == "unknown"


# --- missing, stale and partial signals -------------------------------------------------


def test_joint_tracking_without_targets_is_unknown():
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[1]
    assert sample["items"]["actuator_targets"] is None
    item = _evaluate(sample)["joint_tracking"]
    assert item["status"] == "unknown" and item["value"] is None


def test_partial_joint_overlap_is_partial():
    directory = DATA / "mujoco-pass"
    sample = deepcopy(_sim(directory / "sim-observations.mcap")[10])
    robot = list(
        read_mcap(directory / "observations.mcap", topic=ROBOT_OBSERVATION_TOPIC, limits=LIMITS)
    )
    targets = next(
        r["items"]["actuator_targets"]
        for r in robot
        if r["time_ns"] == sample["time_ns"] and r["items"]["actuator_targets"]
    )
    sample["items"]["actuator_targets"] = dict(targets)
    del sample["items"]["joints"]["left_knee_joint"]
    item = _evaluate(sample)["joint_tracking"]
    assert item["status"] == "partial"
    assert item["value"]["joints_missing"] == ["left_knee_joint"]


def test_missing_contacts_and_sensors_are_unknown():
    sample = deepcopy(_sim(DATA / "gazebo-g1-sim.mcap")[1])
    sample["items"]["contacts"] = None
    sample["items"]["sensors"] = None
    items = _evaluate(sample)
    assert items["contacts"]["status"] == "unknown"
    for item_id in IMU_SIGNALS_IDS:
        assert items[item_id]["status"] == "unknown"


def test_partial_imu_reading_is_not_nominal():
    sample = deepcopy(_sim(DATA / "mujoco-g1-sim.mcap")[1])
    sample["items"]["sensors"]["gyro_pelvis"] = [0.1, None, 0.2]
    del sample["items"]["sensors"]["orientation_pelvis"]
    items = _evaluate(sample)
    assert items["imu.gyro_pelvis"]["status"] in ("partial", "unknown")
    assert items["imu.orientation_pelvis"]["status"] == "unknown"
    assert items["imu.local_linvel_pelvis"]["status"] == "nominal"


def test_old_observation_is_stale_not_nominal():
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[1]
    later = HealthObservation(time_ns=sample["time_ns"] + 2 * S, snapshot=sample)
    items = _items(evaluate_health(later, ["lpl_g1"], include_host_vitals=False))
    assert items["upright"]["status"] == "stale"
    assert items["imu.gyro_pelvis"]["status"] == "stale"


def test_non_foot_floor_contact_is_attention():
    sample = deepcopy(_sim(DATA / "gazebo-g1-sim.mcap")[1])
    sample["items"]["contacts"] = [
        {"geom_a": "floor", "geom_b": "right_foot", "depth": 0.0},
        {"geom_a": "floor", "geom_b": "pelvis", "depth": 0.001},
    ]
    item = _evaluate(sample)["contacts"]
    assert item["status"] == "attention"
    assert item["value"]["non_foot_floor_contacts"] == ["pelvis"]


def test_real_robot_items_reported_when_recorded():
    sample = deepcopy(_sim(DATA / "mujoco-g1-sim.mcap")[1])
    sample["items"]["sensors"]["battery"] = 87.5
    sample["items"]["motor_temperatures"] = [35.0, 36.5]
    items = _evaluate(sample)
    assert items["real.battery"]["status"] == "nominal"
    assert items["real.battery"]["value"] == 87.5
    assert items["real.motor_temperature"]["status"] == "nominal"
    assert items["real.motor_torque"]["status"] == "unknown"


# --- #283: body tilt in upright and non-foot contacts on any world surface -----------------


def _tilted(snapshot, tilt_deg, height=None):
    """Synthetic pose rotated by tilt_deg about the world x axis (roll)."""
    out = deepcopy(snapshot)
    half = math.radians(tilt_deg) / 2.0
    out["items"]["base_pose"]["orientation"] = {
        "w": math.cos(half),
        "x": math.sin(half),
        "y": 0.0,
        "z": 0.0,
    }
    if height is not None:
        out["items"]["base_pose"]["position"]["z"] = height
    return out


def _write_sim_recording(directory: Path, snapshots) -> Path:
    from mcap.reader import make_reader
    from mcap.writer import Writer

    with open(DATA / "mujoco-g1-sim.mcap", "rb") as f:
        schema = next(iter(make_reader(f).get_summary().schemas.values()))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "sim-observations.mcap"
    with open(path, "wb") as f:
        writer = Writer(f)
        writer.start()
        sid = writer.register_schema(schema.name, schema.encoding, schema.data)
        cid = writer.register_channel(SIM_OBSERVATION_TOPIC, "json", sid)
        for step, snapshot in enumerate(snapshots):
            time_ns = snapshot["time_ns"]
            pose = snapshot["items"]["base_pose"]
            position, orientation = pose["position"], pose["orientation"]
            message = {
                "step": step,
                "time_s": time_ns / S,
                "values": {
                    "base_pose": {
                        "position": [position["x"], position["y"], position["z"]],
                        "quaternion": [orientation[k] for k in ("w", "x", "y", "z")],
                    },
                    "contacts": snapshot["items"]["contacts"],
                },
            }
            writer.add_message(
                cid, log_time=time_ns, publish_time=time_ns, data=json.dumps(message).encode()
            )
        writer.finish()
    return path


def _at(snapshot, step):
    out = deepcopy(snapshot)
    out["time_ns"] = step * 20_000_000
    return out


def test_upright_declares_the_maximum_tilt_threshold():
    from lpl_g1 import health as health_mod

    (upright,) = [i for i in G1HealthAdapter().declared_items() if i.id == "upright"]
    (tilt,) = [t for t in upright.thresholds if t.name == "max_tilt_deg"]
    assert tilt.value == health_mod.MAX_TILT_DEG == 45.0
    assert tilt.unit == "deg" and tilt.comparison == "<="
    assert tilt.source


@pytest.mark.parametrize("configuration", ["playground", "stock"])
def test_elevated_fallen_pose_on_stairs_is_attention_by_tilt(configuration):
    # Elevated fallen pose (as on the live T1 climb-stairs-straight fall, 63.9 deg final
    # and 65.7 deg peak): tilted past 45 deg while the pelvis stays above the G1 0.5 m
    # fall base height.
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[-1]
    for tilt_deg in (63.9, 65.7):
        upright = _evaluate(
            _tilted(sample, tilt_deg, height=0.56), behavior={"configuration": configuration}
        )["upright"]
        assert upright["status"] == "attention"
        assert upright["value"]["fallen"] is False
        assert upright["value"]["tilted"] is True
        assert upright["value"]["tilt_deg"] == pytest.approx(tilt_deg, abs=0.05)
        assert upright["value"]["max_tilt_deg"] == 45.0
        assert "tilt" in upright["reason"]


def test_tilt_at_the_limit_is_nominal_and_just_above_is_attention():
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    at_limit = _evaluate(_tilted(sample, 45.0, height=0.56))["upright"]
    assert at_limit["status"] == "nominal"
    assert at_limit["value"]["tilted"] is False
    above = _evaluate(_tilted(sample, 45.01, height=0.56))["upright"]
    assert above["status"] == "attention"
    assert above["value"]["tilted"] is True


def test_mid_trial_tip_that_recovers_stays_attention_across_the_trial(tmp_path):
    base = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    standing = _at(base, 0)
    tipped = _at(_tilted(base, 65.7, height=0.56), 1)
    recovered = _at(_tilted(base, 3.0, height=0.75), 2)
    _write_sim_recording(tmp_path, [standing, tipped, recovered])
    # Without the trial recording only this observation is known.
    assert _evaluate(recovered)["upright"]["status"] == "nominal"
    upright = _evaluate(recovered, observation_dir=tmp_path)["upright"]
    assert upright["status"] == "attention"
    assert upright["value"]["peak_tilt_deg"] == pytest.approx(65.7, abs=0.05)
    assert upright["value"]["tilt_deg"] == pytest.approx(3.0, abs=0.05)
    assert upright["value"]["trial_samples_considered"] == 3
    assert "earlier in the trial" in upright["reason"]
    # The same recording is found under observation/ as in published run folders.
    nested = tmp_path / "run"
    (nested / "observation").mkdir(parents=True)
    (tmp_path / "sim-observations.mcap").rename(nested / "observation" / "sim-observations.mcap")
    assert _evaluate(recovered, observation_dir=nested)["upright"]["status"] == "attention"
    # The tip has not happened yet at the first sample.
    first = _evaluate(standing, observation_dir=nested)["upright"]
    assert first["status"] == "nominal"
    assert first["value"]["trial_samples_considered"] == 1


def test_mid_trial_low_base_height_that_recovers_stays_attention(tmp_path):
    base = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    low = _at(_fallen(base, height=0.30), 1)
    recovered = _at(base, 2)
    _write_sim_recording(tmp_path, [_at(base, 0), low, recovered])
    upright = _evaluate(recovered, observation_dir=tmp_path)["upright"]
    assert upright["status"] == "attention"
    assert upright["value"]["min_base_height_m"] == pytest.approx(0.30)
    assert upright["value"]["fallen"] is True
    assert "earlier in the trial" in upright["reason"]


def test_trial_history_ignores_unreadable_recording_and_other_clocks(tmp_path):
    sample = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    (tmp_path / "sim-observations.mcap").write_bytes(b"not an mcap file")
    assert _evaluate(sample, observation_dir=tmp_path)["upright"]["status"] == "nominal"
    directory = tmp_path / "clock"
    _write_sim_recording(directory, [_at(_tilted(sample, 70.0), 0), _at(sample, 1)])
    later = _at(sample, 1)
    assert _evaluate(later, observation_dir=directory)["upright"]["status"] == "attention"
    assert (
        _evaluate(later, observation_dir=directory, clock="wall-clock")["upright"]["status"]
        == "nominal"
    )


@pytest.mark.parametrize("surface", ["floor", "stair-1", "ramp-ada", "landing-top"])
def test_nominal_walking_pose_with_foot_contacts_on_world_surfaces_is_nominal(surface):
    sample = _tilted(_sim(DATA / "gazebo-g1-sim.mcap")[0], 8.0)
    sample["items"]["contacts"] = [
        {"geom_a": surface, "geom_b": "left_foot", "depth": 0.001},
        {"geom_a": "right_foot", "geom_b": surface, "depth": 0.001},
        {"geom_a": "left_ankle_roll_link_geom_0", "geom_b": surface, "depth": 0.001},
        {"geom_a": "", "geom_b": surface, "depth": 0.001},  # MuJoCo unnamed visual mesh
    ]
    items = _evaluate(sample)
    assert items["upright"]["status"] == "nominal"
    assert items["contacts"]["status"] == "nominal"
    assert items["contacts"]["value"]["non_foot_world_contacts"] == []


@pytest.mark.parametrize(
    "surface", ["stair-1", "ramp-1", "threshold-1", "wall-1", "obstacle-1", "coaming"]
)
@pytest.mark.parametrize(
    "body",
    [
        "pelvis",
        "torso_link",
        "left_shin",
        "left_knee_link_geom_1",
        "right_hip_yaw_link_geom_0",
        "left_hand_collision",
        "right_wrist_yaw_link_geom_2",
    ],
)
def test_named_non_foot_contacts_on_any_world_surface_are_attention(surface, body):
    sample = deepcopy(_sim(DATA / "gazebo-g1-sim.mcap")[0])
    pair = sorted((body, surface))
    sample["items"]["contacts"].append({"geom_a": pair[0], "geom_b": pair[1], "depth": 0.01})
    contacts = _evaluate(sample)["contacts"]
    assert contacts["status"] == "attention"
    assert contacts["value"]["non_foot_world_contacts"] == [body]
    assert body in contacts["value"]["world_contact_bodies"]
    assert surface in contacts["value"]["world_contact_surfaces"]
    assert surface in contacts["reason"]


def test_unnamed_mujoco_contacts_on_stairs_count_only_while_tipped():
    base = _sim(DATA / "mujoco-g1-sim.mcap")[0]
    walking = _tilted(base, 3.5)
    walking["items"]["contacts"] = [{"geom_a": "", "geom_b": "stair-1", "depth": 0.003}]
    assert _evaluate(walking)["contacts"]["status"] == "nominal"
    # Elevated fallen pose: unnamed non-foot stair contacts while tilted past 45 deg.
    fallen = _tilted(base, 63.9, height=0.56)
    fallen["items"]["contacts"] = [
        {"geom_a": "", "geom_b": "stair-1", "depth": 0.0001},
        {"geom_a": "", "geom_b": "stair-2", "depth": 0.0001},
        {"geom_a": "", "geom_b": "floor", "depth": 0.0001},
    ]
    items = _evaluate(fallen)
    assert items["upright"]["status"] == "attention"
    contacts = items["contacts"]
    assert contacts["status"] == "attention"
    assert contacts["value"]["non_foot_world_contacts"] == ["unnamed"]
    assert "stair-1" in contacts["reason"]


def test_elevated_fallen_pose_with_named_stair_contacts_flags_upright_and_contacts():
    sample = _tilted(_sim(DATA / "gazebo-g1-sim.mcap")[0], 63.9, height=0.56)
    sample["items"]["contacts"] = [
        {"geom_a": "pelvis_geom_0", "geom_b": "stair-1", "depth": 0.002},
        {"geom_a": "right_shin", "geom_b": "stair-2", "depth": 0.001},
        {"geom_a": "left_foot", "geom_b": "stair-1", "depth": 0.001},
    ]
    items = _evaluate(sample)
    assert items["upright"]["status"] == "attention"
    assert items["contacts"]["status"] == "attention"
    assert items["contacts"]["value"]["non_foot_world_contacts"] == ["pelvis_geom_0", "right_shin"]
    assert items["contacts"]["value"]["non_foot_floor_contacts"] == []
