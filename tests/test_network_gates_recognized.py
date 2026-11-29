# SPDX-License-Identifier: Apache-2.0
"""Every LIVINGPROOF_NETWORK gate is one test_network_tests_in_ci.py can see (#149).

test_network_tests_in_ci.py finds network tests by their module-level
@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), ...) decorator. A gate in
any other shape (a test method in a class, an aliased marker, a module pytestmark, a
pytest.skip in the body, `from pytest import mark`, a file in a subdirectory) would be
invisible to it, so a new network test could again be skipped in CI with nothing failing.
This fails on any such gate, so it is either rewritten in the recognized shape or the
coverage test is taught the new one. It also fails if a network step only runs on some
runs (`if:`), since the coverage test counts a step as running on both architectures.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_network_tests_in_ci as coverage  # noqa: E402

ROOT = coverage.ROOT
ENV = "LIVINGPROOF_NETWORK"


def _is_skip_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = ast.unparse(node.func)
    return name.split(".")[-1] in {"skip", "skipif"}


def _mentions_env(node: ast.AST) -> bool:
    return ENV in ast.unparse(node)


def _skips_in(body: list[ast.stmt]) -> bool:
    return any(_is_skip_call(n) for stmt in body for n in ast.walk(stmt))


def gates_in(source: str, rel: str, eligible: bool) -> list[str]:
    """Network gates in one file's source that network_tests() would not count.

    eligible: the file is a tests/test_*.py module network_tests() reads.
    """
    tree = ast.parse(source)
    recognized = set()
    if eligible:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                coverage._is_network_skipif(d) for d in node.decorator_list
            ):
                recognized |= {id(d) for d in node.decorator_list}
    found = []
    for node in ast.walk(tree):
        if _is_skip_call(node) and _mentions_env(node) and id(node) not in recognized:
            found.append(f"{rel}:{node.lineno}: {ast.unparse(node)[:80]}")
        elif (
            isinstance(node, ast.If)
            and _mentions_env(node.test)
            and (_skips_in(node.body) or _skips_in(node.orelse))
        ):
            found.append(f"{rel}:{node.lineno}: if {ast.unparse(node.test)[:80]}: skip")
        elif (
            isinstance(node, ast.Assign)
            and _mentions_env(node.value)
            and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
        ):
            found.append(f"{rel}:{node.lineno}: {ast.unparse(node)[:80]}")
    return found


def unrecognized_gates() -> list[str]:
    """Every network gate in tests/ that network_tests() does not count as a network test."""
    skip = {Path(__file__).resolve(), Path(coverage.__file__).resolve()}
    found = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if path.resolve() in skip:
            continue
        eligible = path.parent == ROOT / "tests" and path.name.startswith("test_")
        rel = path.relative_to(ROOT).as_posix()
        found += gates_in(path.read_text(encoding="utf-8"), rel, eligible)
    return sorted(set(found))


GATE = 'skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="x")'
HEAD = "import os\nimport pytest\n"
INVISIBLE = {
    "class method": HEAD
    + f"class TestNet:\n    @pytest.mark.{GATE}\n    def test_a(self):\n        pass\n",
    "aliased marker": HEAD + f"NETWORK = pytest.mark.{GATE}\n@NETWORK\ndef test_a():\n    pass\n",
    "module pytestmark": HEAD + f"pytestmark = pytest.mark.{GATE}\ndef test_a():\n    pass\n",
    "skip in the body": HEAD
    + 'def test_a():\n    if not os.environ.get("LIVINGPROOF_NETWORK"):\n        pytest.skip("x")\n',
    "from pytest import mark": f"import os\nfrom pytest import mark\n@mark.{GATE}\ndef test_a():\n    pass\n",
}


def test_every_network_gate_is_a_recognized_module_level_skipif():
    assert unrecognized_gates() == []


@pytest.mark.parametrize("shape", sorted(INVISIBLE))
def test_each_invisible_gate_shape_is_caught(shape):
    assert gates_in(INVISIBLE[shape], "tests/test_x.py", eligible=True), shape


def test_a_recognized_gate_in_a_subdirectory_is_caught():
    source = HEAD + f"@pytest.mark.{GATE}\ndef test_a():\n    pass\n"
    assert gates_in(source, "tests/test_x.py", eligible=True) == []
    assert gates_in(source, "tests/sub/test_x.py", eligible=False)


def test_no_network_step_runs_conditionally():
    conditional = [s["name"] for s in coverage.network_steps() if "if" in s]
    assert conditional == []
