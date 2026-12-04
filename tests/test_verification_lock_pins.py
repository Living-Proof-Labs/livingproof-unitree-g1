# SPDX-License-Identifier: Apache-2.0
"""Every verification lock names the verifier and reporter the pinned Reports Action pins.

The Action's plan job refuses a lock whose verifier tag does not peel to the commit the
Action release pins ("capability-verifier: workflow pin mismatch", #142). Renovate bumps
only the Action's `uses:` lines, so a bump left alone fails in the plan job, after the test
matrix has already passed. These tests catch the mismatch in the test job instead:

- each lock's `releases.verifier` and `releases.reporter` equal the ones in the Action's own
  `tests/smoke/g1` lock at the pinned commit, and the verifier tag is the Action's
  `VERIFIER_WORKFLOW_TAG` there.

The remote half reads raw files at the pinned commit, so what it reads cannot change. It
needs the network, so it runs only with LIVINGPROOF_NETWORK=1, like the pin comment check
in test_verification_workflow.py. CI runs this whole file with the network on, so every
network test here runs (#144), and fails the step if any is skipped.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import tomllib
import urllib.request
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
VERIFICATIONS = ROOT / "verifications"
ACTION = "Living-Proof-Labs/verification-reports-action"
ACTION_LOCK = "tests/smoke/g1/unitree-g1-stock-mujoco-hallway.lock.json"
ACTION_FILES = (
    ".github/workflows/test.yml",
    ".github/workflows/manual.yml",
    ".github/workflows/reports.yml",
)
PIN = re.compile(rf"{re.escape(ACTION)}/\S+@([0-9a-f]{{40}}) # (v\d+\.\d+\.\d+)")
VERIFIER_TAG = re.compile(r"^export const VERIFIER_WORKFLOW_TAG = '([^']+)';$", re.M)


def the_action_pin(root: Path = ROOT) -> tuple[str, str]:
    """The one (sha, tag) every Reports Action reference names."""
    found = set()
    for name in ACTION_FILES:
        found |= set(PIN.findall((root / name).read_text(encoding="utf-8")))
    assert len(found) == 1, f"Reports Action pins disagree: {sorted(found)}"
    return found.pop()


def locks() -> dict[str, dict]:
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(VERIFICATIONS.glob("*.lock.json"))
    }


def mismatches(ours: dict[str, dict], action_lock: dict, verifier_tag: str) -> list[str]:
    """One line per lock field that is not the pinned Action's."""
    theirs = action_lock["releases"]
    found = []
    for name, lock in ours.items():
        releases = lock["releases"]
        for field in ("verifier", "reporter"):
            if releases[field] != theirs[field]:
                found.append(
                    f"{name}: {field} {releases[field]} is not the Action's {theirs[field]}"
                )
        if releases["verifier"].get("tag") != verifier_tag:
            found.append(
                f"{name}: verifier tag {releases['verifier'].get('tag')} is not the Action's "
                f"VERIFIER_WORKFLOW_TAG {verifier_tag}"
            )
    return found


def _raw(sha: str, path: str) -> bytes:
    url = f"https://raw.githubusercontent.com/{ACTION}/{sha}/{path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_every_lock_names_the_pinned_actions_verifier_and_reporter():
    sha, _tag = the_action_pin()
    action_lock = json.loads(_raw(sha, ACTION_LOCK))
    tags = VERIFIER_TAG.findall(_raw(sha, "src/definitions.mjs").decode("utf-8"))
    assert len(tags) == 1, tags
    assert len(locks()) == 4
    assert mismatches(locks(), action_lock, tags[0]) == []


def test_ci_runs_the_lock_check_with_the_network_and_a_skip_fails_it():
    doc = yaml.load((ROOT / ".github/workflows/test.yml").read_text(), Loader=yaml.BaseLoader)
    steps = doc["jobs"]["test"]["steps"]
    step = next(s for s in steps if s.get("name") == "Locks name the pinned Action's releases")
    assert step["env"] == {"LIVINGPROOF_NETWORK": "1"}
    assert "continue-on-error" not in step
    run = step["run"]
    assert "set -euo pipefail" in run
    assert "! grep -qi skipped" in run
    assert "test" in doc["jobs"]["verification-gate"]["needs"]


def _lock_pins_pytest_args() -> list[str]:
    doc = yaml.load((ROOT / ".github/workflows/test.yml").read_text(), Loader=yaml.BaseLoader)
    steps = doc["jobs"]["test"]["steps"]
    step = next(s for s in steps if s.get("name") == "Locks name the pinned Action's releases")
    (line,) = [line for line in step["run"].splitlines() if "uv run pytest" in line]
    return shlex.split(line.split("|", 1)[0])[3:]


def test_ci_runs_every_network_test_in_this_file_not_one_named_test():
    """#144: the step ran one named test, so the corner-lock network test always skipped."""
    args = _lock_pins_pytest_args()
    targets = [arg for arg in args if not arg.startswith("-")]
    assert targets == ["tests/test_verification_lock_pins.py"], args
    assert not any(arg.startswith(("-k", "-m", "--deselect")) for arg in args), args
    network = [
        name
        for name, value in globals().items()
        if name.startswith("test_")
        and any(
            mark.name == "skipif" and "LIVINGPROOF_NETWORK" in str(mark.kwargs.get("reason"))
            for mark in getattr(value, "pytestmark", [])
        )
    ]
    assert set(network) >= {
        "test_every_lock_names_the_pinned_actions_verifier_and_reporter",
        "test_world_graded_locks_pin_the_scenario_evaluator_the_pinned_verifier_requests",
    }


# The comparison itself, offline: the #142 case (Action v4.1.1, locks still on v3.1.5) and
# its neighbours.
RELEASES = {
    "verifier": {"repository": "Living-Proof-Labs/capability-verifier", "tag": "v4.2.1"},
    "reporter": {
        "repository": "Living-Proof-Labs/livingproof-capability-report",
        "tag": "v3.27.0",
        "commit": "76b1a3ebe1aef3dff468ed620fb5032a9c25236e",
    },
}


def _lock(**releases) -> dict:
    return {"releases": {**json.loads(json.dumps(RELEASES)), **releases}}


def test_locks_that_match_the_action_pass():
    assert mismatches({"a.lock.json": _lock(), "b.lock.json": _lock()}, _lock(), "v4.2.1") == []


@pytest.mark.parametrize(
    ("releases", "verifier_tag"),
    [
        ({"verifier": {**RELEASES["verifier"], "tag": "v3.1.5"}}, "v4.2.1"),
        ({}, "v4.2.2"),
        ({"reporter": {**RELEASES["reporter"], "tag": "v3.17.0"}}, "v4.2.1"),
        ({"reporter": {**RELEASES["reporter"], "commit": "5" * 40}}, "v4.2.1"),
        ({"verifier": {**RELEASES["verifier"], "repository": "x/capability-verifier"}}, "v4.2.1"),
    ],
)
def test_one_lock_that_disagrees_with_the_action_fails(releases, verifier_tag):
    ours = {"a.lock.json": _lock(), "b.lock.json": _lock(**releases)}
    found = mismatches(ours, _lock(), verifier_tag)
    assert found and all(line.startswith(("a.lock.json", "b.lock.json")) for line in found)
    if verifier_tag == "v4.2.1":
        assert all(line.startswith("b.lock.json") for line in found)


def test_reports_action_pins_that_disagree_fail(tmp_path):
    for name in ACTION_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(f"uses: {ACTION}/site@{'a' * 40} # v4.1.1\n")
    (tmp_path / ACTION_FILES[0]).write_text(f"uses: {ACTION}/site@{'a' * 40} # v4.1.1\n")
    (tmp_path / ACTION_FILES[1]).write_text(f"uses: {ACTION}/site@{'b' * 40} # v4.1.1\n")
    with pytest.raises(AssertionError, match="disagree"):
        the_action_pin(tmp_path)
    (tmp_path / ACTION_FILES[1]).write_text(f"uses: {ACTION}/site@{'a' * 40} # v4.1.1\n")
    assert the_action_pin(tmp_path) == ("a" * 40, "v4.1.1")


# A world-graded lock also pins the Scenario evaluator the verifier requests itself, or
# scenario-media stops with "the verifier requests ...@vX, not the locked ...@vY" (see
# test_verification_definitions.py). That pin is copied by hand from the verifier's uv.lock,
# so read the verifier's uv.lock at the commit the pinned Action runs (VERIFIER_WORKFLOW_SHA)
# and compare. Added in the #142 review.
VERIFIER_REPO = "Living-Proof-Labs/capability-verifier"
SCENARIO_EVALUATOR = "livingproof-evaluator-scenario"
VERIFIER_SHA = re.compile(r"^export const VERIFIER_WORKFLOW_SHA = '([0-9a-f]{40})';$", re.M)
LOCKED_GIT = re.compile(
    r"^git\+https://github\.com/(?P<repo>[^/]+/[^/?#]+?)(?:\.git)?\?rev=(?P<tag>[^#]+)#(?P<commit>[0-9a-f]{40})$"
)


def requested_scenario_evaluator(uv_lock: str) -> dict:
    """The Scenario evaluator release a verifier's uv.lock resolves, as a lock pin."""
    packages = [p for p in tomllib.loads(uv_lock)["package"] if p["name"] == SCENARIO_EVALUATOR]
    assert len(packages) == 1, packages
    match = LOCKED_GIT.match("git+" + packages[0]["source"]["git"])
    assert match, packages[0]["source"]
    return {"repository": match["repo"], "tag": match["tag"], "commit": match["commit"]}


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_world_graded_locks_pin_the_scenario_evaluator_the_pinned_verifier_requests():
    sha, _tag = the_action_pin()
    shas = VERIFIER_SHA.findall(_raw(sha, "src/definitions.mjs").decode("utf-8"))
    assert len(shas) == 1, shas
    url = f"https://raw.githubusercontent.com/{VERIFIER_REPO}/{shas[0]}/uv.lock"
    with urllib.request.urlopen(url, timeout=60) as response:
        requested = requested_scenario_evaluator(response.read().decode("utf-8"))
    graded = {n: lock for n, lock in locks().items() if lock["procedure"] == "scenario"}
    assert graded
    for name, lock in graded.items():
        assert lock["evaluators"] == {SCENARIO_EVALUATOR: requested}, name


UV_LOCK = """
[[package]]
name = "livingproof-evaluator-scenario"
version = "1.5.3"
source = { git = "https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario.git?rev=v1.5.3#ca9d337a771269d07feec94c99f199bef7fca808" }
"""


def test_the_requested_scenario_evaluator_is_read_from_the_verifiers_uv_lock():
    assert requested_scenario_evaluator(UV_LOCK) == {
        "repository": "Living-Proof-Labs/livingproof-evaluator-scenario",
        "tag": "v1.5.3",
        "commit": "ca9d337a771269d07feec94c99f199bef7fca808",
    }
    with pytest.raises(AssertionError):
        requested_scenario_evaluator(UV_LOCK.replace('livingproof-evaluator-scenario"', 'x"', 1))
