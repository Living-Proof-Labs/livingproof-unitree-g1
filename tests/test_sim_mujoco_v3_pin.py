# SPDX-License-Identifier: Apache-2.0
"""The sim-mujoco 5.x pin, checked against the installed release.

pyproject, uv.lock and the installed package name the same released 5.x tag.
The dependency is a floor and a ceiling, never an exact pin. The installed
release is the decoupling release: the caller passes the world spec, places
use realization.PLACE, and the old vendored worlds and evidence runner are gone.
"""

import importlib.metadata
import re
import tomllib

from lpl_g1 import ROOT

URL = "https://github.com/Living-Proof-Labs/livingproof-sim-mujoco.git"


def _source_tag():
    sources = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["uv"]["sources"]
    entry = sources["livingproof-sim-mujoco"]
    assert entry["git"] == URL
    return entry["tag"]


def test_pyproject_lock_and_installed_release_agree_on_a_v5_tag():
    tag = _source_tag()
    assert re.fullmatch(r"v5\.\d+\.\d+", tag), tag
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    (package,) = [p for p in lock["package"] if p["name"] == "livingproof-sim-mujoco"]
    assert package["version"] == tag[1:]
    assert package["source"]["git"].startswith(f"{URL}?tag={tag}#")
    assert importlib.metadata.version("livingproof-sim-mujoco") == tag[1:]


def test_published_requirement_is_a_5x_range_not_an_exact_pin():
    """The wheel names a 5.x floor and ceiling. The git tag the tests use satisfies it."""
    from packaging.requirements import Requirement
    from packaging.version import Version

    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    (req,) = [r for d in dependencies if (r := Requirement(d)).name == "livingproof-sim-mujoco"]
    assert "==" not in str(req.specifier)
    specs = {spec.operator: spec.version for spec in req.specifier}
    assert set(specs) == {">=", "<"}, req
    floor, ceiling = Version(specs[">="]), Version(specs["<"])
    assert Version("5") <= floor < Version("6")
    assert ceiling == Version("6")
    assert floor <= Version(_source_tag()[1:]) < ceiling
    assert not req.extras


def test_requires_python_fits_the_installed_simulator():
    """Every interpreter this package allows must be one sim-mujoco 5.x allows."""
    from packaging.specifiers import SpecifierSet

    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    ours = SpecifierSet(project["requires-python"])
    theirs = SpecifierSet(importlib.metadata.metadata("livingproof-sim-mujoco")["Requires-Python"])
    for version in ("3.11.0", "3.11.9", "3.12.0", "3.13.1"):
        if ours.contains(version):
            assert theirs.contains(version), version
    assert not ours.contains("3.11.9")
    assert ours.contains("3.12.0")


def test_installed_release_has_no_vendored_worlds_or_evidence_runner():
    """#381 removed vendored worlds. The caller passes the spec. evidence and walk are gone."""
    import importlib.util
    from importlib.resources import files

    from livingproof_sim_mujoco.realization import PLACE

    assert PLACE == "place:"
    root = files("livingproof_sim_mujoco")
    assert not (root / "worlds").exists()
    for name in ("evidence", "walk", "scene", "policy"):
        assert importlib.util.find_spec(f"livingproof_sim_mujoco.{name}") is None, name


def test_runner_settings_come_from_this_package():
    from lpl_g1.adapter import ROBOT

    settings = ROBOT.runner_settings()
    assert settings["sample_hz"] == 50
    assert settings["stand_seconds"] == 10.0
