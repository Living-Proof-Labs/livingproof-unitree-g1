# SPDX-License-Identifier: Apache-2.0
"""test.yml stays the only pytest CI, least-privilege, SHA-pinned, on amd64 and arm64."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
TEST = WORKFLOWS / "test.yml"
# The one step that may hold the job's read-only token (#149). It reads the GitHub REST API, and a
# hosted runner's shared anonymous quota (60 an hour per IP) was already used up: HTTP 403.
TOKEN_STEP = "Brand lock and guidelines pins match their releases"


def _code(text: str) -> str:
    return "\n".join(line.split(" #", 1)[0].rstrip() for line in text.splitlines())


def test_test_workflow_is_read_only_and_uses_no_secrets():
    code = _code(TEST.read_text(encoding="utf-8"))
    top = re.search(r"^permissions:\n((?:[ \t]+.+\n?)+)", code + "\n", re.M)
    assert top is not None and top.group(1).strip() == "contents: read"
    assert len(re.findall(r"^\s*permissions\s*:", code, re.M)) == 1
    assert "\n  report:\n" not in code
    assert re.findall(r"write\S*", code) == []
    assert "secrets" not in code
    assert "pull_request_target" not in code and "workflow_run" not in code
    assert "persist-credentials: false" in code


def test_only_the_brand_lock_network_step_gets_the_read_only_token():
    code = _code(TEST.read_text(encoding="utf-8"))
    # Two mentions, both on the one env line: the variable name and github.token. No job- or
    # workflow-level env, no secrets.GITHUB_TOKEN, no GH_TOKEN, no other step.
    assert re.findall(r"GITHUB_TOKEN|GH_TOKEN|github\.token|secrets\.", code) == [
        "GITHUB_TOKEN",
        "github.token",
    ]
    doc = yaml.load(TEST.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert "env" not in doc and all("env" not in job for job in doc["jobs"].values())
    holders = [
        step.get("name")
        for job in doc["jobs"].values()
        for step in job.get("steps", [])
        if "GITHUB_TOKEN" in step.get("env", {})
    ]
    assert holders == [TOKEN_STEP]
    (step,) = [s for s in doc["jobs"]["test"]["steps"] if s.get("name") == TOKEN_STEP]
    assert step["env"] == {"LIVINGPROOF_NETWORK": "1", "GITHUB_TOKEN": "${{ github.token }}"}
    assert "GITHUB_TOKEN" not in step["run"]


def test_test_workflow_triggers_on_pull_requests_and_main():
    code = _code(TEST.read_text(encoding="utf-8"))
    on = re.search(r"^on:\n((?:[ \t]+.+\n)+)", code + "\n", re.M)
    assert on is not None
    block = on.group(1)
    assert re.search(r"^  pull_request:\s*$", block, re.M)
    assert re.search(r"^  push:\n    branches: \[main\]\s*$", block, re.M)


def test_every_action_is_pinned_to_a_full_commit():
    code = _code(TEST.read_text(encoding="utf-8"))
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", code, re.M)
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}", ref), ref
    calls = re.findall(r"^  ([\w-]+):\n(?:(?:    .*)?\n)*?    uses:", code + "\n", re.M)
    assert calls == []


def test_matrix_runs_on_both_native_architectures():
    code = _code(TEST.read_text(encoding="utf-8"))
    matrix = re.search(r"^\s*os:\s*\[([^\]]*)\]", code, re.M)
    assert matrix is not None
    assert [s.strip() for s in matrix.group(1).split(",")] == ["ubuntu-24.04", "ubuntu-24.04-arm"]
    assert "runs-on: ${{ matrix.os }}" in code
    assert "binfmt" not in code and "qemu" not in code.lower()


def test_test_yml_is_the_only_workflow_that_runs_pytest():
    runners = sorted(
        p.name for p in WORKFLOWS.glob("*.y*ml") if "pytest" in _code(p.read_text(encoding="utf-8"))
    )
    assert runners == ["test.yml"]
    assert not (WORKFLOWS / "verify.yml").exists()


def test_native_checks_use_the_shared_image_and_checkout():
    doc = yaml.load(TEST.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    native = doc["jobs"]["test"]
    image = native["container"]["image"]
    assert re.fullmatch(
        r"ghcr\.io/living-proof-labs/livingproof:[0-9.]+-development@sha256:[0-9a-f]{64}",
        image,
    )
    assert native["container"]["env"] == {
        "UV_PROJECT_ENVIRONMENT": ".venv",
        "UV_PYTHON_DOWNLOADS": "never",
    }
    native_code = repr(native["steps"])
    assert all(
        bootstrap not in native_code
        for bootstrap in ("setup-python", "pip install uv", "apt-get", "setup-uv")
    )
    by_name = {step.get("name"): step for step in native["steps"]}
    test = by_name["Test"]
    assert test["env"]["TEST_SOURCE"] == "${{ github.event.pull_request.head.sha || github.sha }}"
    assert 'test "$(git rev-parse HEAD)" = "$TEST_SOURCE"' in test["run"]
    assert "assert path.is_relative_to(root)" in test["run"]
    assert (
        "tools/check_distributions.sh build"
        in by_name["Build and exercise both candidate G1 archives"]["run"]
    )
