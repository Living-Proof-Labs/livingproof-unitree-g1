# SPDX-License-Identifier: Apache-2.0
import io
import json
import unittest
import urllib.error

from reset_history import (
    API_ROOT,
    MAX_TOTAL_REQUESTS,
    REPOSITORY,
    NoRedirect,
    authorize,
    authorized_records,
    latest_success,
    records,
)


class ResetHistoryTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "PROTECTED_REF": "true",
            "RELEASE_TAG": "v2.4.16",
            "RESET_HISTORY_FROM": "20/42",
            "GITHUB_SHA": "f" * 40,
        }
        self.responses = {
            "deployments?environment=github-pages&per_page=100": [
                {"id": 72, "environment": "github-pages", "sha": "a" * 40},
                {"id": 71, "environment": "github-pages", "sha": "b" * 40},
            ],
            "deployments/72/statuses?per_page=100": [self.status("04", "21", "failure")],
            "deployments/71/statuses?per_page=100": [
                self.status("03", "20"),
                self.status("02", "20", "in_progress"),
                self.status("02", "20", "queued"),
                self.status("02", "20", "waiting"),
            ],
        }

    @staticmethod
    def status(hour, run, state="success"):
        return {
            "state": state,
            "created_at": f"2026-12-02T{hour}:00:00Z",
            "log_url": f"https://github.com/{REPOSITORY}/actions/runs/{run}/job/42",
        }

    def test_only_live_success_matters_not_newer_failure(self):
        authorize(self.env, self.responses.__getitem__)

    def test_already_used_baseline_refused_after_new_success(self):
        self.responses["deployments/72/statuses?per_page=100"].append(self.status("05", "21"))
        with self.assertRaisesRegex(ValueError, "Live Pages changed"):
            authorize(self.env, self.responses.__getitem__)

    def test_same_run_different_deploy_job_refused(self):
        current = self.responses["deployments/71/statuses?per_page=100"][0]
        current["log_url"] = current["log_url"].replace("/job/42", "/job/43")
        with self.assertRaisesRegex(ValueError, "Live Pages changed"):
            authorize(self.env, self.responses.__getitem__)

    def test_candidate_already_deployed_even_with_current_baseline(self):
        self.env["GITHUB_SHA"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "already serves this release"):
            authorize(self.env, self.responses.__getitem__)

    def test_unknown_status_is_not_success_or_silently_discarded(self):
        self.responses["deployments/71/statuses?per_page=100"][-1]["state"] = "unrecognized"
        with self.assertRaisesRegex(ValueError, "Unknown Pages deployment status"):
            authorize(self.env, self.responses.__getitem__)

    def test_ambiguous_latest_success_refused(self):
        self.responses["deployments/72/statuses?per_page=100"].append(self.status("03", "21"))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            authorize(self.env, self.responses.__getitem__)

    def test_unbound_success_refused(self):
        self.responses["deployments/71/statuses?per_page=100"][0]["log_url"] = "https://example.com"
        with self.assertRaisesRegex(ValueError, "Actions identity"):
            authorize(self.env, self.responses.__getitem__)

    def test_no_implicit_reset_unprotected_branch_or_missing_tag(self):
        for key, value in (
            ("RESET_HISTORY_FROM", ""),
            ("GITHUB_EVENT_NAME", "workflow_run"),
            ("GITHUB_REF", "refs/heads/feature"),
            ("PROTECTED_REF", "false"),
            ("RELEASE_TAG", ""),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, "explicit protected main release replay"):
                    authorize({**self.env, key: value}, self.responses.__getitem__)


class ScopedDeploymentReadTests(unittest.TestCase):
    resource = "deployments?environment=github-pages&per_page=100"

    @staticmethod
    def response(value, **headers):
        body = json.dumps(value).encode()
        reply = io.BytesIO(body)
        reply.status = 200
        reply.headers = {"Content-Length": str(len(body)), **headers}
        return reply

    def test_reads_exact_official_pages_with_only_scoped_token(self):
        calls = []

        def read(request, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
            self.assertEqual(request.get_method(), "GET")
            calls.append(request.full_url)
            if len(calls) == 1:
                return self.response([{"id": n} for n in range(100)])
            return self.response([{"id": 100}])

        rows = records(self.resource, "test-token", read)
        self.assertEqual(rows[-1], {"id": 100})
        self.assertEqual(
            calls, [f"{API_ROOT}{self.resource}&page={page}" for page in (1, 2)]
        )

    def test_permission_and_rate_limit_errors_have_no_fallback(self):
        for code in (403, 404, 429):
            with self.subTest(code=code):
                calls = []

                def refused(request, timeout):
                    calls.append(request.full_url)
                    raise urllib.error.HTTPError(request.full_url, code, "Denied", {}, None)

                with self.assertRaises(urllib.error.HTTPError):
                    records(self.resource, "test-token", refused)
                self.assertEqual(len(calls), 1)

    def test_incomplete_or_malformed_pages_refuse(self):
        cases = (
            (self.response([{}], **{"Content-Length": "100"}), "Incomplete"),
            (
                self.response([{}], Link='<https://example.com/page/2>; rel="next"'),
                "Incomplete GitHub",
            ),
            (self.response({"not": "a list"}), "Invalid GitHub"),
        )
        for reply, error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    records(self.resource, "test-token", lambda request, timeout: reply)

    def test_redirects_are_not_followed(self):
        self.assertIsNone(
            NoRedirect().redirect_request(None, None, 302, None, {}, "https://example.com/")
        )


    def test_94_deployments_fit_one_authenticated_request_budget(self):
        calls = []

        def read(request, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
            calls.append(request.full_url)
            if request.full_url == f"{API_ROOT}{self.resource}&page=1":
                return self.response(
                    [
                        {"id": n, "environment": "github-pages", "sha": "a" * 40}
                        for n in range(1, 95)
                    ]
                )
            if request.full_url == f"{API_ROOT}deployments/94/statuses?per_page=100&page=1":
                return self.response([ResetHistoryTests.status("03", "20")])
            return self.response([])

        live = latest_success(authorized_records("test-token", read))
        self.assertEqual(live, ("20/42", "a" * 40))
        self.assertEqual(len(calls), 95)
        self.assertLess(len(calls), MAX_TOTAL_REQUESTS)

    def test_refuses_unscoped_calls_and_stops_at_the_total_request_bound(self):
        calls = []

        def read(request, timeout):
            calls.append(request.full_url)
            return self.response([])

        for route, token in ((self.resource, None), ("actions/runs", "test-token")):
            with self.subTest(route=route):
                with self.assertRaisesRegex(ValueError, "Scoped token and exact deployment"):
                    authorized_records(token, read)(route)
        self.assertEqual(calls, [])
        bounded = authorized_records("test-token", read, limit=2)
        bounded(self.resource)
        bounded("deployments/1/statuses?per_page=100")
        with self.assertRaisesRegex(ValueError, "request budget exhausted"):
            bounded("deployments/2/statuses?per_page=100")
        self.assertEqual(len(calls), 2)
