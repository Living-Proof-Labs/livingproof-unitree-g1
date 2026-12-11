# SPDX-License-Identifier: Apache-2.0
"""The robot package registers ``g1`` and configurations.

It does not grade, and it does not select a world or a scenario. The legacy
MuJoCo adapter is not the entry point, and this package does not depend on
the simulator.
"""

import importlib.util
from importlib.metadata import version
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

import lpl_g1
from lpl_g1 import ROOT


def test_declared_provider_is_the_g1_entry_point():
    """The robot loads by name. There is no legacy adapter table."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["entry-points"]["livingproof.robots"] == {
        "g1": "lpl_g1.robot:make_robot"
    }
    assert "livingproof" not in pyproject.get("tool", {})
    assert importlib.util.find_spec("lpl_g1.adapter") is None


def test_robot_repository_does_no_grading():
    package = Path(lpl_g1.__file__).parent
    for name in (
        "clearance.py",
        "stats.py",
        "adapter.py",
        "scene.py",
        "scenario.py",
        "evidence.py",
    ):
        assert not (package / name).exists(), name
    for path in package.glob("*.py"):
        text = path.read_text()
        assert "def evaluate" not in text and "def grade" not in text, path.name


def _release(text: str) -> tuple[int, int, int]:
    return tuple(int(part) for part in re.match(r"v?(\d+)\.(\d+)\.(\d+)", text).groups())


def test_package_version_follows_the_release_tag():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert "version" not in project["project"], "version must come from the release tag"
    assert "version" in project["project"].get("dynamic", [])
    assert project["tool"]["hatch"]["version"]["source"] == "vcs"
    installed = version("livingproof-unitree-g1")
    assert installed != "0.1.0"
    tag = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if tag.returncode != 0:
        pytest.skip("no release tag in this checkout")
    assert _release(installed) >= _release(tag.stdout.strip()), (installed, tag.stdout)


def test_ci_runs_the_suite_on_pull_request():
    """The suite runs in CI. Deleting the workflow or its pull_request trigger fails here."""
    path = ROOT / ".github/workflows/test.yml"
    text = path.read_text()
    manual = (ROOT / ".github/workflows/manual.yml").read_text()
    assert "\n  pull_request:\n" in text
    assert "\n  push:\n    branches: [main]\n" in text
    assert "permissions:\n  contents: read\n" in text
    assert text.count("permissions:") == 1
    assert "ubuntu-24.04" in text and "ubuntu-24.04-arm" in text
    assert "MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa uv run --no-sync pytest tests" in text
    assert "uv run ruff check ." in text
    assert "uv run ruff format --check ." in text
    uses = re.findall(r"uses:\s*(\S+)", text)
    manual_uses = set(re.findall(r"uses:\s*(\S+)", manual))
    assert uses
    # Every action also used by the manual workflow is pinned to the same commit there.
    calls = [u for u in uses if "/.github/workflows/" in u]
    assert calls == []
    # The verify job (#202) adds two actions the manual workflow does not use: verify-action and
    # the livingproof image shim, each pinned by a full commit (tests/test_verify_job.py).
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in uses if u not in calls)
    assert set(uses) - set(calls) - manual_uses == {
        "Living-Proof-Labs/livingproof/.github/actions/system-test@f5ddac0d002bef86f94f83893fa8473b0c2eb775",
        "Living-Proof-Labs/verify-action@1de127650a7ee23862e70c6fd5cdda26628f0601",
    }
    assert "actions/checkout@11d5960a326750d5838078e36cf38b85af677262" in uses
    assert "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065" in uses
    assert "deploy-pages" not in text
    assert text.count("upload-artifact") == 1  # the verify job's results folder only
    assert "secrets." not in text


def test_workflows_and_tasks_do_not_run_verification():
    assert sorted(p.name for p in (ROOT / ".github/workflows").iterdir()) == [
        "dispatch-pypi.yml",
        "manual.yml",
        "publish-manual.yml",
        "publish-pypi.yml",
        "release.yml",
        "test.yml",
    ]
    assert not (ROOT / "tools/repin.py").exists() and not (ROOT / "tools/pr_comment.py").exists()
    assert not (ROOT / "src/lpl_g1/fetch.py").exists()
    taskfile = (ROOT / "Taskfile.yml").read_text()
    for generic in (
        "setup",
        "fetch",
        "check",
        "test",
        "evidence",
        "repin",
        "stand",
        "reference",
        "profile:measure",
    ):
        assert f"\n  {generic}:\n" not in taskfile, generic
