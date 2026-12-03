# SPDX-License-Identifier: Apache-2.0
"""Allow a locked manual replay to replace only its explicitly named live report baseline."""

import json
import os
import re
import subprocess
from datetime import datetime

REPOSITORY = "Living-Proof-Labs/livingproof-unitree-g1"
SHA = re.compile(r"[a-f0-9]{40}")
RUN_ID = re.compile(r"[1-9][0-9]{0,19}")
TAG = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
LOG = re.compile(
    rf"https://github\.com/{re.escape(REPOSITORY)}/actions/runs/({RUN_ID.pattern})"
    rf"/job/({RUN_ID.pattern})"
)


def records(resource):
    raw = subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", f"repos/{REPOSITORY}/{resource}"],
        text=True,
        timeout=30,
    )
    return [record for page in json.loads(raw) for record in page]


def latest_success(list_records):
    successes = []
    for deployment in list_records("deployments?environment=github-pages&per_page=100"):
        deployment_id = deployment["id"]
        if type(deployment_id) is not int or deployment_id < 1:
            raise ValueError("Invalid Pages deployment ID")
        if deployment["environment"] != "github-pages":
            raise ValueError("Unexpected Pages deployment environment")
        for status in list_records(f"deployments/{deployment_id}/statuses?per_page=100"):
            if status["state"] == "success":
                stamp = datetime.fromisoformat(status["created_at"].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    raise ValueError("Pages success timestamp has no timezone")
                successes.append((stamp, deployment, status))
    if not successes:
        raise ValueError("No successful Pages deployment to replace")
    latest = max(stamp for stamp, _, _ in successes)
    current = [(deployment, status) for stamp, deployment, status in successes if stamp == latest]
    if len(current) != 1:
        raise ValueError("Latest Pages deployment success is ambiguous")
    deployment, status = current[0]
    match = LOG.fullmatch(status.get("log_url") or "")
    source = deployment.get("sha") or ""
    if not match or not SHA.fullmatch(source):
        raise ValueError("Latest Pages success has no authenticated Actions identity")
    return f"{match[1]}/{match[2]}", source


def authorize(env, list_records=records):
    expected = env.get("RESET_HISTORY_FROM") or ""
    candidate = env.get("GITHUB_SHA") or ""
    if (
        env.get("GITHUB_REPOSITORY") != REPOSITORY
        or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or env.get("GITHUB_REF") != "refs/heads/main"
        or env.get("PROTECTED_REF") != "true"
        or not TAG.fullmatch(env.get("RELEASE_TAG") or "")
        or not re.fullmatch(rf"{RUN_ID.pattern}/{RUN_ID.pattern}", expected)
        or not SHA.fullmatch(candidate)
    ):
        raise ValueError("History replacement requires an explicit protected main release replay")
    live_run, live_source = latest_success(list_records)
    if live_run != expected or live_source == candidate:
        raise ValueError(
            "Live Pages changed or already serves this release; refusing history reset"
        )


def main():
    try:
        authorize(os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write("allowed=true\n")
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Report history replacement refused: {error}") from error


if __name__ == "__main__":
    main()
