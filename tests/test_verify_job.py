# SPDX-License-Identifier: Apache-2.0
"""The `verify` job records a G1 run through verify-action, and the gate requires it (#202).

The job runs verify-action with the registered ``g1`` robot, pinned by full SHA, uploads the
results folder and gates on a recorded run, not on its verdict. It never needs more than
``contents: read`` and ``actions: read``, never uses a mock robot or simulator or the archived
action, and has no report step.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
# BaseLoader keeps `on` a string key and every scalar a string, as written.
DOC = yaml.load(TEXT, Loader=yaml.BaseLoader)
JOB = DOC["jobs"]["verify"]
STEPS = JOB["steps"]
ALLOWED_PERMISSIONS = {"contents": "read", "actions": "read"}


def _step(name_part):
    (step,) = [s for s in STEPS if name_part in s.get("name", "")]
    return step


def _verify_step():
    (step,) = [s for s in STEPS if s.get("uses", "").startswith("Living-Proof-Labs/verify-action@")]
    return step


def test_the_job_runs_on_pull_requests_merge_groups_and_main():
    assert set(DOC["on"]) == {"pull_request", "merge_group", "push"}
    assert DOC["on"]["merge_group"]["types"] == ["checks_requested"]
    assert DOC["on"]["push"]["branches"] == ["main"]
    assert "if" not in JOB


def test_verify_action_is_pinned_by_full_sha_with_a_version_comment():
    uses = _verify_step()["uses"]
    assert re.fullmatch(r"Living-Proof-Labs/verify-action@[0-9a-f]{40}", uses)
    assert re.search(rf"uses: {re.escape(uses)} # v\d+\.\d+\.\d+$", TEXT, re.M)


def test_the_job_runs_in_the_pinned_image_by_index_digest():
    base = _step("Add the G1 robot to the pinned")["env"]["BASE_IMAGE"]
    assert re.fullmatch(
        r"ghcr\.io/living-proof-labs/livingproof:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", base
    )
    assert "container" not in JOB  # verify-action cannot start in a container job
    # The robot is added on top of the image. The image's own packages are not replaced.
    assert "pip install --no-deps --no-index" in _step("Add the G1 robot to the pinned")["run"]


def test_the_image_command_comes_from_the_pinned_shim_before_verify_action_runs():
    shim = _step("Put the image command first on PATH")
    assert re.fullmatch(
        r"Living-Proof-Labs/livingproof/\.github/actions/system-test@[0-9a-f]{40}", shim["uses"]
    )
    assert re.search(rf"uses: {re.escape(shim['uses'])} # v\d+\.\d+\.\d+$", TEXT, re.M)
    assert shim["with"]["step"] == "setup-shim"
    assert shim["with"]["image"] == "${{ steps.image.outputs.image }}"
    assert STEPS.index(shim) < STEPS.index(_verify_step())


def test_the_robot_is_g1_and_nothing_is_mocked():
    with_ = _verify_step()["with"]
    assert with_["robot"] == "g1"
    assert with_.get("sim", "") != "mock"
    assert with_.get("sim", "mujoco") == "mujoco"
    assert "mock" not in json.dumps(JOB).lower().replace("--no-deps", "")


def test_the_job_asks_for_no_more_than_contents_and_actions_read():
    granted = JOB.get("permissions", {})
    assert set(granted.items()) <= set(ALLOWED_PERMISSIONS.items())
    assert DOC["permissions"] == {"contents": "read"}
    assert "pull-requests" not in json.dumps(JOB)
    assert "secrets" not in json.dumps(JOB) and "token" not in json.dumps(JOB).lower()


def test_the_job_does_not_use_the_archived_action_or_a_report_step():
    text = json.dumps(JOB)
    assert "verification-reports-action" not in text
    assert "report-action" not in text
    assert "report assemble" not in text
    assert "comment" not in text.lower()


def test_the_results_folder_is_uploaded_for_14_days():
    step = _step("Upload the results folder")
    assert re.fullmatch(r"actions/upload-artifact@[0-9a-f]{40}", step["uses"])
    assert step["with"]["retention-days"] == "14"
    assert step["with"]["if-no-files-found"] == "error"
    assert step["with"]["path"] == _verify_step()["with"]["output"]


def test_the_config_and_descriptor_are_the_ones_the_job_runs():
    config_path = ROOT / _verify_step()["with"]["config"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert config["format"] == "livingproof-verifier-config/1.0.0"
    manifest = config_path.parent / config["trial"]["evidence_manifest"]
    assert json.loads(manifest.read_text(encoding="utf-8"))
    (evaluator,) = config["evaluators"]
    descriptor = json.loads((config_path.parent / evaluator["descriptor"]).read_text("utf-8"))
    assert descriptor["format"].startswith("livingproof-evaluator-implementation/")
    # One definition to start with: the stock hallway one.
    # No world is selected here: without a simulator the verifier ignores trial.world, and the
    # package selects no world or scenario (tests/test_scenario_neutral_variants.py).
    assert "world" not in config["trial"]
    assert config["trial"]["name"] == "unitree-g1-stock-mujoco-hallway"
    assert (ROOT / "verifications/unitree-g1-stock-mujoco-hallway.toml").is_file()


def _run_recorded_run_check(tmp_path, run_id, run_json, verdict):
    env = {**os.environ, "RUN_ID": run_id, "RUN_JSON": run_json, "VERDICT": verdict}
    env.pop("GITHUB_STEP_SUMMARY", None)
    return subprocess.run(
        ["bash", "-c", _step("Require a recorded run")["run"]], env=env, capture_output=True
    ).returncode


def test_a_recorded_run_passes_whatever_its_verdict(tmp_path):
    run_json = tmp_path / "run.json"
    run_json.write_text("{}", encoding="utf-8")
    for verdict in ("PASS", "FAIL", "INCONCLUSIVE"):
        assert _run_recorded_run_check(tmp_path, "run-1", str(run_json), verdict) == 0


def test_a_missing_run_id_or_run_json_fails_the_job(tmp_path):
    run_json = tmp_path / "run.json"
    run_json.write_text("{}", encoding="utf-8")
    assert _run_recorded_run_check(tmp_path, "", str(run_json), "PASS") != 0
    assert _run_recorded_run_check(tmp_path, "run-1", "", "PASS") != 0
    assert _run_recorded_run_check(tmp_path, "run-1", str(tmp_path / "none.json"), "PASS") != 0


def test_the_gate_lists_the_verify_job_and_requires_it():
    gate = DOC["jobs"]["verification-gate"]
    assert "verify" in gate["needs"]
    assert gate["steps"][0]["env"]["VERIFY_RESULT"] == "${{ needs.verify.result }}"
    assert 'test "$VERIFY_RESULT" = success' in gate["steps"][0]["run"]


def test_the_gate_passes_with_a_recorded_fail_verdict_and_fails_without_the_job():
    # The gate reads job results only, so a recorded FAIL verdict (a successful verify job) passes.
    run = DOC["jobs"]["verification-gate"]["steps"][0]["run"]
    base = {
        **os.environ,
        "EVENT_NAME": "pull_request",
        "TEST_RESULT": "success",
        "REPORT_RESULT": "success",
        "SITE_RESULT": "success",
    }
    for verify, ok in (("success", True), ("failure", False), ("skipped", False), ("", False)):
        done = subprocess.run(
            ["bash", "-eu", "-c", run], env={**base, "VERIFY_RESULT": verify}, capture_output=True
        )
        assert (done.returncode == 0) is ok, verify


def test_the_old_report_jobs_and_manual_workflow_are_left_alone():
    assert DOC["jobs"]["report"]["uses"].startswith(
        "Living-Proof-Labs/verification-reports-action/"
    )
    assert set(DOC["jobs"]) == {"test", "report", "reports-site", "verify", "verification-gate"}
