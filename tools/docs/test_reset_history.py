# SPDX-License-Identifier: Apache-2.0
import io
import json
import unittest
import urllib.error

from reset_history import API_ROOT, REPOSITORY, NoRedirect, authorize, records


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
            "deployments/71/statuses?per_page=100": [self.status("03", "20")],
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


class PublicDeploymentReadTests(unittest.TestCase):
    resource = "deployments?environment=github-pages&per_page=100"

    @staticmethod
    def response(value, **headers):
        body = json.dumps(value).encode()
        reply = io.BytesIO(body)
        reply.status = 200
        reply.headers = {"Content-Length": str(len(body)), **headers}
        return reply

    def test_reads_public_official_pages_without_credentials(self):
        calls = []

        def read(request, timeout):
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(request.get_method(), "GET")
            calls.append(request.full_url)
            if len(calls) == 1:
                return self.response([{"id": n} for n in range(100)])
            return self.response([{"id": 100}])

        rows = records(self.resource, read)
        self.assertEqual(rows[-1], {"id": 100})
        self.assertEqual(
            calls, [f"{API_ROOT}{self.resource}&page={page}" for page in (1, 2)]
        )

    def test_public_permission_and_rate_limit_errors_have_no_fallback(self):
        for code in (403, 404, 429):
            with self.subTest(code=code):
                calls = []

                def refused(request, timeout):
                    calls.append(request.full_url)
                    raise urllib.error.HTTPError(request.full_url, code, "Denied", {}, None)

                with self.assertRaises(urllib.error.HTTPError):
                    records(self.resource, refused)
                self.assertEqual(len(calls), 1)

    def test_incomplete_or_malformed_pages_refuse(self):
        cases = (
            (self.response([{}], **{"Content-Length": "100"}), "Incomplete"),
            (
                self.response([{}], Link='<https://example.com/page/2>; rel="next"'),
                "Incomplete public",
            ),
            (self.response({"not": "a list"}), "Invalid public"),
        )
        for reply, error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    records(self.resource, lambda request, timeout: reply)

    def test_redirects_are_not_followed(self):
        self.assertIsNone(
            NoRedirect().redirect_request(None, None, 302, None, {}, "https://example.com/")
        )
