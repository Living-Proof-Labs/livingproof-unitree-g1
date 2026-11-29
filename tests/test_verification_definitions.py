# SPDX-License-Identifier: Apache-2.0
"""The G1 verification definitions and their locks, checked without the network.

The definitions were ported from livingproof-verification (archived 24 Nov 2026) and must
keep the scenario, world, plan and specs release that repository ran. Each lock is also
checked against the files it records: a profile or simulator change that leaves a lock
behind would stop the Verification Reports Action from writing a report, so it fails here
first.
"""

import hashlib
import importlib.util
import json
import re
import shutil
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERIFICATIONS = ROOT / "verifications"
REPOSITORY = "Living-Proof-Labs/livingproof-unitree-g1"

# What livingproof-verification ran for G1 (its main at dcf8596, 24 Nov 2026).
ARCHIVED = {
    "unitree-g1-stock-mujoco-hallway": {
        "procedure": "walk-hallway",
        "scenario": "walk-hallway@0.1.0",
        "configurations": ["stock"],
        "world": {"id": "hallway-open", "version": "0.1.0", "tag": "v1.1.0"},
        "plan": {
            "trials": {"count": 3},
            "command_speed": 0.5,
            "recording": {"max_gap_seconds": 0.05},
        },
        "specs": "v2.3.0",
    },
    "unitree-g1-playground-mujoco-hallway": {
        "procedure": "walk-hallway",
        "scenario": "walk-hallway@0.1.0",
        "configurations": ["playground"],
        "world": {"id": "hallway-open", "version": "0.1.0", "tag": "v1.1.0"},
        "plan": {
            "trials": {"count": 3},
            "command_speed": 0.5,
            "recording": {"max_gap_seconds": 0.05},
        },
        "specs": "v2.3.0",
    },
    "unitree-g1-stock-mujoco-corner-left": {
        "procedure": "scenario",
        "scenario": "walk-corner-left@0.2.0",
        "configurations": ["stock"],
        "world": {"id": "hallway-corner", "version": "0.2.0", "tag": "v1.4.0"},
        "plan": {"trials": {"count": 1}, "recording": {"max_gap_seconds": 0.05}},
        "specs": "v3.1.0",
    },
    "unitree-g1-stock-mujoco-corner-right": {
        "procedure": "scenario",
        "scenario": "walk-corner-right@0.1.0",
        "configurations": ["stock"],
        "world": {"id": "hallway-corner", "version": "0.2.0", "tag": "v1.4.0"},
        "plan": {"trials": {"count": 1}, "recording": {"max_gap_seconds": 0.05}},
        "specs": "v3.1.0",
    },
}


def _load_lock_tool():
    spec = importlib.util.spec_from_file_location(
        "verification_lock", ROOT / "tools/verification/lock.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _definition(id_):
    return tomllib.loads((VERIFICATIONS / f"{id_}.toml").read_text(encoding="utf-8"))


def _lock(id_):
    return json.loads((VERIFICATIONS / f"{id_}.lock.json").read_text(encoding="utf-8"))


@pytest.fixture(params=sorted(ARCHIVED))
def id_(request):
    return request.param


def test_exactly_the_four_archived_definitions_are_ported():
    found = sorted(p.stem for p in VERIFICATIONS.glob("*.toml"))
    assert found == sorted(ARCHIVED)
    assert sorted(p.name for p in VERIFICATIONS.glob("*.lock.json")) == sorted(
        f"{name}.lock.json" for name in ARCHIVED
    )


def test_definition_keeps_the_archived_scenario_world_plan_and_specs(id_):
    want = ARCHIVED[id_]
    toml = _definition(id_)
    assert toml["format"] == "livingproof-verification-definition/0.1.0"
    assert toml["id"] == id_
    assert toml["procedure"] == want["procedure"]
    assert toml["scenario"] == want["scenario"]
    assert toml["robot"]["configurations"] == want["configurations"]
    assert toml["world"] == {
        **want["world"],
        "repository": "Living-Proof-Labs/livingproof-worlds",
    }
    assert toml["plan"] == want["plan"]
    assert toml["releases"]["specs"] == {
        "repository": "Living-Proof-Labs/robot-capability-specs",
        "tag": want["specs"],
    }


def test_robot_is_this_repository_declared_at_a_release_tag(id_):
    robot = _definition(id_)["robot"]
    assert robot["repository"] == REPOSITORY
    assert re.fullmatch(r"v\d+\.\d+\.\d+", robot["ref"])
    assert _lock(id_)["robot"]["repository"] == REPOSITORY


def test_lock_records_the_definition_bytes(id_):
    lock = _lock(id_)
    path = VERIFICATIONS / f"{id_}.toml"
    assert lock["format"] == "livingproof-verification-lock/0.2.0"
    assert lock["definition"] == {
        "path": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    assert lock["procedure"] == _definition(id_)["procedure"]
    assert lock["scenario"] == _definition(id_)["scenario"]


def test_lock_records_every_configuration_profile_by_digest(id_):
    profile = json.loads((ROOT / "robot.json").read_text())
    want = []
    for entry in profile["configurations"]:
        path = ROOT / entry["path"]
        want.append(
            {
                "name": entry["name"],
                "version": json.loads(path.read_text())["version"],
                "path": entry["path"],
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    assert [c["name"] for c in want] == ["stock", "playground"]
    assert _lock(id_)["configurations"] == want


def test_lock_names_the_adapter_and_configurations_the_definition_selects(id_):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    robot = _lock(id_)["robot"]
    assert robot["adapter"] == project["tool"]["livingproof"]["adapter"]
    assert robot["configurations"] == _definition(id_)["robot"]["configurations"]
    assert re.fullmatch(r"[0-9a-f]{40}", robot["commit"])


def test_lock_runner_is_the_simulator_pyproject_and_uv_lock_install(id_):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    tag = project["tool"]["uv"]["sources"]["livingproof-sim-mujoco"]["tag"]
    uv_lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package = next(p for p in uv_lock["package"] if p["name"] == "livingproof-sim-mujoco")
    commit = package["source"]["git"].rsplit("#", 1)[1]
    assert _lock(id_)["releases"]["runner"] == {
        "repository": "Living-Proof-Labs/livingproof-sim-mujoco",
        "tag": tag,
        "commit": commit,
    }


def test_lock_holds_none_of_the_fields_the_action_refuses(id_):
    releases = _lock(id_)["releases"]
    # The Action resolves these from the release tag and passes them to the verifier.
    assert set(releases["verifier"]) == {"repository", "tag"}
    assert set(releases["reporter"]) == {"repository", "tag", "commit"}


def test_every_pinned_release_is_a_tag_with_a_full_commit(id_):
    releases = _lock(id_)["releases"]
    for name in ("specs", "runner", "reporter"):
        assert re.fullmatch(r"v\d+\.\d+\.\d+", releases[name]["tag"]), name
        assert re.fullmatch(r"[0-9a-f]{40}", releases[name]["commit"]), name
    assert re.fullmatch(r"v\d+\.\d+\.\d+", releases["verifier"]["tag"])
    world = _lock(id_)["world"]
    assert world["tag"] == _definition(id_)["world"]["tag"]
    assert re.fullmatch(r"[0-9a-f]{40}", world["commit"])
    assert releases["specs"]["tag"] == _definition(id_)["releases"]["specs"]["tag"]


def test_locks_agree_on_one_verifier_and_one_reporter():
    verifiers = {json.dumps(_lock(i)["releases"]["verifier"]) for i in ARCHIVED}
    reporters = {json.dumps(_lock(i)["releases"]["reporter"]) for i in ARCHIVED}
    assert len(verifiers) == 1 and len(reporters) == 1


def test_evaluators_are_three_pinned_lines():
    lines = [
        line
        for line in (ROOT / "evaluators.yml").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert len(lines) == 3
    names = []
    for line in lines:
        found = re.fullmatch(
            r"- (Living-Proof-Labs/livingproof-evaluator-(scenario|run|health))"
            r"@(v\d+\.\d+\.\d+)/livingproof-evaluator\.json",
            line,
        )
        assert found, line
        names.append(found[2])
    assert sorted(names) == ["health", "run", "scenario"]


# Run Integrity shows its checks as facts rows from evaluator-run v1.12.0 on (#145,
# livingproof-evaluator-run#95). The rows reach the report only through a verifier that passes
# descriptor.facts through and a reporter that draws them: capability-verifier v4.2.1 and
# capability-report v3.27.0, the pair Reports Action v4.1.1 pins.
FACTS_ROWS = {"run": (1, 12, 0)}
FACTS_VERIFIER = (4, 2, 1)
FACTS_REPORTER = (3, 27, 0)


def _version(tag):
    return tuple(int(part) for part in tag.removeprefix("v").split("."))


def _evaluator_versions():
    found = re.findall(
        r"^- Living-Proof-Labs/livingproof-evaluator-(\w+)@(v\d+\.\d+\.\d+)/",
        (ROOT / "evaluators.yml").read_text(),
        re.M,
    )
    return {name: _version(tag) for name, tag in found}


def test_run_integrity_is_pinned_at_a_release_that_writes_facts_rows():
    versions = _evaluator_versions()
    for name, first in FACTS_ROWS.items():
        assert versions[name] >= first, f"evaluator-{name} {versions[name]} < {first}"


def test_locks_name_a_verifier_and_reporter_that_carry_facts_rows(id_):
    releases = _lock(id_)["releases"]
    assert _version(releases["verifier"]["tag"]) >= FACTS_VERIFIER
    assert _version(releases["reporter"]["tag"]) >= FACTS_REPORTER


# The lock tool: every field it owns is checked, and a relock repairs it.


def _tree(tmp_path):
    for name in ("verifications", "configurations"):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ("pyproject.toml", "uv.lock", "robot.json"):
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def test_committed_locks_are_current():
    tool = _load_lock_tool()
    assert tool.drift(ROOT) == []


def test_lock_tool_notices_an_edited_definition(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    path = root / "verifications/unitree-g1-stock-mujoco-hallway.toml"
    path.write_text(path.read_text().replace("count = 3", "count = 5"))
    assert tool.drift(root) == [
        "unitree-g1-stock-mujoco-hallway.lock.json: definition is stale; "
        "run tools/verification/lock.py"
    ]


def test_lock_tool_notices_an_edited_configuration_profile(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    path = root / "configurations/stock.json"
    path.write_text(path.read_text() + "\n")
    problems = tool.drift(root)
    assert len(problems) == 4
    assert all("configurations is stale" in p for p in problems)


def test_lock_tool_notices_a_simulator_pin_it_did_not_relock(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    path = root / "verifications/unitree-g1-stock-mujoco-hallway.lock.json"
    lock = json.loads(path.read_text())
    lock["releases"]["runner"]["tag"] = "v3.0.0"
    path.write_text(json.dumps(lock, indent=2) + "\n")
    assert tool.drift(root) == [
        "unitree-g1-stock-mujoco-hallway.lock.json: releases is stale; "
        "run tools/verification/lock.py"
    ]


def test_lock_tool_notices_a_missing_lock(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    (root / "verifications/unitree-g1-playground-mujoco-hallway.lock.json").unlink()
    assert tool.drift(root) == ["unitree-g1-playground-mujoco-hallway.lock.json is missing"]


def test_lock_tool_relocks_what_it_owns_and_keeps_the_reviewed_pins(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    (root / "configurations/playground.json").write_text(
        (root / "configurations/playground.json").read_text() + "\n"
    )
    before = {p.name: json.loads(p.read_text()) for p in root.glob("verifications/*.lock.json")}
    changed = tool.write(root)
    assert len(changed) == 4
    assert tool.drift(root) == []
    for path in root.glob("verifications/*.lock.json"):
        after = json.loads(path.read_text())
        old = before[path.name]
        assert after["configurations"] != old["configurations"]
        for kept in ("world", "plan", "sources"):
            assert after[kept] == old[kept]
        for kept in ("specs", "verifier", "reporter"):
            assert after["releases"][kept] == old["releases"][kept]
    assert tool.write(root) == []


def test_lock_tool_refuses_a_ref_that_is_not_a_tag_here(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    path = root / "verifications/unitree-g1-stock-mujoco-hallway.toml"
    path.write_text(path.read_text().replace("v2.3.41", "v9.9.9"))
    with pytest.raises(SystemExit, match="not a tag in this checkout"):
        tool.drift(root)


# First real run (Test run 46183469140, 28 Nov 2026): scenario-media failed on both corner
# definitions with "wrapper scenario-media needs evaluator-commit; a world-graded scenario
# cannot run without the lock pin". A world-graded scenario (procedure `scenario`) keeps the
# verifier's own tools, which read the Scenario evaluator pin from the lock. The Action does
# not read that pin. The verifier then refuses any pin that is not the release it requests
# itself (second run: "the verifier requests ...@v1.5.3, not the locked ...@v1.6.0"). So the
# pin is the verifier's own Scenario evaluator, not the evaluators.yml line. A walk-hallway
# definition runs the evaluator from the evaluators.yml line and needs no lock entry.
# Verifier v4.2.1 (the one Reports Action v4.1.1 pins, #142) still requests v1.5.3 at
# ca9d337 in its pyproject.toml and uv.lock; a verifier bump must change both together.
VERIFIER = "v4.2.1"
VERIFIER_SCENARIO_EVALUATOR = {
    "repository": "Living-Proof-Labs/livingproof-evaluator-scenario",
    "tag": "v1.5.3",
    "commit": "ca9d337a771269d07feec94c99f199bef7fca808",
}


def test_world_graded_locks_carry_the_scenario_evaluator_the_verifier_requests():
    for id_ in ARCHIVED:
        lock = _lock(id_)
        if lock["procedure"] != "scenario":
            continue
        assert lock["releases"]["verifier"]["tag"] == VERIFIER, id_
        assert lock["evaluators"] == {
            "livingproof-evaluator-scenario": VERIFIER_SCENARIO_EVALUATOR
        }, id_


def test_walk_hallway_locks_leave_the_evaluators_to_evaluators_yml():
    for id_ in ARCHIVED:
        if _lock(id_)["procedure"] == "walk-hallway":
            assert "evaluators" not in _lock(id_), id_


def test_lock_tool_keeps_the_scenario_evaluator_pin(tmp_path):
    tool = _load_lock_tool()
    root = _tree(tmp_path)
    path = root / "verifications/unitree-g1-stock-mujoco-corner-left.lock.json"
    before = json.loads(path.read_text())["evaluators"]
    (root / "configurations/stock.json").write_text(
        (root / "configurations/stock.json").read_text() + "\n"
    )
    tool.write(root)
    assert json.loads(path.read_text())["evaluators"] == before
