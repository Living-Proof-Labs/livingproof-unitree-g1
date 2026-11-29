# SPDX-License-Identifier: Apache-2.0
"""The job token reaches only the brand-lock step and only api.github.com (#149).

Verification follow-up to test_workflow_least_privilege.py and test_docs_brand_lock.py:
- GitHub expressions are case-insensitive and also take index syntax, so `${{ GitHub.Token }}`
  or `${{ github['token'] }}` in another step hands it the token without matching a
  case-sensitive `github.token` search. Every spelling counts here.
- github_get decides on the exact https://api.github.com/ prefix, so look-alike hosts, http,
  other GitHub hosts and raw.githubusercontent.com never get the header.
- Only a rate limit (remaining 0) is retried. Other 403s, 401 and 5xx raise on the first try.
"""

from __future__ import annotations

import email.message
import re
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_docs_brand_lock as brand  # noqa: E402
import test_workflow_least_privilege as lp  # noqa: E402

# Any expression that reads the job token or a secret, in any case, dot or index syntax.
TOKEN_READ = re.compile(
    r"\bgithub\s*(?:\.\s*token\b|\[\s*['\"]token['\"]\s*\])|\bsecrets\s*[.\[]|\bGH_TOKEN\b",
    re.I,
)
ALLOWED = "          GITHUB_TOKEN: ${{ github.token }}"


def token_reads(text: str) -> list[str]:
    """Lines (comments stripped) that read the job token or a secret."""
    return [line for line in lp._code(text).splitlines() if TOKEN_READ.search(line)]


def test_the_job_token_is_read_once_in_any_spelling():
    assert token_reads(lp.TEST.read_text(encoding="utf-8")) == [ALLOWED]


@pytest.mark.parametrize(
    "extra",
    [
        "${{ GitHub.Token }}",
        "${{ GITHUB.TOKEN }}",
        "${{ github['token'] }}",
        '${{ github["TOKEN"] }}',
        "${{ github . token }}",
        "${{ secrets['X'] }}",
        "${{ Secrets.X }}",
    ],
)
def test_another_spelling_in_another_step_is_caught(extra):
    text = lp.TEST.read_text(encoding="utf-8").replace(
        "          TEST_RESULT: ${{ needs.test.result }}\n",
        f"          TEST_RESULT: ${{{{ needs.test.result }}}}\n          T: {extra}\n",
    )
    assert f"T: {extra}" in text
    assert token_reads(text) != [ALLOWED]


@pytest.mark.parametrize(
    "url",
    [
        "https://api.github.com.evil.example/repos/x",
        "https://api.github.com@evil.example/repos/x",
        "https://evil.example/https://api.github.com/repos/x",
        "http://api.github.com/repos/x",
        "https://uploads.github.com/repos/x",
        "https://github.com/repos/x",
        brand.RAW,
    ],
)
def test_the_token_never_goes_off_the_api_host(url):
    opener = brand.FakeUrlopen(b"{}")
    brand.github_get(url, "fake-token", urlopen=opener)
    assert opener.requests[0].get_header("Authorization") is None


def test_the_network_check_only_calls_the_api_and_raw():
    seen, fake = [], brand.fake_github(brand.V920)

    def get(url):
        seen.append(url)
        return fake(url)

    assert brand.problems(brand.pin_for(*brand.V920), get) == []
    api = [u for u in seen if u.startswith("https://api.github.com/")]
    assert len(api) == 2 and len(seen) == 3
    assert seen[2].startswith(f"https://raw.githubusercontent.com/{brand.REPO}/")


def _error(code, **headers):
    msg = email.message.Message()
    for key, value in headers.items():
        msg[key.replace("_", "-")] = value
    return urllib.error.HTTPError(brand.RELEASE, code, "x", msg, None)


@pytest.mark.parametrize(
    "error",
    [
        _error(403),  # permission denied
        _error(403, x_ratelimit_remaining="5", retry_after="30"),  # secondary limit
        _error(403, retry_after="30"),
        _error(401),
        _error(500),
        _error(429, retry_after="30"),
    ],
    ids=["403", "403-remaining", "403-retry-after", "401", "500", "429-no-remaining"],
)
def test_only_a_rate_limit_is_retried(error):
    waits = []
    opener = brand.FakeUrlopen(error, b"{}")
    with pytest.raises(urllib.error.HTTPError):
        brand.github_get(brand.RELEASE, "fake-token", urlopen=opener, sleep=waits.append)
    assert len(opener.requests) == 1 and waits == []


def test_no_wait_is_longer_than_a_minute():
    now = 1_000_000
    for ahead in range(-120, 3700, 7):
        waits = []
        error = _error(403, x_ratelimit_remaining="0", x_ratelimit_reset=str(now + ahead))
        opener = brand.FakeUrlopen(error, error, error)
        with pytest.raises(AssertionError, match="rate-limited, resets at"):
            brand.github_get(
                brand.RELEASE, None, urlopen=opener, sleep=waits.append, now=lambda: now
            )
        assert len(opener.requests) <= brand.TRIES
        assert all(0 < w <= brand.LONGEST_WAIT for w in waits), (ahead, waits)
