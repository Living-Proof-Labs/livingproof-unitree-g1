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
