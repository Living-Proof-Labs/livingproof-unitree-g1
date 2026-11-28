# SPDX-License-Identifier: Apache-2.0
"""The Test workflow runs the Verification Reports Action and the gate waits for it.

Each check here is one a reviewer would otherwise make by reading test.yml: the Action is
pinned to an exact release, the caller grants only what the Action needs, nothing is
posted, a robot FAIL grade cannot fail the gate, and a run that wrote no report can.
"""

import json
import re
from pathlib import Path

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
    assert "if" not in REPORT and "needs" not in REPORT


def test_gate_waits_for_the_report_and_ignores_the_grade():
    gate = DOC["jobs"]["verification-gate"]
    assert gate["name"] == "Robot verification gate"
    assert gate["needs"] == ["test", "report", "reports-site"]
    assert gate["if"] == "always()"
    env = gate["steps"][0]["env"]
    assert env == {
        "TEST_RESULT": "${{ needs.test.result }}",
        "REPORT_RESULT": "${{ needs.report.result }}",
        "SITE_RESULT": "${{ needs.reports-site.result }}",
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
    assert "permissions" not in job and "if" not in job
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
    assert gate["needs"] == ["test", "report", "reports-site"]
    assert gate["steps"][0]["env"]["SITE_RESULT"] == "${{ needs.reports-site.result }}"
    assert 'test "$SITE_RESULT" = success' in gate["steps"][0]["run"]
