# SPDX-License-Identifier: Apache-2.0
"""Boundaries for the split immutable release and attempt-bound PyPI delivery."""

from hashlib import sha256
import os
from pathlib import Path
import subprocess

import pytest

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def load(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def test_only_attempt_bound_release_and_relay_names_are_used():
    assert load("release.yml")["run-name"] == (
        "PyPI release ${{ github.event.workflow_run.head_sha }} "
        "(Test ${{ github.event.workflow_run.id }}:${{ github.event.workflow_run.run_attempt }})"
    )
    assert load("dispatch-pypi.yml")["run-name"] == (
        "PyPI relay ${{ github.event.workflow_run.head_sha }} "
        "(Release ${{ github.event.workflow_run.id }}:${{ github.event.workflow_run.run_attempt }})"
    )


def test_release_and_pages_do_not_depend_on_pypi():
    release = load("release.yml")
    assert set(release["jobs"]) == {"release", "package-release", "assemble"}
    assert load("publish-manual.yml")["jobs"]["deploy"]["needs"] == "select"
    relay = load("dispatch-pypi.yml")
    assert relay["on"] == {
        "workflow_run": {"workflows": ["Release"], "types": ["completed"], "branches": ["main"]}
    }
    assert "conclusion == 'failure'" in relay["jobs"]["dispatch"]["if"]


def test_relay_and_receiver_share_the_exact_released_authentication_contract():
    relay = load("dispatch-pypi.yml")["jobs"]["dispatch"]
    receiver = load("publish-pypi.yml")
    required = receiver["on"]["workflow_dispatch"]["inputs"]
    assert set(required) == {"release_tag", "source_sha", "release_run_id"}
    assert all(
        item["required"] == "true" and item["type"] == "string" for item in required.values()
    )
    prepare = receiver["jobs"]["prepare"]
    publish = receiver["jobs"]["publish"]

    shared = (
        "Living-Proof-Labs/collaboration-guidelines/.github/actions/split-pypi-proof@"
        "66bdb686e0103c3357a579f2e002b17853cf8a87"
    )
    for job in [relay, prepare]:
        assert "id-token" not in job["permissions"]
        assert "github.ref_protected" in job["if"]
        assert job["steps"][1]["uses"] == shared
        assert "continue-on-error" not in job["steps"][1]
    assert relay["steps"][1]["id"] == "discover"
    assert relay["steps"][1]["with"] == {
        "mode": "discover",
        "distribution": "livingproof-unitree-g1",
    }
    assert relay["steps"][-1]["if"] == "steps.discover.outputs.tag != ''"
    assert relay["steps"][-1]["with"]["source-event"] == "split-release"
    assert prepare["steps"][1]["id"] == "stage"
    assert prepare["steps"][1]["with"] == {
        "mode": "stage",
        "distribution": "livingproof-unitree-g1",
        "tag": "${{ inputs.release_tag }}",
        "source-sha": "${{ inputs.source_sha }}",
        "relay-run-id": "${{ inputs.release_run_id }}",
    }
    receipt = prepare["steps"][2]
    assert receipt["id"] == "receipt"
    assert receipt["working-directory"] == "pypi-dist"
    assert receipt["env"]["RELEASE_TAG"] == "${{ steps.stage.outputs.tag }}"
    assert 'sha256sum -- "$wheel" "$sdist"' in receipt["run"]
    assert 'check_distributions.sh" verify' in prepare["steps"][-3]["run"]
    assert prepare["steps"][-2]["uses"] == publish["steps"][1]["uses"]
    assert prepare["steps"][-2]["with"]["checksums"] == "${{ steps.receipt.outputs.checksums }}"
    assert prepare["outputs"]["checksums"] == "${{ steps.receipt.outputs.checksums }}"
    assert publish["needs"] == "prepare"
    assert publish["permissions"] == {"id-token": "write"}
    assert publish["environment"]["name"] == "pypi"
    assert "github.ref_protected" in publish["if"]
    assert "needs.prepare.outputs.checksums != ''" in publish["if"]
    assert all("checkout@" not in step.get("uses", "") for step in publish["steps"])
    assert publish["steps"][0]["with"]["artifact-ids"] == "${{ needs.prepare.outputs.artifact-id }}"
    assert publish["steps"][1]["with"]["checksums"] == "${{ needs.prepare.outputs.checksums }}"
    assert publish["steps"][2]["with"] == {"packages-dir": "pypi-dist/"}


@pytest.mark.parametrize("extra", [None, "unexpected.whl", ".unreviewed", "unexpected-dir/"])
def test_assembly_requires_exact_complete_asset_set(tmp_path, extra):
    check = load("release.yml")["jobs"]["assemble"]["steps"][1]["run"]
    names = [
        "livingproof_unitree_g1-2.4.18-py3-none-any.whl",
        "livingproof_unitree_g1-2.4.18.tar.gz",
    ]
    for name in names:
        (tmp_path / name).write_bytes(f"benign fixture: {name}\n".encode())
    manifest = "".join(
        f"{sha256((tmp_path / name).read_bytes()).hexdigest()}  {name}\n" for name in names
    )
    (tmp_path / "SHA256SUMS").write_text(manifest)
    if extra and extra.endswith("/"):
        (tmp_path / extra).mkdir()
    elif extra:
        (tmp_path / extra).write_bytes(b"unverified bytes")
    result = subprocess.run(
        ["bash", "-c", check],
        cwd=tmp_path,
        env={
            **os.environ,
            "CHECKSUM_DIGEST": sha256(manifest.encode()).hexdigest(),
            "RELEASE_VERSION": "2.4.18",
        },
        capture_output=True,
        check=False,
    )
    assert (result.returncode == 0) == (extra is None), result


@pytest.mark.parametrize(
    "workflow,job", [("release.yml", "package-release"), ("publish-pypi.yml", "prepare")]
)
def test_release_proofs_provision_exact_python_before_uv(workflow, job):
    steps = load(workflow)["jobs"][job]["steps"]
    native = load("test.yml")["jobs"]["test"]["steps"]
    setup = next(
        step for step in native if step.get("uses", "").startswith("actions/setup-python@")
    )
    python_index = next(
        i
        for i, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/setup-python@")
    )
    uv_index = next(
        i for i, step in enumerate(steps) if step.get("uses", "").startswith("astral-sh/setup-uv@")
    )
    proof_index = next(
        i for i, step in enumerate(steps) if "check_distributions.sh" in step.get("run", "")
    )
    assert steps[python_index] == setup
    assert setup["with"]["python-version"] == "3.12.16"
    assert python_index < uv_index < proof_index
    assert steps[uv_index]["with"]["python-version"] == "3.12.16"
    assert (
        "--no-python-downloads"
        in (WORKFLOWS.parents[1] / "tools/check_distributions.sh").read_text()
    )
    assert "id-token" not in load(workflow)["jobs"][job]["permissions"]
    assert all(
        "setup-python@" not in step.get("uses", "")
        for step in load("publish-pypi.yml")["jobs"]["publish"]["steps"]
    )
