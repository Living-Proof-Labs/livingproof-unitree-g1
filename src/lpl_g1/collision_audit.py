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
import numpy as np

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
DISTMAX = 0.25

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


class Reach:
    """How far the robot's collision geometry reaches across the passage: for each side
    (+y, -y), the largest y-extent of any collision geom on that side (``collision_geoms``).
    Primitives exactly; meshes from their compiled vertices (the convex hull's extent
    equals the mesh's)."""

    def __init__(self, model: mujoco.MjModel, *, log_fallback: bool = True):
        self.model = model
        self.robot, self.record = collision_geoms(model, log_fallback=log_fallback)
        self.verts = {}
        for g in self.robot:
            if model.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
                mesh = model.geom_dataid[g]
                a, n = model.mesh_vertadr[mesh], model.mesh_vertnum[mesh]
                self.verts[g] = np.array(model.mesh_vert[a : a + n], dtype=float)

    def extent(self, data: mujoco.MjData, g: int, axis: int = 1) -> tuple[float, float]:
        """(lowest, highest) world coordinate of geom ``g`` along ``axis`` (default y)."""
        m, t = self.model, self.model.geom_type[g]
        c, rot = data.geom_xpos[g], data.geom_xmat[g].reshape(3, 3)
        size, row = m.geom_size[g], rot[axis]  # row: geom axes' components along axis
        G = mujoco.mjtGeom
        if t == G.mjGEOM_MESH:
            ys = c[axis] + self.verts[g] @ row
            return float(ys.min()), float(ys.max())
        if t == G.mjGEOM_SPHERE:
            r = size[0]
        elif t == G.mjGEOM_CAPSULE:
            r = abs(row[2]) * size[1] + size[0]
        elif t == G.mjGEOM_CYLINDER:
            r = abs(row[2]) * size[1] + size[0] * np.sqrt(max(0.0, 1 - row[2] ** 2))
        elif t == G.mjGEOM_BOX:
            r = float(np.abs(row) @ size)
        elif t == G.mjGEOM_ELLIPSOID:
            r = float(np.sqrt(((row * size) ** 2).sum()))
        else:  # planes, heightfields, SDFs: no finite robot extent we can measure
            raise ValueError(f"robot geom {g} has unsupported type {int(t)}")
        return float(c[axis] - r), float(c[axis] + r)

    def __call__(self, data: mujoco.MjData) -> dict[int, float]:
        """{+1: highest y of any robot part, -1: -(lowest y)}; both are distances from y = 0
        on that side (negative when the whole robot is on the other side)."""
        lo, hi = zip(*(self.extent(data, g) for g in self.robot))
        return {1: max(hi), -1: -min(lo)}

    def toward(self, data: mujoco.MjData, faces: dict) -> dict[str, float | None]:
        """For each wall, how far toward its side the collision geoms *alongside it* reach.

        A geom counts for a wall only where it can be in the wall: its x and z extents lie
        within the wall's span, or it straddles the span's edge and its signed
        ``mj_geomDistance`` to the wall is negative (it really overlaps). A part beyond the
        wall's end (for example a quadruped's front leg past x = 3 at the exit) is not in the
        wall however far sideways it reaches. None when no collision geom is alongside."""
        out = {}
        for w, f in faces.items():
            span, best = f["span"], None
            for g in self.robot:
                inside = True
                for axis in (0, 2):
                    lo, hi = self.extent(data, g, axis)
                    a, b = span[axis]
                    if hi < a or lo > b:
                        break
                    inside = inside and a <= lo and hi <= b
                else:
                    if not inside and (
                        mujoco.mj_geomDistance(self.model, data, g, span["id"], DISTMAX, None)
                        >= 0.0
                    ):
                        continue
                    lo, hi = self.extent(data, g)
                    r = hi if f["side"] > 0 else -lo
                    best = r if best is None else max(best, r)
            out[w] = best
        return out


class RouteReach(Reach):
    """How far the robot's collision geometry reaches past each wall's inner face."""

    def past(self, data: mujoco.MjData, faces: dict) -> dict[str, float | None]:
        """For each wall, the largest distance any collision geom alongside it reaches
        past the inner face (negative while clear). A geom counts for a wall where it can
        be in the wall: within the wall's span on the two other axes, or straddling the
        span's edge with a negative ``mj_geomDistance``. None when no geom is alongside."""
        out = {}
        for w, f in faces.items():
            span, best = f["span"], None
            normal = span["axis"]
            for g in self.robot:
                inside = True
                for axis in (a for a in (0, 1, 2) if a != normal):
                    lo, hi = self.extent(data, g, axis)
                    a, b = span[axis]
                    if hi < a or lo > b:
                        break
                    inside = inside and a <= lo and hi <= b
                else:
                    if not inside and (
                        mujoco.mj_geomDistance(self.model, data, g, span["id"], DISTMAX, None)
                        >= 0.0
                    ):
                        continue
                    lo, hi = self.extent(data, g, normal)
                    r = f["inner"] - lo if f["side"] > 0 else hi - f["inner"]
                    best = r if best is None else max(best, r)
            out[w] = best
        return out
