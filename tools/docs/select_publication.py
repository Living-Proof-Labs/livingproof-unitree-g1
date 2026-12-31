# SPDX-License-Identifier: Apache-2.0
"""Select the immutable release this commit publishes, without publishing it."""

import json
import os
import re
import subprocess


def select(api, repository, commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected an exact protected commit")
    # A release that is not published yet is normal: Release completion wakes this workflow.
    releases = api(f"repos/{repository}/releases?per_page=20")
    for release in releases:
        tag = release.get("tag_name", "")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
            continue
        if (
            release.get("draft") is not False
            or release.get("prerelease") is not False
            or release.get("immutable") is not True
            or not release.get("published_at")
        ):
            continue
        resolved = api(f"repos/{repository}/commits/{tag}")
        if resolved["sha"] != commit:
            continue
        return tag
    return None


def select_test_run(api, repository, commit):
    """Return (run_id, artifact_attempt) for the latest passing push-to-main Test run."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected an exact protected commit")
    data = api(
        f"repos/{repository}/actions/workflows/test.yml/runs"
        f"?event=push&branch=main&head_sha={commit}&per_page=10"
    )
    runs = [
        run
        for run in data.get("workflow_runs", [])
        if run.get("event") == "push"
        and run.get("head_branch") == "main"
        and run.get("head_sha") == commit
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and isinstance(run.get("id"), int)
        and isinstance(run.get("run_attempt"), int)
    ]
    runs.sort(key=lambda r: (r["id"], r["run_attempt"]), reverse=True)
    for run in runs:
        run_id = run["id"]
        max_attempt = run["run_attempt"]
        pattern = re.compile(rf"g1-verify-results-{run_id}-([1-9][0-9]*)")
        artifacts = api(f"repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100")
        attempts = []
        for artifact in artifacts.get("artifacts", []):
            if artifact.get("expired") is True:
                continue
            match = pattern.fullmatch(artifact.get("name", ""))
            if not match:
                continue
            attempt = int(match.group(1))
            if attempt <= max_attempt:
                attempts.append(attempt)
        if attempts:
            return str(run_id), str(max(attempts))
    return None


def main():
    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", path], text=True))

    repository = os.environ["GITHUB_REPOSITORY"]
    commit = os.environ["GITHUB_SHA"]
    tag = select(api, repository, commit)
    if tag:
        test_run = select_test_run(api, repository, commit)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"tag={tag}\nversion={tag[1:]}\n")
            if test_run:
                run_id, run_attempt = test_run
                output.write(f"test_run_id={run_id}\ntest_run_attempt={run_attempt}\n")


if __name__ == "__main__":
    main()
