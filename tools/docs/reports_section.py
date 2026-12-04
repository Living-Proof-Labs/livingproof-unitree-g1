# SPDX-License-Identifier: Apache-2.0
"""Choose the Main verification reports run a release publishes reports from, and add them to the sealed manual.

    python tools/docs/reports_section.py select-run
    python tools/docs/reports_section.py place-thresholds artifacts/verification-report

A release publishes Unitree G1's reports at <site>/reports/. They come from the
`verification-report` artifact of the `Main verification reports` run for the released commit, never from a
run chosen by an operator input. `choose_run` refuses anything but the successful push to
main of this repository for that exact commit. `add_reports` copies the section the site step
built into the rendered manual after the page checks and before the served bytes are sealed,
so the seal covers every published report.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import urllib.request

WORKFLOW_PATH = ".github/workflows/reports.yml"
COMMIT = re.compile(r"[0-9a-f]{40}")
RUN_ID = re.compile(r"[1-9][0-9]*")
REQUIRED = ("index.html", "site.json")


def _expect(what, found, expected):
    if found != expected:
        raise ValueError(
            f"Main verification reports run {what}: expected {expected!r}, found {found!r}"
        )


def _check_run(run, repository, commit):
    _expect("name", run.get("name"), "Main verification reports")
    _expect("path", (run.get("path") or "").split("@")[0], WORKFLOW_PATH)
    _expect("head_sha", run.get("head_sha"), commit)
    _expect("repository", (run.get("repository") or {}).get("full_name"), repository)
    _expect("head repository", (run.get("head_repository") or {}).get("full_name"), repository)
    _expect("event", run.get("event"), "push")
    _expect("head_branch", run.get("head_branch"), "main")
    _expect("status", run.get("status"), "completed")
    _expect("conclusion", run.get("conclusion"), "success")


def choose_run(api, repository, commit, event_run=""):
    """The id of the Main verification reports run whose report artifact this release publishes."""
    if not COMMIT.fullmatch(commit):
        raise ValueError(f"The released commit must be a full SHA, found {commit!r}")
    if event_run:
        if not RUN_ID.fullmatch(event_run):
            raise ValueError(f"The event run id must be a plain number, found {event_run!r}")
        run_id = event_run
    else:
        listed = api(
            f"repos/{repository}/actions/workflows/reports.yml/runs"
            f"?head_sha={commit}&event=push&branch=main&status=success&per_page=1"
        )
        runs = listed.get("workflow_runs") or []
        if not runs:
            raise ValueError(
                f"No successful Main verification reports run for {commit} on main in {repository}. "
                "The release publishes the reports that run wrote."
            )
        run_id = str(runs[0]["id"])
    run = api(f"repos/{repository}/actions/runs/{run_id}")
    _check_run(run, repository, commit)
    return run_id


def add_reports(html, reports, release):
    """Copy the built reports section to html/reports. Returns the number of files copied."""
    html = Path(html)
    if reports is None or not Path(reports).is_dir():
        if release.get("kind") == "release":
            raise ValueError("A release publishes the reports section, and none was built")
        return 0
    reports = Path(reports)
    for name in REQUIRED:
        if not (reports / name).is_file():
            raise ValueError(f"The reports section has no {name}")
    if any(path.is_symlink() for path in reports.rglob("*")):
        raise ValueError("The reports section must not contain a symlink")
    target = html / "reports"
    if target.exists():
        raise ValueError("The manual already has a reports path")
    shutil.copytree(reports, target, symlinks=False)
    return sum(1 for path in target.rglob("*") if path.is_file())


def _api(token):
    def call(path):
        request = urllib.request.Request(
            f"https://api.github.com/{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return call


def _cited(node):
    """Every thresholds citation in a report: its uri and the digest it names."""
    if isinstance(node, dict):
        if node.get("role") == "thresholds" and isinstance(node.get("uri"), str):
            yield node["uri"], node.get("sha256")
        for value in node.values():
            yield from _cited(value)
    elif isinstance(node, list):
        for value in node:
            yield from _cited(value)


def place_thresholds(runs):
    """Put the thresholds a report cites under media/ where the cited path expects them.

    One evaluator route cites `media/thresholds.json`. The Action's collect step writes the
    file at the run folder root, where the other route cites it, and the reporter's site
    command refuses a citation it cannot find. The root file is copied
    only when its bytes are the cited digest. Nothing else is moved, an existing file is
    left alone, and a citation that leaves the run folder is ignored.
    """
    placed = []
    for report in sorted(Path(runs).glob("*/*/report.json")):
        folder = report.parent
        for uri, digest in sorted(set(_cited(json.loads(report.read_text())))):
            parts = Path(uri).parts
            if uri == "thresholds.json" or len(parts) != 2 or parts[0] != "media":
                continue
            if parts[1] != "thresholds.json":
                continue
            target = folder / uri
            if target.exists():
                continue
            source = folder / "thresholds.json"
            if not source.is_file():
                raise ValueError(f"{folder}: cites {uri} but has no thresholds.json")
            if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                raise ValueError(f"{folder}: thresholds.json does not match the digest of {uri}")
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)
            placed.append(target)
    return placed


def main(argv):
    if len(argv) == 2 and argv[0] == "place-thresholds":
        try:
            for target in place_thresholds(argv[1]):
                print(f"Placed {target}")
        except ValueError as error:
            raise SystemExit(str(error)) from None
        return
    if argv != ["select-run"]:
        raise SystemExit("usage: reports_section.py select-run | place-thresholds RUNS_DIR")
    env = os.environ
    try:
        run_id = choose_run(
            _api(env["GITHUB_TOKEN"]),
            env["GITHUB_REPOSITORY"],
            env["RELEASE_COMMIT"],
            env.get("EVENT_RUN", ""),
        )
    except ValueError as error:
        raise SystemExit(str(error)) from None
    with open(env["GITHUB_OUTPUT"], "a") as output:
        output.write(f"id={run_id}\n")
    print(f"Publishing the reports of Main verification reports run {run_id}")


if __name__ == "__main__":
    main(sys.argv[1:])
