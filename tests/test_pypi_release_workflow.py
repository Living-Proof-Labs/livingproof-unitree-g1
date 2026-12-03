# SPDX-License-Identifier: Apache-2.0
"""Boundaries for the split immutable release and explicitly disabled PyPI draft."""

from pathlib import Path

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
    assert set(release["jobs"]) == {"release", "package-release", "assemble", "deploy-manual"}
    assert release["jobs"]["deploy-manual"]["needs"] == ["release", "assemble"]
    relay = load("dispatch-pypi.yml")
    assert relay["on"] == {
        "workflow_run": {"workflows": ["Release"], "types": ["completed"], "branches": ["main"]}
    }
    assert "conclusion == 'failure'" in relay["jobs"]["dispatch"]["if"]


def test_the_missing_released_proof_keeps_dispatch_and_publishing_inert():
    relay = load("dispatch-pypi.yml")["jobs"]["dispatch"]
    receiver = load("publish-pypi.yml")
    required = receiver["on"]["workflow_dispatch"]["inputs"]
    assert set(required) == {"release_tag", "source_sha", "release_run_id"}
    assert all(
        item["required"] == "true" and item["type"] == "string" for item in required.values()
    )
    prepare = receiver["jobs"]["prepare"]
    publish = receiver["jobs"]["publish"]

    for job, step_id in [(relay, "discover"), (prepare, "stage")]:
        hold = job["steps"][1]
        assert hold["id"] == step_id
        assert hold["run"].splitlines()[-1] == "exit 1"
        assert not ({"uses", "continue-on-error", "if"} & hold.keys())
        assert "id-token" not in job["permissions"]
        assert "github.ref_protected" in job["if"]

    assert relay["steps"][-1]["if"] == "steps.discover.outputs.tag != ''"
    assert relay["steps"][-1]["with"]["source-event"] == "split-release"
    assert 'check_distributions.sh" verify' in prepare["steps"][-2]["run"]
    assert prepare["outputs"]["checksums"] == "${{ steps.stage.outputs.checksums }}"
    assert publish["needs"] == "prepare"
    assert publish["permissions"] == {"id-token": "write"}
    assert publish["environment"]["name"] == "pypi"
    assert "github.ref_protected" in publish["if"]
    assert "needs.prepare.outputs.checksums != ''" in publish["if"]
    assert all("checkout@" not in step.get("uses", "") for step in publish["steps"])
    assert publish["steps"][0]["with"]["artifact-ids"] == "${{ needs.prepare.outputs.artifact-id }}"
    assert publish["steps"][1]["with"]["checksums"] == "${{ needs.prepare.outputs.checksums }}"
    assert publish["steps"][2]["with"] == {"packages-dir": "pypi-dist/"}
