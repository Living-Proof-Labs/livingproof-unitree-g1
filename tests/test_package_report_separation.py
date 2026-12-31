# SPDX-License-Identifier: Apache-2.0
"""The package release and the manual stay separate from the retired report pipeline."""

from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/docs"))
from select_publication import select, select_test_run  # noqa: E402


def workflow(name):
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


def test_release_jobs_stay_independent_of_the_retired_report_pipeline():
    assert not (ROOT / ".github/workflows/reports.yml").exists()
    assert set(workflow("release.yml")["jobs"]) == {"release", "package-release", "assemble"}


def assert_delivery(doc):
    assert doc["on"] == {
        "workflow_run": {
            "workflows": ["Release"],
            "types": ["completed"],
            "branches": ["main"],
        }
    }
    assert "reports.yml" not in doc["jobs"]["select"]["if"]
    assert doc["jobs"]["select"]["permissions"] == {"contents": "read", "actions": "read"}
    guard = doc["jobs"]["select"]["if"]
    for clause in [
        "github.ref_protected",
        "github.event.workflow_run.head_sha == github.sha",
        "github.event.workflow_run.head_repository.id == github.repository_id",
    ]:
        assert clause in guard
    assert doc["jobs"]["deploy"] == {
        "permissions": {
            "contents": "read",
            "actions": "read",
            "deployments": "read",
            "pages": "write",
            "id-token": "write",
        },
        "uses": "./.github/workflows/manual.yml",
        "needs": "select",
        "if": "needs.select.outputs.tag != ''",
        "with": {
            "release_tag": "${{ needs.select.outputs.tag }}",
            "release_version": "${{ needs.select.outputs.version }}",
            "test_run_id": "${{ needs.select.outputs.test_run_id }}",
            "test_run_attempt": "${{ needs.select.outputs.test_run_attempt }}",
        },
    }


@pytest.mark.parametrize("mutation", [None, "write", "ungated", "no-dependency", "inline-code"])
def test_publication_boundaries(mutation):
    doc = workflow("publish-manual.yml")
    job = doc["jobs"]["deploy"]
    if mutation == "write":
        job["permissions"]["contents"] = "write"
    if mutation == "ungated":
        job["if"] = "always()"
    if mutation == "no-dependency":
        del job["needs"]
    if mutation == "inline-code":
        job["steps"] = [{"run": "untrusted"}]
    if mutation:
        with pytest.raises(AssertionError):
            assert_delivery(doc)
    else:
        assert_delivery(doc)


SHA = "a" * 40
REPO = "Living-Proof-Labs/livingproof-unitree-g1"


def fixture(releases=True, release_changes=None):
    release = {"tag_name": "v2.5.0", "draft": False, "prerelease": False, "immutable": True}
    release["published_at"] = "2026-12-04T00:00:00Z"
    release.update(release_changes or {})

    def api(path):
        if "/releases?" in path:
            return [release] if releases else []
        if "/commits/" in path:
            return {"sha": SHA}
        raise AssertionError(path)

    return api


def test_an_immutable_release_for_the_commit_is_selected_without_a_report_run():
    assert select(fixture(releases=False), REPO, SHA) is None
    assert select(fixture(), REPO, SHA) == "v2.5.0"


@pytest.mark.parametrize(
    "change", [{"draft": True}, {"prerelease": True}, {"immutable": False}, {"tag_name": "nightly"}]
)
def test_unpublished_or_mutable_release_never_deploys(change):
    assert select(fixture(release_changes=change), REPO, SHA) is None


def test_api_errors_do_not_publish():
    def denied(path):
        raise RuntimeError("403 fixture")

    with pytest.raises(RuntimeError):
        select(denied, REPO, SHA)


def test_unpublished_timestamp_or_wrong_commit_waits():
    assert select(fixture(release_changes={"published_at": None}), REPO, SHA) is None
    real = fixture()

    def wrong(path):
        return {"sha": "b" * 40} if "/commits/" in path else real(path)

    assert select(wrong, REPO, SHA) is None
    with pytest.raises(ValueError):
        select(real, REPO, "main")


def test_select_test_run_picks_matching_non_expired_artifact():
    def api(path):
        if "workflows/test.yml/runs" in path:
            return {
                "workflow_runs": [
                    {
                        "id": 100,
                        "run_attempt": 1,
                        "event": "push",
                        "head_branch": "main",
                        "head_sha": SHA,
                        "status": "completed",
                        "conclusion": "failure",
                    },
                    {
                        "id": 200,
                        "run_attempt": 2,
                        "event": "push",
                        "head_branch": "main",
                        "head_sha": SHA,
                        "status": "completed",
                        "conclusion": "success",
                    },
                ]
            }
        if "actions/runs/200/artifacts" in path:
            return {
                "artifacts": [
                    {"name": "g1-verify-results-200-1", "expired": False},
                    {"name": "g1-verify-results-200-2", "expired": True},
                    {"name": "g1-verify-results-200-3", "expired": False},
                ]
            }
        raise AssertionError(path)

    assert select_test_run(api, REPO, SHA) == ("200", "1")
    with pytest.raises(ValueError):
        select_test_run(api, REPO, "main")


def test_select_test_run_returns_none_when_no_artifact_remains():
    def api(path):
        if "workflows/test.yml/runs" in path:
            return {
                "workflow_runs": [
                    {
                        "id": 200,
                        "run_attempt": 1,
                        "event": "push",
                        "head_branch": "main",
                        "head_sha": SHA,
                        "status": "completed",
                        "conclusion": "success",
                    }
                ]
            }
        if "actions/runs/200/artifacts" in path:
            return {"artifacts": [{"name": "g1-verify-results-200-1", "expired": True}]}
        raise AssertionError(path)

    assert select_test_run(api, REPO, SHA) is None
