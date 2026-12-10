# SPDX-License-Identifier: Apache-2.0
"""Execute the real gates: package release is separate, PR reports stay required."""

import copy
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/docs"))
from select_publication import select  # noqa: E402


def workflow(name):
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


@pytest.mark.parametrize("event", ["pull_request", "merge_group", "push"])
@pytest.mark.parametrize("native", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("report", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("site", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("verify", ["success", "failure", "cancelled", "skipped"])
def test_actual_required_gate(event, native, report, site, verify):
    jobs = workflow("test.yml")["jobs"]
    gate = next(job for job in jobs.values() if job.get("name") == "Robot verification gate")
    assert gate["needs"] == ["test", "report", "reports-site", "verify"]
    assert gate["if"] == "always()"
    result = subprocess.run(
        ["bash", "-e", "-c", gate["steps"][0]["run"]],
        env={
            **os.environ,
            "EVENT_NAME": event,
            "TEST_RESULT": native,
            "REPORT_RESULT": report,
            "SITE_RESULT": site,
            "VERIFY_RESULT": verify,
        },
        capture_output=True,
    )
    expected = "skipped" if event == "push" else "success"
    assert (result.returncode == 0) == (
        native == "success" and verify == "success" and report == site == expected
    )


def test_report_jobs_preserved_in_main_lane_and_pr_gate():
    main = workflow("reports.yml")
    assert main["on"] == {"push": {"branches": ["main"]}}
    assert set(main["jobs"]) == {"report", "reports-site"}
    for name, job in main["jobs"].items():
        pr = copy.deepcopy(workflow("test.yml")["jobs"][name])
        assert pr.pop("if") == "github.event_name != 'push'"
        assert job == pr
    assert set(workflow("release.yml")["jobs"]) == {"release", "package-release", "assemble"}


def assert_delivery(doc):
    assert doc["on"] == {
        "workflow_run": {
            "workflows": ["Release", "Main verification reports"],
            "types": ["completed"],
            "branches": ["main"],
        }
    }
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


def fixture(releases=True, reports=True, release_changes=None, run_changes=None):
    release = {"tag_name": "v2.5.0", "draft": False, "prerelease": False, "immutable": True}
    release["published_at"] = "2026-12-04T00:00:00Z"
    release.update(release_changes or {})
    run = {
        "id": 42,
        "name": "Main verification reports",
        "path": ".github/workflows/reports.yml",
        "head_sha": SHA,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "repository": {"full_name": REPO},
        "head_repository": {"full_name": REPO},
    }
    run.update(run_changes or {})

    def api(path):
        if "/releases?" in path:
            return [release] if releases else []
        if "/commits/" in path:
            return {"sha": SHA}
        if "/runs?" in path:
            return {"workflow_runs": [{"id": 42}] if reports else []}
        if path.endswith("/runs/42"):
            return run
        raise AssertionError(path)

    return api


@pytest.mark.parametrize("release_first", [True, False])
def test_both_completion_orders_wait_then_join(release_first):
    assert select(fixture(releases=release_first, reports=not release_first), REPO, SHA) is None
    assert select(fixture(), REPO, SHA) == "v2.5.0"


@pytest.mark.parametrize(
    "change", [{"draft": True}, {"prerelease": True}, {"immutable": False}, {"tag_name": "nightly"}]
)
def test_unpublished_or_mutable_release_never_deploys(change):
    assert select(fixture(release_changes=change), REPO, SHA) is None


@pytest.mark.parametrize(
    "change",
    [
        {"head_sha": "b" * 40},
        {"conclusion": "failure"},
        {"head_repository": {"full_name": "fork/repo"}},
        {"event": "pull_request"},
        {"path": ".github/workflows/test.yml"},
    ],
)
def test_wrong_report_identity_refused(change):
    with pytest.raises(ValueError):
        select(fixture(run_changes=change), REPO, SHA)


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
