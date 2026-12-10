# SPDX-License-Identifier: Apache-2.0
"""Read-only census of the pinned model and the runner's measurement selection.

Run after fetching the pinned assets: ``python -m lpl_g1.collision_audit``.
This does not add geometry, change contact pairs, or run/grade a scenario.
"""

from __future__ import annotations

import json
import logging
import warnings
from importlib.metadata import version

import mujoco

from lpl_g1.pins import fetch, load_pins
from lpl_g1 import _BUNDLED_ROOT
from lpl_g1.runtime import _writable_destination, require_writable_runtime
from lpl_g1.scene import build


def census(model: mujoco.MjModel) -> dict:
    """Distinguish physical contact eligibility, measurement classes and fallback."""
    paired = {int(g) for g in (*model.pair_geom1, *model.pair_geom2)}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        selected, record = collision_geoms(model)
    selected = set(selected)
    fallback = set(record["visual_fallback_bodies"])
    bodies = []
    for b in range(1, model.nbody):
        geoms = [g for g in range(model.ngeom) if model.geom_bodyid[g] == b]
        marked = [
            g for g in geoms if model.geom_contype[g] or model.geom_conaffinity[g] or g in paired
        ]
        body = model.body(b).name
        bodies.append(
            {
                "body": body,
                "geoms": len(geoms),
                "direct_contact_geoms": len(marked),
                "measurement_geoms": len(selected.intersection(geoms)),
                "measurement": (
                    "visual_fallback"
                    if body in fallback
                    else "collision_class"
                    if selected.intersection(geoms)
                    else "no_geometry"
                ),
            }
        )
    return {
        "bodies": bodies,
        "selection": record,
        "explicit_contact_pairs": [
            [model.geom(int(a)).name, model.geom(int(b)).name]
            for a, b in zip(model.pair_geom1, model.pair_geom2)
        ],
        "warnings": [str(w.message) for w in caught],
    }


def audit() -> dict:
    root = require_writable_runtime()
    pins = load_pins(root)["groups"]
    if _BUNDLED_ROOT.is_dir():
        # The enclosing runtime is protected above. Also forbid installed-area
        # aliases anywhere in the already-existing, caller-writable pin cache.
        for group in pins.values():
            for name in group["files"]:
                _writable_destination(root / group["dest"] / name, file=True)
    fetch(root)  # Verify the bytes actually compiled, including cached assets.
    return {
        "configurations": ["stock", "playground"],
        "shared_model": True,
        "runner_version": version("livingproof-sim-mujoco"),
        "model_commit": pins["playground"]["commit"],
        "model_sha256": pins["playground"]["files"][
            "mujoco_playground/_src/locomotion/g1/xmls/g1_mjx_feetonly.xml"
        ]["sha256"],
        **census(build().model),
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))


# Geom selection for this model's census. sim-mujoco 5 does not ship the old observations
# module; the audit keeps the rule the collision-coverage document describes.
COLLISION_RULE = (
    "contype or conaffinity nonzero, or in an explicit contact pair, "
    "plus every geom in the same geom group as those (the robot's collision class)"
)


def log_visual_fallback(bodies: list[str], *, in_manifest: bool = False) -> None:
    """Log one concise INFO note when bodies fall back to visual geoms."""
    if not bodies:
        return
    noun = "body has" if len(bodies) == 1 else "bodies have"
    verb = "uses" if len(bodies) == 1 else "use"
    pronoun = "its" if len(bodies) == 1 else "their"
    where = (
        "manifest wall_intrusion.visual_fallback_bodies"
        if in_manifest
        else "visual_fallback_bodies"
    )
    logging.getLogger(__name__).info(
        "wall intrusion: %d %s no collision geom and %s %s visual geoms (see %s)",
        len(bodies),
        noun,
        verb,
        pronoun,
        where,
    )


def collision_geoms(model: mujoco.MjModel, *, log_fallback: bool = True) -> tuple[list[int], dict]:
    """The robot's collision geoms, and a record of how they were chosen.

    Robots mark collision geometry in different ways: Booster T1 sets contype/conaffinity
    on its collision primitives; the Unitree G1 and Go1 (MuJoCo Playground) zero both and
    collide through explicit ``<pair>`` elements or a few foot geoms, keeping the rest of
    their collision class in one geom group (3). So a geom counts when it collides by
    contype/conaffinity or a pair, or shares a geom group with one that does. Visual-only
    geoms (their own group, contype = conaffinity = 0) never count.

    A body whose geoms are all visual (for example the G1's shoulders, torso and pelvis)
    falls back to those visual geoms, so it is still measured: it is listed in
    ``bodies_without_collision_geoms`` and ``visual_fallback_bodies`` and logged at INFO.
    Visual geoms of a body that has collision geoms stay excluded. A robot with no
    collision geom at all fails closed (ValueError)."""
    robot = [g for g in range(model.ngeom) if model.geom_bodyid[g] != 0]
    paired = {int(g) for g in (*model.pair_geom1, *model.pair_geom2)}
    marked = {g for g in robot if model.geom_contype[g] or model.geom_conaffinity[g] or g in paired}
    if not marked:
        raise ValueError("robot has no collision geoms; wall intrusion cannot be measured")
    groups = sorted({int(model.geom_group[g]) for g in marked})
    chosen = [g for g in robot if g in marked or int(model.geom_group[g]) in groups]
    covered = {int(model.geom_bodyid[g]) for g in chosen}
    uncovered = sorted(
        {model.body(int(model.geom_bodyid[g])).name for g in robot}
        - {model.body(b).name for b in covered}
    )
    if uncovered:
        fallback = set(uncovered)
        chosen = sorted(
            set(chosen)
            | {g for g in robot if model.body(int(model.geom_bodyid[g])).name in fallback}
        )
        if log_fallback:
            log_visual_fallback(uncovered)
    record = {
        "rule": COLLISION_RULE,
        "collision_groups": groups,
        "geoms": len(chosen),
        "bodies_without_collision_geoms": uncovered,
        "visual_fallback_bodies": uncovered,
    }
    return chosen, record
