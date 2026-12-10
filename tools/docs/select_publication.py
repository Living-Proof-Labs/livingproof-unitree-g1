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


def main():
    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", path], text=True))

    tag = select(api, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"])
    if tag:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"tag={tag}\nversion={tag[1:]}\n")


if __name__ == "__main__":
    main()
