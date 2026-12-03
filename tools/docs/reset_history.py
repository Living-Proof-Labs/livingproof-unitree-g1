# SPDX-License-Identifier: Apache-2.0
"""Allow a locked manual replay to replace only its explicitly named live report baseline."""

import json
import os
import re
import urllib.request
from datetime import datetime

REPOSITORY = "Living-Proof-Labs/livingproof-unitree-g1"
SHA = re.compile(r"[a-f0-9]{40}")
RUN_ID = re.compile(r"[1-9][0-9]{0,19}")
TAG = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
LOG = re.compile(
    rf"https://github\.com/{re.escape(REPOSITORY)}/actions/runs/({RUN_ID.pattern})"
    rf"/job/({RUN_ID.pattern})"
)
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}/"
MAX_PAGES = 10
PAGE_SIZE = 100
MAX_RESPONSE = 1024 * 1024
MAX_TOTAL_REQUESTS = 150
DEPLOYMENT_LIST = "deployments?environment=github-pages&per_page=100"
STATUS_LIST = re.compile(r"deployments/[1-9][0-9]*/statuses\?per_page=100")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


GITHUB_API = urllib.request.build_opener(NoRedirect)


def records(resource, token, open_url):
    """Read only exact same-repository deployment inventory and status endpoints."""
    if not token or (resource != DEPLOYMENT_LIST and not STATUS_LIST.fullmatch(resource)):
        raise ValueError("Scoped token and exact deployment endpoint are required")
    result = []
    for page in range(1, MAX_PAGES + 1):
        request = urllib.request.Request(
            f"{API_ROOT}{resource}&page={page}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "unitree-g1-pages-history-reset",
            },
        )
        with open_url(request, timeout=10) as response:
            if response.status != 200:
                raise ValueError("GitHub Pages deployment metadata is unavailable")
            data = response.read(MAX_RESPONSE + 1)
            length = response.headers.get("Content-Length")
            link = response.headers.get("Link", "")
        if len(data) > MAX_RESPONSE or (length is not None and int(length) != len(data)):
            raise ValueError("Incomplete or oversized GitHub Pages deployment metadata")
        records_page = json.loads(data)
        if (
            not isinstance(records_page, list)
            or len(records_page) > PAGE_SIZE
            or any(not isinstance(item, dict) for item in records_page)
        ):
            raise ValueError("Invalid GitHub Pages deployment inventory")
        result.extend(records_page)
        if len(records_page) < PAGE_SIZE:
            if re.search(r';\s*rel="next"', link):
                raise ValueError("Incomplete GitHub Pages deployment page")
            return result
    raise ValueError("GitHub Pages deployment metadata exceeds pagination bound")


def authorized_records(token, open_url=GITHUB_API.open, limit=MAX_TOTAL_REQUESTS):
    """Share one request budget across the deployment inventory and its statuses."""
    count = 0

    def bounded_open(request, *, timeout):
        nonlocal count
        if count >= limit:
            raise ValueError("GitHub Pages deployment request budget exhausted")
        count += 1
        return open_url(request, timeout=timeout)

    def read(resource):
        return records(resource, token, bounded_open)

    return read


def latest_success(list_records):
    successes = []
    known_deployments = set()
    for deployment in list_records(DEPLOYMENT_LIST):
        deployment_id = deployment["id"]
        if (
            type(deployment_id) is not int
            or deployment_id < 1
            or deployment_id in known_deployments
        ):
            raise ValueError("Invalid or duplicated Pages deployment ID")
        known_deployments.add(deployment_id)
        if deployment["environment"] != "github-pages":
            raise ValueError("Unexpected Pages deployment environment")
        for status in list_records(f"deployments/{deployment_id}/statuses?per_page=100"):
            if status["state"] not in {
                "error",
                "failure",
                "inactive",
                "in_progress",
                "pending",
                "queued",
                "success",
                "waiting",
            }:
                raise ValueError("Unknown Pages deployment status")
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


def authorize(env, list_records):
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
        authorize(os.environ, authorized_records(os.environ.get("PAGES_READ_TOKEN")))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write("allowed=true\n")
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise SystemExit(f"Report history replacement refused: {error}") from error


if __name__ == "__main__":
    main()
