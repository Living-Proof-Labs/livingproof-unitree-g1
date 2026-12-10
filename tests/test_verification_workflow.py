# SPDX-License-Identifier: Apache-2.0
"""The Test workflow runs the Verification Reports Action and the gate waits for it.

Each check here is one a reviewer would otherwise make by reading test.yml: the Action is
pinned to an exact release, the caller grants only what the Action needs, nothing is
posted, a robot FAIL grade cannot fail the gate, and a run that wrote no report can.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
# BaseLoader keeps `on` a string key and every scalar a string, as written.
DOC = yaml.load(TEXT, Loader=yaml.BaseLoader)
REPORT = DOC["jobs"]["report"]
USES = re.compile(
    r"^    uses: (?P<repo>Living-Proof-Labs/verification-reports-action)"
    r"/(?P<path>\.github/workflows/report\.yml)@(?P<sha>[0-9a-f]{40}) # (?P<tag>v\d+\.\d+\.\d+)$",
    re.M,
)


def test_report_job_runs_the_action_at_an_exact_release():
    found = USES.search(TEXT)
    assert found is not None
    assert REPORT["uses"] == f"{found['repo']}/{found['path']}@{found['sha']}"
    assert len(USES.findall(TEXT)) == 1


def test_report_job_runs_every_definition_with_the_declared_evaluators():
    assert REPORT["with"] == {"definitions": "verifications/*.toml", "evaluators": "evaluators.yml"}
    assert (ROOT / REPORT["with"]["evaluators"]).is_file()
    assert len(list((ROOT / "verifications").glob("*.toml"))) == 4


def test_report_job_never_asks_the_action_to_post_a_comment():
    text = yaml.dump(REPORT)
    assert "comment" not in REPORT["with"]
    assert "comment" not in text.replace("Verification report", "")


def test_report_job_grants_only_what_the_action_declares():
    assert DOC["permissions"] == {"contents": "read"}
    assert REPORT["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert "permissions" not in DOC["jobs"]["test"]
    assert "permissions" not in DOC["jobs"]["verification-gate"]
    assert "secrets" not in REPORT


def test_report_runs_for_pull_requests_merge_groups_and_main():
    on = DOC["on"]
    assert set(on) == {"pull_request", "merge_group", "push"}
    assert on["merge_group"]["types"] == ["checks_requested"]
    assert on["push"]["branches"] == ["main"]
    assert REPORT["if"] == "github.event_name != 'push'"
    assert "needs" not in REPORT


def test_gate_waits_for_the_report_and_ignores_the_grade():
    gate = DOC["jobs"]["verification-gate"]
    assert gate["name"] == "Robot verification gate"
    assert gate["needs"] == ["test", "report", "reports-site", "verify"]
    assert gate["if"] == "always()"
    env = gate["steps"][0]["env"]
    assert env == {
        "EVENT_NAME": "${{ github.event_name }}",
        "TEST_RESULT": "${{ needs.test.result }}",
        "REPORT_RESULT": "${{ needs.report.result }}",
        "SITE_RESULT": "${{ needs.reports-site.result }}",
        "VERIFY_RESULT": "${{ needs.verify.result }}",
    }
    # The Action's `status` output stays ok for a FAIL grade, and the gate reads job results only.
    text = json.dumps(gate)
    assert "grade" not in text and "outputs" not in text


def test_release_waits_for_the_whole_test_workflow():
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "workflows: [Test]" in release
    assert "github.event.workflow_run.conclusion == 'success'" in release


def test_renovate_can_bump_the_pinned_action_and_is_not_told_to_skip_it():
    config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    assert "github-actions" in config["enabledManagers"]
    for rule in config.get("packageRules", []):
        assert "verification-reports-action" not in json.dumps(rule)


SITE_STEP = re.compile(
    r"^Living-Proof-Labs/verification-reports-action/site@(?P<sha>[0-9a-f]{40})$"
)


def test_reports_section_is_built_from_the_same_runs_report_on_every_run():
    job = DOC["jobs"]["reports-site"]
    assert job["needs"] == "report"
    assert "permissions" not in job
    assert job["if"] == "github.event_name != 'push'"
    uses = [step.get("uses", "") for step in job["steps"]]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", uses[0])
    assert job["steps"][0]["with"] == {"persist-credentials": "false"}
    assert re.fullmatch(r"actions/download-artifact@[0-9a-f]{40}", uses[1])
    assert job["steps"][1]["with"] == {
        "name": "verification-report",
        "path": "artifacts/verification-report",
    }
    place = job["steps"][2]
    assert place["run"] == (
        "python3 tools/docs/reports_section.py place-thresholds artifacts/verification-report"
    )
    site = job["steps"][3]
    found = SITE_STEP.fullmatch(site["uses"])
    assert found is not None
    assert found["sha"] == REPORT["uses"].rsplit("@", 1)[1]
    # Pull requests upload the section as an artifact. History is restored only at a release.
    assert site["with"] == {
        "runs-dir": "artifacts/verification-report",
        "output-dir": "artifacts/reports-site/reports",
        "evaluators": "evaluators.yml",
        "restore-history": "false",
        "site-url": "https://docs.livingprooflabs.com/livingproof-unitree-g1/",
    }
    assert len(job["steps"]) == 4


def test_a_reports_section_that_cannot_be_built_fails_the_gate_too():
    gate = DOC["jobs"]["verification-gate"]
    assert gate["needs"] == ["test", "report", "reports-site", "verify"]
    assert gate["steps"][0]["env"]["SITE_RESULT"] == "${{ needs.reports-site.result }}"
    assert 'test "$SITE_RESULT" = success' in gate["steps"][0]["run"]


# The three places this repository calls the Verification Reports Action. They move together.
ACTION = "Living-Proof-Labs/verification-reports-action"
ACTION_FILES = (
    ".github/workflows/test.yml",
    ".github/workflows/manual.yml",
    ".github/workflows/reports.yml",
)
ACTION_REFERENCE = re.compile(
    rf"^\s*(?:-\s+)?(?:uses:\s+)?{ACTION}/(?P<path>\.github/workflows/report\.yml|site)"
    r"@(?P<sha>[0-9a-f]{40}) # (?P<tag>v\d+\.\d+\.\d+)$",
    re.M,
)
# v3.13.0 is the first release that has the reporter draw the Pinned inputs HTML section
# (verification-reports-action#87). This repository adopts the Action from that release on.
FIRST_ADOPTED = (3, 13, 0)


def _action_references():
    found = []
    for name in ACTION_FILES:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert text.count(f"{ACTION}/") == len(ACTION_REFERENCE.findall(text)), (
            f"{name}: every reference to the Action needs a full sha and a # vX.Y.Z comment"
        )
        found += [(name, m["path"], m["sha"], m["tag"]) for m in ACTION_REFERENCE.finditer(text)]
    return found


def test_five_action_references_pin_one_release_and_name_its_tag():
    found = _action_references()
    assert sorted((name, path) for name, path, _, _ in found) == [
        (".github/workflows/manual.yml", "site"),
        (".github/workflows/reports.yml", ".github/workflows/report.yml"),
        (".github/workflows/reports.yml", "site"),
        (".github/workflows/test.yml", ".github/workflows/report.yml"),
        (".github/workflows/test.yml", "site"),
    ]
    assert len({(sha, tag) for _, _, sha, tag in found}) == 1, "re-pin all five together"


def test_the_action_is_pinned_at_or_after_the_first_adopted_release():
    tag = _action_references()[0][3]
    assert tuple(int(x) for x in tag[1:].split(".")) >= FIRST_ADOPTED, tag


def test_a_comment_tag_that_resolves_elsewhere_is_caught_without_the_network():
    table = {"refs/tags/v1.0.0^{}": "a" * 40, "refs/tags/v1.1.0": "b" * 40}

    def lookup(ref):
        return table.get(ref, "")

    assert _resolved("v1.0.0", lookup) == "a" * 40  # an annotated tag peels to its commit
    assert _resolved("v1.1.0", lookup) == "b" * 40  # a lightweight tag is the commit
    assert _resolved("v1.2.0", lookup) == ""  # a tag that does not exist matches no pin


def _resolved(tag, lookup=None):
    def ls_remote(ref):
        out = subprocess.run(
            ["git", "ls-remote", f"https://github.com/{ACTION}.git", ref],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout.split()
        return out[0] if out else ""

    lookup = lookup or ls_remote
    return lookup(f"refs/tags/{tag}^{{}}") or lookup(f"refs/tags/{tag}")


def _wrong_comments(references, lookup=None):
    """Each reference whose # vX.Y.Z comment is not the tag of its pinned commit."""
    return [
        f"{name} {path}: # {tag} is not commit {sha}"
        for name, path, sha, tag in references
        if _resolved(tag, lookup) != sha
    ]


def test_all_three_pins_with_the_same_wrong_comment_are_caught_without_the_network():
    sha = "5ae0af9a34f13f1d4f190fec07c9cd659eda4333"
    table = {"refs/tags/v3.13.0^{}": sha, "refs/tags/v3.13.1^{}": "c" * 40}
    references = [
        (".github/workflows/test.yml", ".github/workflows/report.yml", sha, "v3.13.1"),
        (".github/workflows/test.yml", "site", sha, "v3.13.1"),
        (".github/workflows/manual.yml", "site", sha, "v3.13.1"),
    ]
    assert len(_wrong_comments(references, lambda ref: table.get(ref, ""))) == 3
    right = [(n, p, sha, "v3.13.0") for n, p, _, _ in references]
    assert _wrong_comments(right, lambda ref: table.get(ref, "")) == []


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_each_action_comment_tag_resolves_to_the_pinned_commit():
    assert _wrong_comments(_action_references()) == []


def test_ci_runs_the_real_tag_check_with_the_network_and_a_skip_fails_it():
    steps = DOC["jobs"]["test"]["steps"]
    step = next(s for s in steps if s.get("name") == "Action pin comments name the real tags")
    assert step["env"] == {"LIVINGPROOF_NETWORK": "1"}
    assert "continue-on-error" not in step
    run = step["run"]
    assert "set -euo pipefail" in run
    assert (
        "tests/test_verification_workflow.py::test_each_action_comment_tag_resolves_to_the_pinned_commit"
        in run
    )
    assert "! grep -qi skipped" in run
    # The test job is in the gate, so a failing step stops the merge.
    assert "test" in DOC["jobs"]["verification-gate"]["needs"]
