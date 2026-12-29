# SPDX-License-Identifier: Apache-2.0
"""Unitree G1 health adapter, registered as `lpl_g1` under `livingproof.health_adapters`.

The adapter implements the livingproof-health 1.8.0 adapter contract
(`declared_items()` and `evaluate(observation)`; see livingproof-health
`docs/health-adapters.md`). It reports robot-wellness items for the G1 from one
`livingproof-health/1` observation snapshot:

- `upright`: pelvis base height and tilt, against the G1 configuration profile's
  nominal base height (0.73 m playground, 0.78 m stock) and fall base height (0.5 m),
  and against a maximum pelvis tilt of 45 degrees from the world vertical.
  Uprightness is evaluated across the trial so far: the minimum base height and peak
  tilt of this observation and of every earlier simulator observation in the run's
  observation directory, so a tip or fall earlier in the trial stays reported after it.
- `joint_tracking`: measured joint positions versus `actuator_targets`. Simulator
  observations carry the joints and the robot observations (`/robot/observation`,
  recorded beside them as `observations.mcap`) carry the targets, so the adapter
  pairs them by timestamp through `observation_dir` when the snapshot has only one.
- `contacts`: world contacts and contacts of non-foot bodies (a fall indicator).
  Non-foot contacts count against any world surface (floor, stairs, ramps, landings,
  thresholds, coamings, bumps, walls, obstacles), not only `floor`. Unitree G1 foot
  geoms are `left_foot` and `right_foot`. MuJoCo records unnamed robot geoms, including
  the visual meshes that touch the floor while walking, with an empty geom name, so an
  unnamed contact with a world surface other than the floor counts as non-foot only
  while the pelvis tilt is above 45 degrees.
- `imu.local_linvel_pelvis`, `imu.gyro_pelvis`, `imu.orientation_pelvis`: pelvis IMU
  signals and their freshness.
- Real-robot-only Unitree topics (`real_robot_only=True`): `/lowstate` BMS battery,
  motor temperatures, motor torques, motor currents and node/topic liveness. They are
  declared so they are never silently omitted, and reported as `unknown` when the
  observation does not carry them (as in simulation recordings).

Health is advisory: nothing here produces or changes a Scenario or Run verdict.
Missing data is not healthy: absent, partial or malformed signals are `unknown` or
`partial`, never `nominal`.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path

from livingproof_health import HealthItem, HealthItemResult, Threshold

from lpl_g1 import ROOT

CONFIGURATIONS = ("playground", "stock")
DEFAULT_CONFIGURATION = "playground"

# Maximum pelvis tilt from the world vertical that still counts as upright. Recorded
# Unitree G1 walking stays below 12 degrees (peak 11.1 degrees on the Gazebo
# walk-ramp-ada-incline run of release-qualification 52478015761), while a fall reaches
# 45 degrees and beyond (peak 48.5 degrees on the Gazebo walk-floor-uneven run
# 01a2c0d6-8f13-771a-8355-6603db2353e5).
MAX_TILT_DEG = 45.0
# Quaternion round-off can put an exactly 45 degree pose a few 1e-14 degrees above the
# limit, so a tilt within this tolerance of the limit still counts as at the limit.
_TILT_TOLERANCE_DEG = 1e-9


def _exceeds_tilt_limit(tilt: float | None) -> bool:
    return tilt is not None and tilt > MAX_TILT_DEG + _TILT_TOLERANCE_DEG


MAX_TILT_SOURCE = (
    "lpl_g1.health MAX_TILT_DEG (chosen: above the recorded Unitree G1 walking envelope, "
    "peak 11.1 deg, and at the clearly fallen range of 45 deg and beyond)"
)

# Simulator and robot observations are recorded at the 50 Hz control rate (20 ms). A signal
# older than five control periods (100 ms) at the evaluation time is stale.
STALE_AFTER_NS = 100_000_000

UPRIGHT = "upright"
JOINT_TRACKING = "joint_tracking"
CONTACTS = "contacts"
IMU_SIGNALS = {
    "imu.local_linvel_pelvis": ("local_linvel_pelvis", "m/s", 3),
    "imu.gyro_pelvis": ("gyro_pelvis", "rad/s", 3),
    "imu.orientation_pelvis": ("orientation_pelvis", "1", 4),
}
REAL_ROBOT_ONLY_ITEMS = {
    "real.battery": (
        ("battery", "bms", "battery_percent", "soc"),
        "Unitree /lowstate BMS battery state of charge",
        "percent",
    ),
    "real.motor_temperature": (
        ("motor_temperature", "motor_temperatures", "temperature", "temperatures"),
        "Unitree /lowstate motor temperatures",
        "degC",
    ),
    "real.motor_torque": (
        ("motor_torque", "motor_torques", "torque", "torques", "tau_est"),
        "Unitree /lowstate motor torques",
        "N*m",
    ),
    "real.motor_current": (
        ("motor_current", "motor_currents", "current", "currents"),
        "Unitree /lowstate motor currents",
        "A",
    ),
    "real.liveness": (
        ("liveness", "topic_liveness", "node_liveness"),
        "Unitree G1 node and topic liveness",
        None,
    ),
}

_FOOT_BODIES = ("left_foot", "right_foot")
# Named Unitree G1 geoms in the Playground G1 MJCF (g1_mjx_feetonly.xml).
_ROBOT_GEOMS = frozenset(
    {
        "left_foot",
        "right_foot",
        "left_thigh",
        "right_thigh",
        "left_shin",
        "right_shin",
        "left_hand_collision",
        "right_hand_collision",
    }
)
# Unitree G1 body names in the Playground G1 MJCF. Gazebo names unnamed colliders
# "<body>_geom_<n>"; MuJoCo records unnamed geoms as "".
_ROBOT_BODIES = frozenset(
    {
        "pelvis",
        "left_hip_pitch_link",
        "left_hip_roll_link",
        "left_hip_yaw_link",
        "left_knee_link",
        "left_ankle_pitch_link",
        "left_ankle_roll_link",
        "right_hip_pitch_link",
        "right_hip_roll_link",
        "right_hip_yaw_link",
        "right_knee_link",
        "right_ankle_pitch_link",
        "right_ankle_roll_link",
        "waist_yaw_link",
        "waist_roll_link",
        "torso_link",
        "left_shoulder_pitch_link",
        "left_shoulder_roll_link",
        "left_shoulder_yaw_link",
        "left_elbow_link",
        "left_wrist_roll_link",
        "left_wrist_pitch_link",
        "left_wrist_yaw_link",
        "right_shoulder_pitch_link",
        "right_shoulder_roll_link",
        "right_shoulder_yaw_link",
        "right_elbow_link",
        "right_wrist_roll_link",
        "right_wrist_pitch_link",
        "right_wrist_yaw_link",
    }
)
# The feet are the only geoms on the ankle roll links.
_FOOT_LINKS = ("left_ankle_roll_link", "right_ankle_roll_link")
_GAZEBO_GEOM_SUFFIX = "_geom_"
# World geometry names declared by the livingproof worlds, used only when neither
# side of a contact is a recognized Unitree G1 geom.
_WORLD_PREFIXES = (
    "floor",
    "ground",
    "stair",
    "step",
    "ramp",
    "landing",
    "threshold",
    "coaming",
    "wall",
    "bump",
    "debris",
    "obstacle",
    "jamb",
    "platform",
)
_MCAP_CLOCK = "mcap-log-time"
_target_cache: dict[tuple[str, int, int], dict[int, tuple[dict, int]]] = {}


def _finite(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _profile_heights(configuration: str) -> dict[str, dict]:
    profile = json.loads((Path(ROOT) / "configurations" / f"{configuration}.json").read_text())
    locomotion = profile["locomotion"]
    return {key: locomotion[key] for key in ("nominal_base_height", "fall_base_height")}


def _source(configuration: str, key: str) -> str:
    entry = _profile_heights(configuration)[key]
    origin = entry.get("ref") or entry.get("reason") or ""
    return (
        f"lpl_g1 configurations/{configuration}.json locomotion.{key} "
        f"({entry['source']}{': ' + origin if origin else ''})"
    )


def _items(snapshot) -> Mapping:
    items = snapshot.get("items") if isinstance(snapshot, Mapping) else None
    return items if isinstance(items, Mapping) else {}


def _availability(snapshot, key) -> str | None:
    availability = snapshot.get("availability") if isinstance(snapshot, Mapping) else None
    state = availability.get(key) if isinstance(availability, Mapping) else None
    return state if isinstance(state, str) else None


def _snapshot_time(snapshot, fallback: int) -> int:
    time_ns = snapshot.get("time_ns") if isinstance(snapshot, Mapping) else None
    return time_ns if type(time_ns) is int and time_ns >= 0 else fallback


def _unknown(item_id, reason, status="unknown") -> HealthItemResult:
    return HealthItemResult(item_id, status, None, None, reason)


def tilt_degrees(orientation: Mapping) -> float | None:
    """Angle in degrees between the pelvis vertical axis and the world vertical."""
    try:
        w, x, y, z = (orientation[k] for k in ("w", "x", "y", "z"))
    except (KeyError, TypeError):
        return None
    if not all(_finite(v) for v in (w, x, y, z)):
        return None
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm == 0:
        return None
    x, y = x / norm, y / norm
    cosine = max(-1.0, min(1.0, 1.0 - 2.0 * (x * x + y * y)))
    return math.degrees(math.acos(cosine))


def _gazebo_base(name: str) -> str | None:
    base, sep, index = name.rpartition(_GAZEBO_GEOM_SUFFIX)
    return base if sep and index.isdigit() else None


def _is_foot(name: str) -> bool:
    """Unitree G1 foot geoms, including Gazebo ankle-roll-link collider names."""
    if name in _FOOT_BODIES:
        return True
    base = _gazebo_base(name)
    return base is not None and base in _FOOT_BODIES + _FOOT_LINKS


def _is_robot_geom(name: str) -> bool:
    if name == "" or _is_foot(name) or name in _ROBOT_GEOMS or name in _ROBOT_BODIES:
        return True
    base = _gazebo_base(name)
    return base is not None and (base in _ROBOT_BODIES or base in _ROBOT_GEOMS)


def _is_world_geom(name: str) -> bool:
    low = name.strip().lower()
    return bool(low) and low.startswith(_WORLD_PREFIXES)


def _robot_world_pair(a: str, b: str) -> tuple[str, str] | None:
    """Return (robot_geom, world_geom) for a robot-world contact, else None.

    Simulators record only contacts between the robot and the world, with the pair
    sorted by name, so either side may be the robot. Robot self-contacts and
    world-world pairs return None.
    """
    a_robot, b_robot = _is_robot_geom(a), _is_robot_geom(b)
    if a_robot and not b_robot:
        return a, b
    if b_robot and not a_robot:
        return b, a
    if a_robot and b_robot:
        return None
    a_world, b_world = _is_world_geom(a), _is_world_geom(b)
    if a_world and not b_world:
        return b, a
    if b_world and not a_world:
        return a, b
    return None


_history_cache: dict[tuple[str, int, int], list[tuple[int, float | None, float | None]]] = {}


def _trial_history(observation_dir, clock, time_ns):
    """Return (time_ns, base height, tilt) of simulator observations up to time_ns.

    Returns None when no sibling simulator recording can be read.
    """
    if observation_dir is None or clock not in (None, _MCAP_CLOCK):
        return None
    directory = Path(observation_dir)
    for base in (directory, directory / "observation"):
        path = base / "sim-observations.mcap"
        if path.is_file():
            break
    else:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    cache_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    samples = _history_cache.get(cache_key)
    if samples is None:
        from livingproof_health.recording import read_mcap

        samples = []
        try:
            for sample in read_mcap(path, topic="/sim/observation"):
                at = sample.get("time_ns")
                if type(at) is not int or at < 0:
                    continue
                pose = _items(sample).get("base_pose")
                if not isinstance(pose, Mapping):
                    continue
                position = pose.get("position")
                height = position.get("z") if isinstance(position, Mapping) else None
                orientation = pose.get("orientation")
                tilt = tilt_degrees(orientation) if isinstance(orientation, Mapping) else None
                samples.append((at, height if _finite(height) else None, tilt))
        except Exception:  # unreadable evidence is missing data, not health
            return None
        if len(_history_cache) > 8:
            _history_cache.clear()
        _history_cache[cache_key] = samples
    return [entry for entry in samples if entry[0] <= time_ns]


def _configuration(behavior) -> tuple[str, str | None]:
    if isinstance(behavior, Mapping) and behavior.get("configuration") is not None:
        name = behavior["configuration"]
        if isinstance(name, str) and name in CONFIGURATIONS:
            return name, None
        return DEFAULT_CONFIGURATION, f"unknown configuration {name!r} in behavior context"
    return DEFAULT_CONFIGURATION, None


class G1HealthAdapter:
    """Reference Unitree G1 health adapter (`livingproof.health_adapters` name `lpl_g1`)."""

    def declared_items(self) -> tuple[HealthItem, ...]:
        heights = {name: _profile_heights(name) for name in CONFIGURATIONS}
        upright_thresholds = (
            [
                Threshold(
                    f"nominal_base_height.{name}",
                    heights[name]["nominal_base_height"]["value"],
                    "m",
                    ">=",
                    _source(name, "nominal_base_height"),
                )
                for name in CONFIGURATIONS
            ]
            + [
                Threshold(
                    f"fall_base_height.{name}",
                    heights[name]["fall_base_height"]["value"],
                    "m",
                    ">=",
                    _source(name, "fall_base_height"),
                )
                for name in CONFIGURATIONS
            ]
            + [Threshold("max_tilt_deg", MAX_TILT_DEG, "deg", "<=", MAX_TILT_SOURCE)]
        )
        items = [
            HealthItem(
                UPRIGHT,
                "G1 pelvis upright: base height at or above the configuration's fall base "
                "height (0.5 m) and pelvis tilt at or below 45 deg, evaluated across the "
                "trial so far (minimum base height and peak tilt); nominal base height "
                "0.73 m (playground) / 0.78 m (stock)",
                unit="m",
                thresholds=tuple(upright_thresholds),
                stale_after_ns=STALE_AFTER_NS,
            ),
            HealthItem(
                JOINT_TRACKING,
                "G1 joint tracking: largest absolute difference between measured joint "
                "positions and actuator_targets",
                unit="rad",
                stale_after_ns=STALE_AFTER_NS,
            ),
            HealthItem(
                CONTACTS,
                "G1 world contacts and falls: number of contacts, bodies touching world "
                "surfaces, and non-foot contacts against any world surface",
                unit="count",
                thresholds=tuple(
                    Threshold(
                        f"fall_base_height.{name}",
                        heights[name]["fall_base_height"]["value"],
                        "m",
                        ">=",
                        _source(name, "fall_base_height"),
                    )
                    for name in CONFIGURATIONS
                ),
                stale_after_ns=STALE_AFTER_NS,
            ),
        ]
        descriptions = {
            "imu.local_linvel_pelvis": "G1 pelvis IMU local linear velocity freshness",
            "imu.gyro_pelvis": "G1 pelvis IMU angular velocity (gyro) freshness",
            "imu.orientation_pelvis": "G1 pelvis IMU orientation freshness",
        }
        for item_id, (_, unit, _) in IMU_SIGNALS.items():
            items.append(
                HealthItem(item_id, descriptions[item_id], unit=unit, stale_after_ns=STALE_AFTER_NS)
            )
        for item_id, (_, description, unit) in REAL_ROBOT_ONLY_ITEMS.items():
            items.append(
                HealthItem(
                    item_id,
                    description,
                    unit=unit,
                    real_robot_only=True,
                    stale_after_ns=STALE_AFTER_NS,
                )
            )
        return tuple(items)

    def evaluate(self, observation) -> list[HealthItemResult]:
        snapshot = observation.snapshot
        if not isinstance(snapshot, Mapping):
            return []  # nothing observed: declared items become not_checked / unknown
        configuration, configuration_error = _configuration(observation.behavior)
        observed = _snapshot_time(snapshot, observation.time_ns)
        results = [
            self._upright(snapshot, observation, configuration, configuration_error, observed),
            self._joint_tracking(snapshot, observation, observed),
            self._contacts(snapshot, configuration, configuration_error, observed),
        ]
        results.extend(self._imu(snapshot, observed))
        results.extend(self._real_robot_only(snapshot, observed))
        return results

    # --- upright / posture -------------------------------------------------------------

    def _upright(self, snapshot, observation, configuration, configuration_error, observed):
        if configuration_error:
            return _unknown(UPRIGHT, configuration_error)
        pose = _items(snapshot).get("base_pose")
        if not isinstance(pose, Mapping):
            return _unknown(UPRIGHT, "base_pose not recorded in this observation")
        position = pose.get("position")
        height = position.get("z") if isinstance(position, Mapping) else None
        if not _finite(height):
            return _unknown(UPRIGHT, "base_pose height missing or invalid")
        heights = _profile_heights(configuration)
        nominal = heights["nominal_base_height"]["value"]
        fall = heights["fall_base_height"]["value"]
        orientation = pose.get("orientation")
        tilt = tilt_degrees(orientation) if isinstance(orientation, Mapping) else None
        # Across the trial so far: earlier simulator observations plus this one.
        history = _trial_history(observation.observation_dir, observation.clock, observed)
        heights_seen = [height]
        tilts_seen = [tilt] if tilt is not None else []
        earlier = 0
        skipped_self = False
        for at, past_height, past_tilt in history or ():
            if not skipped_self and at == observed:
                skipped_self = True  # this observation itself, recorded in the sibling file
                continue
            earlier += 1
            if past_height is not None:
                heights_seen.append(past_height)
            if past_tilt is not None:
                tilts_seen.append(past_tilt)
        min_height = min(heights_seen)
        peak_tilt = max(tilts_seen) if tilts_seen else None
        tilted = _exceeds_tilt_limit(peak_tilt)
        value = {
            "base_height_m": height,
            "tilt_deg": tilt,
            "min_base_height_m": min_height,
            "peak_tilt_deg": peak_tilt,
            "trial_samples_considered": earlier + 1,
            "configuration": configuration,
            "nominal_base_height_m": nominal,
            "fall_base_height_m": fall,
            "max_tilt_deg": MAX_TILT_DEG,
            "below_nominal_base_height": height < nominal,
            "fallen": min_height < fall,
            "tilted": tilted,
        }
        if min_height < fall:
            when = "" if min_height == height else " earlier in the trial"
            return HealthItemResult(
                UPRIGHT,
                "attention",
                value,
                observed,
                f"base height {min_height:.3f} m{when} below the {configuration} fall base "
                f"height {fall} m (fallen)",
            )
        if tilted:
            when = "" if tilt is not None and peak_tilt == tilt else " earlier in the trial"
            return HealthItemResult(
                UPRIGHT,
                "attention",
                value,
                observed,
                f"pelvis tilt {peak_tilt:.1f} deg{when} above the maximum upright tilt "
                f"{MAX_TILT_DEG:g} deg (tipped or fallen)",
            )
        if tilt is None:
            return HealthItemResult(
                UPRIGHT,
                "partial",
                value,
                observed,
                "base height recorded but orientation (tilt) missing or invalid",
            )
        return HealthItemResult(UPRIGHT, "nominal", value, observed, None)

    # --- joint tracking ----------------------------------------------------------------

    def _joint_tracking(self, snapshot, observation, observed):
        items = _items(snapshot)
        joints = items.get("joints")
        targets = items.get("actuator_targets")
        joint_time = observed
        target_time = observed
        note = None
        if not isinstance(targets, Mapping) or not targets:
            found = _paired(
                observation.observation_dir,
                "observations.mcap",
                "/robot/observation",
                "actuator_targets",
                observed,
            )
            if found is None:
                return _unknown(
                    JOINT_TRACKING,
                    "actuator_targets not available in this observation or beside it "
                    "(observations.mcap)",
                )
            targets, target_time = found
            note = "actuator_targets from /robot/observation"
        if not isinstance(joints, Mapping) or not joints:
            found = _paired(
                observation.observation_dir,
                "sim-observations.mcap",
                "/sim/observation",
                "joints",
                observed,
            )
            if found is None:
                return _unknown(
                    JOINT_TRACKING,
                    "joint positions not available in this observation or beside it "
                    "(sim-observations.mcap)",
                )
            joints, joint_time = found
            note = "joints from /sim/observation"
        errors = {}
        missing = []
        for name, target in targets.items():
            joint = joints.get(name)
            position = joint.get("position") if isinstance(joint, Mapping) else None
            if _finite(target) and _finite(position):
                errors[name] = abs(position - target)
            else:
                missing.append(name)
        if not errors:
            return _unknown(JOINT_TRACKING, "no joint has both a measured position and a target")
        worst = max(errors, key=errors.get)
        value = {
            "max_abs_error_rad": errors[worst],
            "rms_error_rad": math.sqrt(sum(e * e for e in errors.values()) / len(errors)),
            "worst_joint": worst,
            "joints_compared": len(errors),
            "joints_missing": sorted(missing),
        }
        at = min(joint_time, target_time)
        if missing:
            return HealthItemResult(
                JOINT_TRACKING,
                "partial",
                value,
                at,
                f"{len(missing)} target joints lack a measured position",
            )
        return HealthItemResult(JOINT_TRACKING, "nominal", value, at, note)

    # --- contacts / falls --------------------------------------------------------------

    def _contacts(self, snapshot, configuration, configuration_error, observed):
        contacts = _items(snapshot).get("contacts")
        state = _availability(snapshot, "contacts")
        if not isinstance(contacts, list):
            return _unknown(CONTACTS, "contacts not recorded in this observation")
        floor_bodies = set()
        world_bodies = set()
        unnamed_pairs = []
        world_surfaces = set()
        non_foot_surfaces = set()
        for contact in contacts:
            if not isinstance(contact, Mapping):
                continue
            a, b = contact.get("geom_a"), contact.get("geom_b")
            if not isinstance(a, str) or not isinstance(b, str):
                continue
            pair = _robot_world_pair(a, b)
            if pair is None:
                continue
            body, surface = pair
            label = body or "unnamed"
            if label == "unnamed":
                unnamed_pairs.append((label, surface))
            world_bodies.add(label)
            world_surfaces.add(surface or "unnamed")
            if surface.startswith("floor"):
                floor_bodies.add(label)
            if label != "unnamed" and not _is_foot(label):
                non_foot_surfaces.add(surface or "unnamed")
        pose = _items(snapshot).get("base_pose")
        position = pose.get("position") if isinstance(pose, Mapping) else None
        height = position.get("z") if isinstance(position, Mapping) else None
        orientation = pose.get("orientation") if isinstance(pose, Mapping) else None
        tilt = tilt_degrees(orientation) if isinstance(orientation, Mapping) else None
        # MuJoCo records every unnamed robot geom as "": the visual meshes (which can
        # touch the floor, and unnamed geoms other surfaces, during normal walking) and
        # the non-foot geoms alike. An unnamed contact with a world surface other than
        # the floor is therefore counted as non-foot only while the pelvis is tipped
        # past the upright tilt limit.
        unnamed_tipped = (
            "unnamed" in world_bodies
            and tilt is not None
            and _exceeds_tilt_limit(tilt)
            and any(not surface.startswith("floor") for body, surface in unnamed_pairs)
        )
        if unnamed_tipped:
            non_foot_surfaces.update(
                surface for body, surface in unnamed_pairs if not surface.startswith("floor")
            )
        non_foot = sorted(
            b for b in world_bodies if not _is_foot(b) and (b != "unnamed" or unnamed_tipped)
        )
        fall = None
        if not configuration_error:
            fall = _profile_heights(configuration)["fall_base_height"]["value"]
        fallen = _finite(height) and fall is not None and height < fall
        value = {
            "contact_count": len(contacts),
            "floor_contact_bodies": sorted(floor_bodies),
            "world_contact_bodies": sorted(world_bodies),
            "world_contact_surfaces": sorted(world_surfaces),
            "non_foot_floor_contacts": sorted(
                b for b in floor_bodies if not _is_foot(b) and b != "unnamed"
            ),
            "non_foot_world_contacts": non_foot,
            "base_height_m": height if _finite(height) else None,
            "fallen_by_base_height": fallen if _finite(height) and fall is not None else None,
        }
        if fallen:
            return HealthItemResult(
                CONTACTS,
                "attention",
                value,
                observed,
                f"base height {height:.3f} m below the fall base height {fall} m (fallen)",
            )
        if non_foot:
            return HealthItemResult(
                CONTACTS,
                "attention",
                value,
                observed,
                "non-foot bodies touching world surfaces ("
                + ", ".join(sorted(non_foot_surfaces))
                + "): "
                + ", ".join(non_foot),
            )
        if state == "partial":
            return HealthItemResult(
                CONTACTS, "partial", value, observed, "some recorded contacts were malformed"
            )
        return HealthItemResult(CONTACTS, "nominal", value, observed, None)

    # --- pelvis IMU --------------------------------------------------------------------

    def _imu(self, snapshot, observed):
        sensors = _items(snapshot).get("sensors")
        results = []
        for item_id, (name, _, size) in IMU_SIGNALS.items():
            if not isinstance(sensors, Mapping):
                results.append(_unknown(item_id, "sensors not recorded in this observation"))
                continue
            if name not in sensors:
                results.append(_unknown(item_id, f"{name} not recorded in this observation"))
                continue
            reading = sensors[name]
            if reading is None:
                results.append(_unknown(item_id, f"{name} recorded as unavailable"))
                continue
            if (
                not isinstance(reading, list)
                or len(reading) != size
                or not all(_finite(v) for v in reading)
            ):
                results.append(_unknown(item_id, f"{name} malformed or non-finite", "partial"))
                continue
            results.append(HealthItemResult(item_id, "nominal", list(reading), observed, None))
        return results

    # --- real-robot-only Unitree topics ------------------------------------------------

    def _real_robot_only(self, snapshot, observed):
        items = _items(snapshot)
        sensors = items.get("sensors") if isinstance(items.get("sensors"), Mapping) else {}
        results = []
        for item_id, (keys, _, _) in REAL_ROBOT_ONLY_ITEMS.items():
            value = None
            for key in keys:
                if key in items and items[key] is not None:
                    value = items[key]
                    break
                if key in sensors and sensors[key] is not None:
                    value = sensors[key]
                    break
            if value is None:
                continue  # undeclared-by-observation: framework reports unknown
            if _valid_reading(value):
                results.append(HealthItemResult(item_id, "nominal", value, observed, None))
            else:
                results.append(_unknown(item_id, "recorded real-robot reading malformed"))
        return results


def _valid_reading(value) -> bool:
    if _finite(value) or type(value) is bool:
        return True
    if isinstance(value, list):
        return bool(value) and all(_finite(v) for v in value)
    if isinstance(value, Mapping):
        return bool(value) and all(_valid_reading(v) for v in value.values())
    if isinstance(value, str):
        return bool(value)
    return False


def _robot_targets(directory: Path, filename: str, topic: str, key: str):
    """Map time_ns -> (signal, time_ns) from a sibling recording, cached by file identity."""
    for base in (directory, directory / "observation"):
        path = base / filename
        if path.is_file():
            break
    else:
        return None
    stat = path.stat()
    cache_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    if cache_key in _target_cache:
        return _target_cache[cache_key]
    from livingproof_health.recording import read_mcap

    table: dict[int, tuple[dict, int]] = {}
    try:
        for sample in read_mcap(path, topic=topic):
            signal = _items(sample).get(key)
            time_ns = sample.get("time_ns")
            if isinstance(signal, Mapping) and signal and type(time_ns) is int:
                table[time_ns] = (dict(signal), time_ns)
    except Exception:  # unreadable evidence is missing data, not health
        table = {}
    if len(_target_cache) > 8:
        _target_cache.clear()
    _target_cache[cache_key] = table
    return table


def _paired(observation_dir, filename, topic, key, time_ns):
    if observation_dir is None:
        return None
    table = _robot_targets(Path(observation_dir), filename, topic, key)
    if not table:
        return None
    return table.get(time_ns)
