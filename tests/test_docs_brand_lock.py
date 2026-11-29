# SPDX-License-Identifier: Apache-2.0
"""docs-brand.lock.json names a published release whose tag, commit and brand.css bytes all agree.

Proposed by Vera in the capability-verifier#72 review (guidelines bump checklist item 7). tools that
fetch brand.css by commit and check only its sha256 will accept a version-only update. This is the
Python equivalent of `lock.mjs --check` from collaboration-guidelines#68. Offline tests use a fake
GitHub; LIVINGPROOF_NETWORK=1 checks the real release (set GITHUB_TOKEN to avoid the anonymous rate
limit).
"""

from __future__ import annotations

import email.message
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest


def _root() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here, *here.parents):
        if (candidate / "docs-brand.lock.json").is_file():
            return candidate
    raise AssertionError("could not find docs-brand.lock.json")


ROOT = _root()
REPO = "Living-Proof-Labs/collaboration-guidelines"
PATH = "brand/docs/brand.css"
API = f"https://api.github.com/repos/{REPO}"
TRIES = 3
LONGEST_WAIT = 60  # seconds; a later reset fails at once rather than stall CI


def github_get(url, token, *, urlopen=None, sleep=time.sleep, now=time.time):
    """GET url, sending the token only to the GitHub API. A rate limit that resets within
    LONGEST_WAIT is retried (TRIES in all); otherwise it fails saying when the quota resets."""
    api = url.startswith("https://api.github.com/")
    headers = {"Authorization": f"Bearer {token}"} if token and api else {}
    for attempt in range(1, TRIES + 1):
        try:
            with (urlopen or urllib.request.urlopen)(
                urllib.request.Request(url, headers=headers), timeout=30
            ) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            limited = error.code in (403, 429) and error.headers.get("x-ratelimit-remaining") == "0"
            if not limited:
                raise
            reset = int(error.headers.get("x-ratelimit-reset", "0"))
            wait = max(reset - int(now()), 0) + 1
            if attempt == TRIES or wait > LONGEST_WAIT:
                at = datetime.fromtimestamp(reset, timezone.utc).strftime("%H:%M UTC")
                hint = "" if token else " (anonymous; set GITHUB_TOKEN)"
                raise AssertionError(
                    f"GitHub API rate-limited, resets at {at}{hint}: {url}"
                ) from error
            sleep(wait)


def lock():
    return json.loads((ROOT / "docs-brand.lock.json").read_text())


def problems(pin, get):
    found = []
    if sorted(pin) != ["commit", "path", "repository", "sha256", "version"]:
        return [f"expected the five lock fields, got {sorted(pin)}"]
    if pin["repository"] != REPO or pin["path"] != PATH:
        found.append("lock must name the collaboration-guidelines brand.css")
    if not re.fullmatch(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", pin["version"]):
        found.append(f"version {pin['version']} is not a full release tag")
    if not re.fullmatch(r"[0-9a-f]{40}", pin["commit"]) or not re.fullmatch(
        r"[0-9a-f]{64}", pin["sha256"]
    ):
        found.append("commit must be 40 and sha256 64 lowercase hex characters")
    if found:
        return found
    release = json.loads(get(f"{API}/releases/tags/{pin['version']}"))
    if (
        release.get("tag_name") != pin["version"]
        or release.get("draft")
        or release.get("prerelease")
    ):
        found.append(f"{pin['version']} is not a published stable release")
    commit = json.loads(get(f"{API}/commits/{pin['version']}"))["sha"]
    if commit != pin["commit"]:
        found.append(f"{pin['version']} is commit {commit}, lock says {pin['commit']}")
    digest = hashlib.sha256(
        get(f"https://raw.githubusercontent.com/{REPO}/{commit}/{PATH}")
    ).hexdigest()
    if digest != pin["sha256"]:
        found.append(
            f"brand.css at {pin['version']} has sha256 {digest}, lock says {pin['sha256']}"
        )
    return found


V740 = ("v7.4.0", "613e3d97bbb1f00836d88b25c380b9eafdcfb15a", b"/* brand v7.4.0 */")
V920 = ("v9.2.0", "8c8155ec9db30dbe19ce5c2a71cf10f3f71271b0", b"/* brand v9.2.0 */")


def fake_github(*releases, draft=()):
    pages = {}
    for tag, commit, css in releases:
        pages[f"{API}/releases/tags/{tag}"] = json.dumps(
            {"tag_name": tag, "draft": tag in draft, "prerelease": False}
        )
        pages[f"{API}/commits/{tag}"] = json.dumps({"sha": commit})
        pages[f"https://raw.githubusercontent.com/{REPO}/{commit}/{PATH}"] = css
    return lambda url: pages[url] if isinstance(pages[url], bytes) else pages[url].encode()


def pin_for(tag, commit, css):
    return {
        "repository": REPO,
        "version": tag,
        "commit": commit,
        "path": PATH,
        "sha256": hashlib.sha256(css).hexdigest(),
    }


def test_committed_lock_has_the_five_fields_and_spellings():
    pin = lock()
    assert sorted(pin) == ["commit", "path", "repository", "sha256", "version"]
    assert pin["repository"] == REPO and pin["path"] == PATH
    assert re.fullmatch(r"v\d+\.\d+\.\d+", pin["version"])
    assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"]) and re.fullmatch(
        r"[0-9a-f]{64}", pin["sha256"]
    )


def test_a_regenerated_lock_passes():
    assert problems(pin_for(*V920), fake_github(V740, V920)) == []


def test_a_version_only_update_is_refused():
    pin = pin_for(*V740) | {"version": "v9.2.0"}
    found = problems(pin, fake_github(V740, V920))
    assert any("is commit 8c8155e" in p for p in found), found
    assert any("brand.css at v9.2.0" in p for p in found), found


def test_a_draft_release_is_refused():
    found = problems(pin_for(*V920), fake_github(V920, draft={"v9.2.0"}))
    assert found == ["v9.2.0 is not a published stable release"]


def test_a_short_tag_is_refused_before_any_request():
    def offline(url):
        raise AssertionError(f"unexpected request {url}")

    assert problems(pin_for(*V920) | {"version": "v9.2"}, offline) == [
        "version v9.2 is not a full release tag"
    ]


@pytest.mark.skipif(not os.environ.get("LIVINGPROOF_NETWORK"), reason="set LIVINGPROOF_NETWORK=1")
def test_committed_lock_matches_the_real_release():
    token = os.environ.get("GITHUB_TOKEN")
    assert problems(lock(), lambda url: github_get(url, token)) == []


class FakeUrlopen:
    """Records each request; answers from a queue of bytes or HTTPErrors."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __call__(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


def rate_limited(url, reset, code=403):
    headers = email.message.Message()
    headers["x-ratelimit-remaining"] = "0"
    headers["x-ratelimit-reset"] = str(reset)
    return urllib.error.HTTPError(url, code, "rate limit exceeded", headers, None)


RELEASE = f"{API}/releases/tags/v9.2.0"
RAW = f"https://raw.githubusercontent.com/{REPO}/{V920[1]}/{PATH}"


def test_the_token_is_sent_to_the_github_api_when_set():
    opener = FakeUrlopen(b"{}")
    assert github_get(RELEASE, "fake-token", urlopen=opener) == b"{}"
    assert opener.requests[0].get_header("Authorization") == "Bearer fake-token"


def test_no_authorization_header_without_a_token_or_off_the_api():
    opener = FakeUrlopen(b"{}", b"{}", b"css")
    github_get(RELEASE, None, urlopen=opener)
    github_get(RELEASE, "", urlopen=opener)
    github_get(RAW, "fake-token", urlopen=opener)
    assert [r.get_header("Authorization") for r in opener.requests] == [None, None, None]


def test_the_network_check_reads_github_token(monkeypatch):
    seen = []

    def fake_urlopen(request, timeout):
        seen.append(request)
        return io.BytesIO(b"x")

    def fetch_both(pin, get):
        get(RELEASE)
        get(RAW)
        return []

    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sys.modules[__name__], "problems", fetch_both)
    test_committed_lock_matches_the_real_release()
    assert [r.get_header("Authorization") for r in seen] == ["Bearer fake-token", None]


def test_a_short_rate_limit_is_retried_after_its_reset():
    waits = []
    opener = FakeUrlopen(rate_limited(RELEASE, 1_000_030), b"{}")
    got = github_get(RELEASE, None, urlopen=opener, sleep=waits.append, now=lambda: 1_000_000)
    assert got == b"{}" and len(opener.requests) == 2
    assert waits == [31]


def test_a_long_rate_limit_fails_at_once_and_says_when_it_resets():
    waits = []
    opener = FakeUrlopen(rate_limited(RELEASE, 1_764_460_800))  # 2025-11-30 00:00 UTC
    with pytest.raises(AssertionError, match=r"rate-limited, resets at 00:00 UTC") as raised:
        github_get(RELEASE, None, urlopen=opener, sleep=waits.append, now=lambda: 1_764_459_000)
    assert "set GITHUB_TOKEN" in str(raised.value)
    assert waits == [] and len(opener.requests) == 1


def test_retries_are_bounded():
    waits = []
    reset = 1_000_010
    opener = FakeUrlopen(*(rate_limited(RELEASE, reset, code=429) for _ in range(3)))
    with pytest.raises(AssertionError, match="rate-limited"):
        github_get(RELEASE, "fake-token", urlopen=opener, sleep=waits.append, now=lambda: 1_000_000)
    assert len(opener.requests) == 3 and waits == [11, 11]


def test_other_http_errors_are_not_retried():
    error = urllib.error.HTTPError(RELEASE, 404, "Not Found", email.message.Message(), None)
    opener = FakeUrlopen(error)
    with pytest.raises(urllib.error.HTTPError):
        github_get(RELEASE, None, urlopen=opener, sleep=lambda s: None)
    assert len(opener.requests) == 1
