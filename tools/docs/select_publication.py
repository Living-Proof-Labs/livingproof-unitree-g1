# SPDX-License-Identifier: Apache-2.0
"""Join independently completed reports and immutable release, without publishing."""

import json
import os
import re
import subprocess

from reports_section import choose_run


def select(api, repository, commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected an exact protected commit")
    # Pending/missing reports or release is normal: the other completion wakes us.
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
        runs = api(
            f"repos/{repository}/actions/workflows/reports.yml/runs?head_sha={commit}&event=push&branch=main&status=success&per_page=1"
        )
        if not runs.get("workflow_runs"):
            return None
        choose_run(api, repository, commit, str(runs["workflow_runs"][0]["id"]))
        return tag
    return None


def main():
    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", path], text=True))

    tag = select(api, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"])
    if tag:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"tag={tag}\nversion={tag[1:]}\n")


if __name__ == "__main__":
    main()
