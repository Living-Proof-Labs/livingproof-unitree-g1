# SPDX-License-Identifier: Apache-2.0
"""Keep collision-physics limits separate from geometric measurement coverage."""

import ast
import importlib
import re

import numpy as np
import pytest

import lpl_g1
from lpl_g1 import ROOT
from lpl_g1.collision_audit import census
from lpl_g1.scene import build

SIMULATOR_WALL_REACH = frozenset({"Reach", "RouteReach", "DISTMAX"})


def test_census_covers_every_pinned_model_body_without_changing_physics():
    model = build().model
    before = (
        model.geom_contype.copy(),
        model.geom_conaffinity.copy(),
        model.pair_geom1.copy(),
        model.pair_geom2.copy(),
    )
    report = census(model)
    assert len(report["bodies"]) == model.nbody - 1 == 30
    assert len(report["selection"]["visual_fallback_bodies"]) == 22
    assert report["selection"]["geoms"] == 55
    assert all(body["measurement_geoms"] > 0 for body in report["bodies"])
    assert {body["measurement"] for body in report["bodies"]} == {
        "collision_class",
        "visual_fallback",
    }
    assert "torso_link" in report["selection"]["visual_fallback_bodies"]
    for actual, expected in zip(
        (model.geom_contype, model.geom_conaffinity, model.pair_geom1, model.pair_geom2), before
    ):
        np.testing.assert_array_equal(actual, expected)


def _defined_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def test_package_does_not_expose_simulator_wall_reach_observers():
    """Reach, RouteReach and DISTMAX are simulator wall-reach observations, not G1's."""
    package = ROOT / "src" / "lpl_g1"
    assert package.is_dir()
    offenders = []
    for path in sorted(package.glob("*.py")):
        defined = _defined_names(ast.parse(path.read_text(encoding="utf-8")))
        found = sorted(defined & SIMULATOR_WALL_REACH)
        if found:
            offenders.append(f"{path.name} defines {found}")
        module_name = "lpl_g1" if path.name == "__init__.py" else f"lpl_g1.{path.stem}"
        module = importlib.import_module(module_name)
        exposed = sorted(name for name in SIMULATOR_WALL_REACH if hasattr(module, name))
        if exposed:
            offenders.append(f"{module_name} exposes {exposed}")
    assert offenders == [], offenders
    assert not any(hasattr(lpl_g1, name) for name in SIMULATOR_WALL_REACH)


def test_documented_body_census_matches_the_model():
    model = build().model
    report = {body["body"]: body for body in census(model)["bodies"]}
    manual = (ROOT / "docs/collision-coverage.md").read_text()
    rows = [line.split("|")[1:4] for line in manual.splitlines() if line.startswith("| `")]
    documented = []
    for names, representation, _ in rows:
        mode = "visual_fallback" if "visual" in representation.lower() else "collision_class"
        for name in re.findall(r"`([^`]+)`", names):
            documented.append(name)
            assert report[name]["measurement"] == mode, name
            if "Three" in representation:
                assert report[name]["measurement_geoms"] == 3
            if "Six" in representation:
                assert report[name]["measurement_geoms"] == 6
    assert len(documented) == len(set(documented)) == model.nbody - 1
    assert set(documented) == set(report)


def test_publisher_contact_pairs_are_preserved():
    model = build().model
    expected = {
        frozenset(("floor", "left_foot")),
        frozenset(("floor", "right_foot")),
        frozenset(("left_thigh", "left_hand_collision")),
        frozenset(("left_foot", "right_foot")),
        frozenset(("right_thigh", "right_hand_collision")),
    }
    actual = {
        frozenset((model.geom(int(a)).name, model.geom(int(b)).name))
        for a, b in zip(model.pair_geom1, model.pair_geom2)
    }
    assert model.npair == len(expected)
    assert actual == expected


@pytest.mark.parametrize("pair_name", ["left_foot_floor", "right_foot_floor"])
@pytest.mark.parametrize(
    ("parameter", "expected"),
    [
        ("friction", [0.6, 0.6, 0.005, 0.0001, 0.0001]),
        ("solref", [0.02, 1.0]),
    ],
)
def test_foot_floor_contact_parameters_match_documented_values(pair_name, parameter, expected):
    # docs/collision-coverage.md records the complete compiled publisher values,
    # including defaults omitted from the pinned XML.
    pair = build().model.pair(pair_name)
    np.testing.assert_array_equal(getattr(pair, parameter), expected)


def test_robot_collision_masks_and_pair_thresholds_are_zero():
    model = build().model
    robot = model.geom_bodyid != 0
    assert robot.sum() == 71
    for values in (model.geom_contype, model.geom_conaffinity, model.geom_margin, model.geom_gap):
        np.testing.assert_array_equal(values[robot], 0)
    np.testing.assert_array_equal(model.pair_margin, 0)
    np.testing.assert_array_equal(model.pair_gap, 0)
