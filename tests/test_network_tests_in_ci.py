# SPDX-License-Identifier: Apache-2.0
"""Every network-gated test is selected by a CI step that turns the network on (#149).

A test marked skipif(not LIVINGPROOF_NETWORK) is skipped by the plain Test step, so it only
guards anything if a later step in the test job (amd64 and arm64) sets LIVINGPROOF_NETWORK=1,
selects it by file or node id and fails when anything is skipped. #144 and #149 were tests no
step selected, so CI skipped them every run. This reads the tests' source, not pytest's
collection, so a network test cannot drop out of the list by failing to import.
"""

from __future__ import annotations

import ast
import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
SELECTORS = ("-k", "-m", "--deselect", "--ignore", "--lf", "--last-failed")


def _is_network_skipif(decorator: ast.expr) -> bool:
    if not isinstance(decorator, ast.Call):
        return False
    return ast.unparse(decorator.func) == "pytest.mark.skipif" and "LIVINGPROOF_NETWORK" in (
        ast.unparse(decorator)
    )


def network_tests() -> set[str]:
    """Node ids of every module-level test gated on LIVINGPROOF_NETWORK."""
    found = set()
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
                and any(_is_network_skipif(d) for d in node.decorator_list)
            ):
                found.add(f"{path.relative_to(ROOT).as_posix()}::{node.name}")
    return found


def network_steps() -> list[dict]:
    doc = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    steps = doc["jobs"]["test"]["steps"]
    return [s for s in steps if s.get("env", {}).get("LIVINGPROOF_NETWORK") == "1"]


def _targets(step: dict) -> list[str]:
    run = step["run"]
    assert "set -euo pipefail" in run, step["name"]
    assert "! grep -qi skipped" in run, step["name"]
    assert "continue-on-error" not in step, step["name"]
    (line,) = [line for line in run.splitlines() if "uv run pytest" in line]
    command, tee = line.split("|", 1)
    report = shlex.split(tee)[-1]
    assert f'! grep -qi skipped "{report}"' in run, step["name"]
    args = shlex.split(command)[3:]
    assert not any(arg.startswith(SELECTORS) for arg in args), (step["name"], args)
    return [arg for arg in args if not arg.startswith("-")]


def selected_network_tests() -> set[str]:
    selected = set()
    wanted = network_tests()
    for step in network_steps():
        for target in _targets(step):
            if "::" in target:
                selected.add(target)
            else:
                selected |= {node for node in wanted if node.split("::")[0] == target}
    return selected


def test_the_network_tests_are_found():
    found = network_tests()
    assert {
        "tests/test_verification_workflow.py::test_each_action_comment_tag_resolves_to_the_pinned_commit",
        "tests/test_verification_lock_pins.py::test_world_graded_locks_pin_the_scenario_evaluator_the_pinned_verifier_requests",
        "tests/test_docs_brand_lock.py::test_committed_lock_matches_the_real_release",
        "tests/test_guidelines_pins.py::test_recorded_interface_matches_the_pinned_shared_workflow",
        "tests/test_release_gate_race.py::test_pinned_shared_workflow_releases_exactly_github_sha",
    } <= found


def test_every_network_test_is_selected_by_a_network_step_where_a_skip_fails():
    """#149: three network tests were in no network step, so CI always skipped them."""
    assert sorted(network_tests() - selected_network_tests()) == []


def test_every_selected_node_is_a_real_network_test():
    # A renamed test would leave a stale node id that pytest reports as "not found".
    assert sorted(selected_network_tests() - network_tests()) == []
