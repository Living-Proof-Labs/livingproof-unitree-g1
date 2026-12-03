# SPDX-License-Identifier: Apache-2.0
import unittest

from reset_history import REPOSITORY, authorize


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
