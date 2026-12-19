# SPDX-License-Identifier: Apache-2.0
"""Reactive horizontal rangefinder steering for the G1 locomotion adapter.

Uses five horizontal head-mounted rangefinder rays on ``torso_link`` (front,
front-left, front-right, left, right) to center between side surfaces and steer
smoothly toward open space when an obstacle blocks the forward path.

Scenario- and world-neutral: operates purely on instantaneous local range
measurements. When rangefinder readings are absent, the robot is in open space,
or an explicit non-zero yaw rate or non-positive forward speed is commanded, the
incoming velocity command passes through unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import Any

RANGE_SENSOR_BODY = "torso_link"
RANGE_SITE_POS = "0.0 0.0 0.55"

# (sensor/site name, ray direction as MuJoCo site +z axis in torso_link frame)
RANGE_SENSOR_SITES: tuple[tuple[str, str], ...] = (
    ("range_front", "1 0 0"),
    ("range_front_left", "0.707107 0.707107 0"),
    ("range_front_right", "0.707107 -0.707107 0"),
    ("range_left", "0 1 0"),
    ("range_right", "0 -1 0"),
)
RANGE_SENSORS: tuple[str, ...] = tuple(name for name, _ in RANGE_SENSOR_SITES)

MAX_RANGE_M = 4.0
SIDE_CLIP_M = 1.5
DIAG_CLIP_M = 2.5
FRONT_TURN_M = 1.65
FRONT_STOP_M = 1.15
TURN_YAW_RATE = 0.80
TURN_COMMIT_THRESHOLD_M = 0.10
SIDE_CENTER_GAIN = 0.45
DIAG_CENTER_GAIN = 0.20
MAX_CENTER_YAW_RATE = 0.45


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _read_range(sensor_values: Mapping[str, Any], name: str) -> float | None:
    raw = sensor_values.get(name)
    if raw is None or len(raw) == 0:
        return None
    distance = float(raw[0])
    if not math.isfinite(distance) or distance < 0.0:
        return MAX_RANGE_M
    return min(distance, MAX_RANGE_M)


class RangefinderSteerer:
    """Adjust ``[vx, vy, yaw_rate]`` using local horizontal rangefinder rays."""

    def __init__(self) -> None:
        self._turn_direction = 0.0

    def adjust(self, sensors: Mapping[str, Any], velocity: Sequence[float]) -> list[float]:
        vx, vy, yaw_rate = float(velocity[0]), float(velocity[1]), float(velocity[2])
        if vx <= 0.0 or abs(yaw_rate) > 1e-6:
            return [vx, vy, yaw_rate]

        sensor_values = sensors.get("sensors")
        if not isinstance(sensor_values, Mapping):
            return [vx, vy, yaw_rate]

        readings = [_read_range(sensor_values, name) for name in RANGE_SENSORS]
        if any(value is None for value in readings):
            return [vx, vy, yaw_rate]

        front, front_left, front_right, left, right = (float(v) for v in readings)
        clipped_left = min(left, SIDE_CLIP_M)
        clipped_right = min(right, SIDE_CLIP_M)
        clipped_front_left = min(front_left, DIAG_CLIP_M)
        clipped_front_right = min(front_right, DIAG_CLIP_M)
        openness_diff = (clipped_left - clipped_right) + 0.7 * (
            clipped_front_left - clipped_front_right
        )

        if front < FRONT_TURN_M:
            if self._turn_direction == 0.0 and abs(openness_diff) > TURN_COMMIT_THRESHOLD_M:
                self._turn_direction = 1.0 if openness_diff > 0.0 else -1.0
            direction = (
                self._turn_direction
                if self._turn_direction != 0.0
                else (1.0 if openness_diff >= 0.0 else -1.0)
            )
            steered_yaw = direction * TURN_YAW_RATE
            if front <= FRONT_STOP_M:
                steered_vx = 0.0
            else:
                scale = (front - FRONT_STOP_M) / (FRONT_TURN_M - FRONT_STOP_M)
                steered_vx = vx * scale
            return [steered_vx, vy, steered_yaw]

        self._turn_direction = 0.0
        center_yaw = _clamp(
            SIDE_CENTER_GAIN * (clipped_left - clipped_right)
            + DIAG_CENTER_GAIN * (clipped_front_left - clipped_front_right),
            -MAX_CENTER_YAW_RATE,
            MAX_CENTER_YAW_RATE,
        )
        return [vx, vy, center_yaw]
