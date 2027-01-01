# SPDX-License-Identifier: Apache-2.0
"""The `verify` job records a G1 run in MuJoCo through verify-action (#202, #208).

The job runs verify-action with the registered ``g1`` robot and the ``mujoco`` simulator,
pinned by full SHA, uploads the results folder and gates on a recorded run, not on its
verdict. The trial names a world document and a duration, so the robot and the simulator
step together. It never needs more than ``contents: read`` and ``actions: read``, never
uses a mock robot or simulator or the archived action, and has no report step.
"""

import ast
import json
import os
import re
import shlex
import subprocess
from pathlib import Path

import yaml
from livingproof_scenario_parameters import evaluate, read_inputs, resolve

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
    wheel_step = _step("Build the G1 wheel")
    step = _step("Add the G1 robot to the pinned")
    assert STEPS.index(wheel_step) < STEPS.index(step)
    assert '"$RUNNER_TEMP/g1-wheel"' in wheel_step["run"]
    assert "sha256sum *.whl > SHA256SUMS" in wheel_step["run"]
    assert step.get("id") == "image"
    uses = step["uses"]
    assert re.fullmatch(
        r"Living-Proof-Labs/livingproof/\.github/actions/system-test@[0-9a-f]{40}", uses
    )
    uses_match = re.search(rf"uses: {re.escape(uses)} # (v\d+\.\d+\.\d+)$", TEXT, re.MULTILINE)
    assert uses_match
    with_ = step["with"]
    assert with_["step"] == "prepare-image"
    base = with_["base-image"]
    base_match = re.fullmatch(
        r"ghcr\.io/living-proof-labs/livingproof:(\d+\.\d+\.\d+)@sha256:[0-9a-f]{64}", base
    )
    assert base_match
    assert with_["wheel-dir"] == "${{ runner.temp }}/g1-wheel"
    assert "container" not in JOB  # verify-action cannot start in a container job
    assert "Dockerfile" not in TEXT
    assert "docker build" not in TEXT

    dev_image = DOC["jobs"]["test"]["container"]["image"]
    dev_match = re.fullmatch(
        r"ghcr\.io/living-proof-labs/livingproof:(\d+\.\d+\.\d+)-development@sha256:[0-9a-f]{64}",
        dev_image,
    )
    assert dev_match
    assert f"v{base_match.group(1)}" == uses_match.group(1)
    assert dev_match.group(1) == base_match.group(1)


def test_the_image_build_creates_the_model_directory_inside_the_image():
    """Overlay step sets LIVINGPROOF_UNITREE_G1_ROOT and prepares writable .cache/g1-model."""
    with_ = _step("Add the G1 robot to the pinned")["with"]
    assert "LIVINGPROOF_UNITREE_G1_ROOT=/opt/livingproof-g1" in with_["env"].splitlines()
    assert "/opt/livingproof-g1/.cache/g1-model" in with_["writable-dirs"].split()


def test_the_job_refreshes_the_prepared_runtime_from_the_installed_wheel():
    """The base image's prepared runtime is the previous release.

    After the wheel install, the post-install step copies that wheel's bundled
    ``_runtime_data`` and materializes ``_assets`` offline over ``/opt/livingproof-g1``.
    Importing ``lpl_g1`` fails while ``LIVINGPROOF_UNITREE_G1_ROOT`` still names the
    stale tree, so the copy unsets it.
    """
    with_ = _step("Add the G1 robot to the pinned")["with"]
    env_entries = dict(entry.split("=", 1) for entry in with_["env"].splitlines() if entry.strip())
    post_install = with_["post-install"]
    tokens = shlex.split(post_install)
    assert tokens[:5] == ["env", "-u", "LIVINGPROOF_UNITREE_G1_ROOT", "python", "-c"]
    assert len(tokens) == 7
    script, dest = tokens[5], tokens[6]
    assert dest == env_entries["LIVINGPROOF_UNITREE_G1_ROOT"] == "/opt/livingproof-g1"
    ast.parse(script)
    assert "_runtime_data" in script
    assert "BUNDLED_ASSETS" in script
    assert "pins.validate_bundled_assets" in script
    assert "pins.materialize" in script
    assert "shutil.copyfile" in script
    assert "rm " not in post_install


def test_the_image_command_comes_from_the_pinned_shim_before_verify_action_runs():
    image_step = _step("Add the G1 robot to the pinned")
    shim = _step("Put the image command first on PATH")
    assert re.fullmatch(
        r"Living-Proof-Labs/livingproof/\.github/actions/system-test@[0-9a-f]{40}", shim["uses"]
    )
    image_comments = re.findall(
        rf"uses: {re.escape(image_step['uses'])} # (v\d+\.\d+\.\d+)$", TEXT, re.MULTILINE
    )
    shim_comments = re.findall(
        rf"uses: {re.escape(shim['uses'])} # (v\d+\.\d+\.\d+)$", TEXT, re.MULTILINE
    )
    assert image_comments and shim_comments
    assert set(image_comments) == set(shim_comments)
    assert shim["uses"] == image_step["uses"]
    assert shim["with"]["step"] == "setup-shim"
    assert shim["with"]["image"] == "${{ steps.image.outputs.image }}"
    assert STEPS.index(image_step) < STEPS.index(shim) < STEPS.index(_verify_step())


def test_renovate_tracks_overlay_base_image_alongside_container_and_action():
    """Renovate must extract with.base-image so it updates in lockstep with -development."""
    renovate = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    assert "custom.regex" in renovate["enabledManagers"]
    base = _step("Add the G1 robot to the pinned")["with"]["base-image"]
    expected_version, expected_digest = base.split(":", 1)[1].split("@", 1)

    matched = []
    for manager in renovate.get("customManagers", []):
        file_patterns = [re.compile(p.strip("/")) for p in manager.get("managerFilePatterns", [])]
        if not any(p.search(".github/workflows/test.yml") for p in file_patterns):
            continue
        for pattern in manager.get("matchStrings", []):
            py_pattern = pattern.replace("(?<", "(?P<")
            for m in re.finditer(py_pattern, TEXT):
                matched.append((manager, m.groupdict()))

    assert len(matched) == 1
    manager, groups = matched[0]
    assert manager["depNameTemplate"] == "ghcr.io/living-proof-labs/livingproof"
    assert manager["datasourceTemplate"] == "docker"
    assert groups["currentValue"] == expected_version
    assert groups["currentDigest"] == expected_digest


def test_the_robot_is_g1_and_nothing_is_mocked():
    with_ = _verify_step()["with"]
    assert with_["robot"] == "g1"
    assert with_["sim"] == "mujoco"
    assert "mock" not in json.dumps(JOB).lower().replace("--no-deps", "")


def test_removing_sim_mujoco_fails_this_guard():
    """The job passes the registered mujoco simulator. An absent or other sim fails."""
    assert _verify_step()["with"]["sim"] == "mujoco"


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
    assert config["format"] == "livingproof-verifier-config/2.0.0"
    assert "evidence_manifest" not in config["trial"]
    for evaluator in config["evaluators"]:
        descriptor = json.loads((config_path.parent / evaluator["descriptor"]).read_text("utf-8"))
        assert descriptor["format"].startswith("livingproof-evaluator-implementation/")
    # One definition to start with: the stock one. The world document is required below.
    assert config["trial"]["name"] == "unitree-g1-stock-mujoco-hallway"


def test_removing_the_world_document_fails_this_guard():
    """The trial points at a world document in this repo's verifier config.

    ``{id, version}`` alone is not a document. Removing the document, or the file it
    names, fails. The id is the world the document declares.
    """
    config_path = ROOT / _verify_step()["with"]["config"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    world = config["trial"]["world"]
    document = world["document"]
    assert document and not Path(document).is_absolute() and ".." not in Path(document).parts
    path = config_path.parent / document
    assert path.is_file(), path
    spec = json.loads(path.read_text(encoding="utf-8"))
    assert spec["id"] == "hallway-open"
    assert isinstance(spec.get("content_version"), str) and spec["content_version"]
    assert isinstance(spec.get("geometry"), list) and spec["geometry"]
    if "id" in world:
        assert world["id"] == spec["id"]
    if "version" in world:
        assert world["version"] == spec["content_version"]


def test_removing_the_trial_duration_fails_this_guard():
    """A duration makes verifier 11.6 run the robot and the simulator in one loop.

    Removing it leaves the open loop, which records the simulator's probe.
    """
    config_path = ROOT / _verify_step()["with"]["config"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    duration = config["trial"]["duration_s"]
    assert type(duration) in (int, float) and duration > 0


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


def test_the_old_report_jobs_are_not_in_the_test_workflow():
    assert "report" not in DOC["jobs"]
    assert "reports-site" not in DOC["jobs"]
    assert set(DOC["jobs"]) == {"test", "verify", "verification-gate"}


def test_the_trial_names_a_scenario_that_resolves_against_its_world_and_profiles():
    """The scenario the trial names resolves from this trial's own world and profiles.

    The spec is the copy under the config's specs_root, which the scenario evaluator grades
    from. Its limits read the world, the robot profile and the configuration profile this
    config points at, so the trial's duration and command are the scenario's time limit and
    speed. Dropping the scenario, naming another world version, or pointing at a missing
    profile fails.
    """
    config_path = ROOT / _verify_step()["with"]["config"]
    base = config_path.parent
    trial = json.loads(config_path.read_text(encoding="utf-8"))["trial"]
    name, revision = trial["scenario"].split("@")
    catalog = base / trial["specs_root"] / "specs" / "scenarios" / name / "parameters.json"
    spec = json.loads(catalog.read_text(encoding="utf-8"))
    assert (spec["scenario"]["id"], spec["scenario"]["revision"]) == (name, revision)
    world = json.loads((base / trial["world"]["document"]).read_text(encoding="utf-8"))
    assert (world["id"], world["content_version"]) == (
        spec["world"]["id"],
        spec["world"]["content_version"],
    )
    documents = {
        "world": world,
        "robot": json.loads((base / trial["robot_profile"]).read_text(encoding="utf-8")),
        "configuration": json.loads(
            (base / trial["configuration_profile"]).read_text(encoding="utf-8")
        ),
    }
    resolved = resolve(spec, read_inputs(spec, documents))
    assert trial["duration_s"] == resolved["limits"]["time_limit"]
    speed = evaluate({"parameter": "command_speed"}, spec, resolved["inputs"])
    assert trial["command"] == {"velocity_command": [speed, 0, 0]}


def test_renovate_tracks_versioned_report_images():
    """Renovate must extract report-action image pins in manual.yml and manual-previews.yml."""
    renovate = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    targets = {
        ".github/workflows/manual.yml": 3,
        ".github/workflows/manual-previews.yml": 1,
    }
    for rel_path, expected_count in targets.items():
        text = (ROOT / rel_path).read_text(encoding="utf-8")
        assert "reporter-version:" not in text
        assert "results-version:" not in text
        workflow = yaml.safe_load(text)
        expected_refs = [
            step["with"]["image"]
            for job in workflow["jobs"].values()
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("Living-Proof-Labs/report-action@")
        ]
        assert len(expected_refs) == expected_count
        matched = []
        for manager in renovate.get("customManagers", []):
            file_patterns = [
                re.compile(p.strip("/")) for p in manager.get("managerFilePatterns", [])
            ]
            if not any(p.fullmatch(rel_path) for p in file_patterns):
                continue
            for pattern in manager.get("matchStrings", []):
                py_pattern = pattern.replace("(?<", "(?P<")
                for m in re.finditer(py_pattern, text):
                    matched.append((manager, m.groupdict()))
        assert len(matched) == expected_count
        for (manager, groups), ref in zip(matched, expected_refs, strict=True):
            assert manager["depNameTemplate"] == "ghcr.io/living-proof-labs/livingproof"
            assert manager["datasourceTemplate"] == "docker"
            assert manager["versioningTemplate"] == "semver"
            expected_version, expected_digest = ref.split(":", 1)[1].split("@", 1)
            assert groups["currentValue"] == expected_version
            assert groups["currentDigest"] == expected_digest
            dev_text = text.replace(f"{expected_version}@", f"{expected_version}-development@")
            py_pattern = manager["matchStrings"][0].replace("(?<", "(?P<")
            assert not re.search(py_pattern, dev_text)
