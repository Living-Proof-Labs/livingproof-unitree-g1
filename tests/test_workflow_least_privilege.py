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
    # The top-level block and the report job's. The report job calls the Verification Reports
    # Action, whose comment job declares pull-requests: write, so the caller must grant it.
    # comment stays false (checked in test_verification_workflow.py), so nothing is posted.
    assert len(re.findall(r"^\s*permissions\s*:", code, re.M)) == 2
    report = re.search(r"^  report:\n((?:    .*\n|\n)+)", code + "\n", re.M).group(1)
    granted = re.search(r"^    permissions:\n((?:      .+\n)+)", report, re.M).group(1)
    assert granted.split() == ["contents:", "read", "pull-requests:", "write"]
    assert re.findall(r"write\S*", code) == ["write"]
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
    # Steps only, except the one reusable workflow call that runs the verification report.
    calls = re.findall(r"^  ([\w-]+):\n(?:(?:    .*)?\n)*?    uses:", code + "\n", re.M)
    assert calls == ["report"]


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
