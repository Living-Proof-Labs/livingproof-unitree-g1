# SPDX-License-Identifier: Apache-2.0
"""A caller-supplied world spec for adapter tests.

sim-mujoco 5 does not vendor worlds. The caller passes the parsed spec.
"""

from __future__ import annotations


def pose_world() -> dict:
    """A floor, one wall, and a pose place off the origin named spawn-entrance."""
    return {
        "format": "livingproof-world/0.1",
        "id": "start-place",
        "content_version": "0.1.0",
        "title": "Start place",
        "description": "A floor, one wall, and a pose place off the origin.",
        "units": "m",
        "geometry": [
            {
                "name": "floor",
                "type": "box",
                "role": "floor",
                "centre": [0.0, 0.0, -0.05],
                "size": [6.0, 1.8, 0.1],
            },
            {
                "name": "side-wall",
                "type": "box",
                "role": "wall",
                "centre": [0.0, 0.825, 1.25],
                "size": [6.0, 0.15, 2.5],
            },
        ],
        "places": [
            {
                "name": "spawn-entrance",
                "type": "pose",
                "position": [-2.5, 0.0, 0.0],
                "yaw_deg": 0.0,
            }
        ],
    }
