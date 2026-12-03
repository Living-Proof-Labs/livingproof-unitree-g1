# SPDX-License-Identifier: Apache-2.0
"""The sim-mujoco v3 pin and its --lock contract, checked against the installed release.

Vera's review checks, automated: pyproject, uv.lock and the installed package name the
same released v3 package, and the installed release's evidence and ``walk stand`` commands
refuse to run without ``--lock``.
"""

import importlib.metadata
import re
import subprocess
import sys
import tomllib

from lpl_g1 import ROOT

ADAPTER = "lpl_g1.adapter:ROBOT"
NAME = "livingproof-sim-mujoco"
REGISTRY = "https://pypi.org/simple"


def test_pyproject_lock_and_installed_release_agree_on_a_v3_registry_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    (required,) = [
        dependency
        for dependency in project["project"]["dependencies"]
        if dependency.startswith(NAME)
    ]
    floor = required.split(">=", 1)[1]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    (package,) = [p for p in lock["package"] if p["name"] == NAME]
    version = package["version"]
    assert re.fullmatch(r"3\.\d+\.\d+", version), version
    assert tuple(map(int, version.split("."))) >= tuple(map(int, floor.split(".")))
    assert package["source"] == {"registry": REGISTRY}
    assert package["sdist"]["url"].startswith("https://files.pythonhosted.org/")
    assert all(
        wheel["url"].startswith("https://files.pythonhosted.org/") for wheel in package["wheels"]
    )
    assert all(
        re.fullmatch(r"sha256:[0-9a-f]{64}", asset["hash"])
        for asset in [package["sdist"], *package["wheels"]]
    )
    dist = importlib.metadata.distribution(NAME)
    assert dist.version == version
    assert dist.read_text("direct_url.json") is None


def test_transitive_torch_keeps_the_cpu_registry():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    torch = [p for p in lock["package"] if p["name"] == "torch"]
    assert torch and all(
        p["source"] == {"registry": "https://download.pytorch.org/whl/cpu"} for p in torch
    )
    if sys.platform == "linux":
        assert importlib.metadata.version("torch").endswith("+cpu")


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", *args], capture_output=True, text=True, timeout=120, cwd=ROOT
    )


def test_installed_stand_command_requires_lock():
    result = _run("livingproof_sim_mujoco.walk", "stand", ADAPTER, "--configuration", "playground")
    assert result.returncode == 2, result.stderr
    assert "required" in result.stderr and "--lock" in result.stderr


def test_installed_evidence_command_requires_lock():
    result = _run("livingproof_sim_mujoco.evidence", ADAPTER, "playground", "out")
    assert result.returncode == 2, result.stderr
    assert "required" in result.stderr and "--lock" in result.stderr
