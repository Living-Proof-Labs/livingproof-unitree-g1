# SPDX-License-Identifier: Apache-2.0
"""The release publishes the reports section inside the sealed manual."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_identity import seal, verify  # noqa: E402
from reports_section import add_reports, choose_run, place_thresholds  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MANUAL = yaml.load((ROOT / ".github/workflows/manual.yml").read_text(), Loader=yaml.BaseLoader)
TEST = yaml.load((ROOT / ".github/workflows/test.yml").read_text(), Loader=yaml.BaseLoader)
RELEASE = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
PUBLICATION = yaml.load(
    (ROOT / ".github/workflows/publish-manual.yml").read_text(), Loader=yaml.BaseLoader
)
BUILD = MANUAL["jobs"]["build"]
REPOSITORY = "Living-Proof-Labs/livingproof-unitree-g1"
COMMIT = "a" * 40
SITE = re.compile(r"^Living-Proof-Labs/verification-reports-action/site@([0-9a-f]{40})$")
RELEASE_ONLY = (
    "github.event_name != 'pull_request' && github.ref == 'refs/heads/main' "
    "&& inputs.release_tag != ''"
)


def good_run(**changes):
    run = {
        "id": 4242,
        "name": "Main verification reports",
        "path": ".github/workflows/reports.yml",
        "head_sha": COMMIT,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "repository": {"full_name": REPOSITORY},
        "head_repository": {"full_name": REPOSITORY},
    }
    run.update(changes)
    return run


def fake_api(run, listed=None):
    calls = []

    def api(path):
        calls.append(path)
        if "/runs?" in path:
            return {"workflow_runs": listed if listed is not None else [{"id": run["id"]}]}
        return run

    api.calls = calls
    return api


RUN_ENV = ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")


class ChooseRunTests(unittest.TestCase):
    def test_event_run_is_read_and_checked(self):
        api = fake_api(good_run())
        self.assertEqual(choose_run(api, REPOSITORY, COMMIT, "4242"), "4242")
        self.assertEqual(api.calls, [f"repos/{REPOSITORY}/actions/runs/4242"])

    def test_without_an_event_run_the_push_run_for_the_commit_is_looked_up(self):
        api = fake_api(good_run())
        self.assertEqual(choose_run(api, REPOSITORY, COMMIT, ""), "4242")
        self.assertEqual(
            api.calls,
            [
                f"repos/{REPOSITORY}/actions/workflows/reports.yml/runs"
                f"?head_sha={COMMIT}&event=push&branch=main&status=success&per_page=1",
                f"repos/{REPOSITORY}/actions/runs/4242",
            ],
        )

    def test_no_run_found_is_refused(self):
        with self.assertRaisesRegex(ValueError, "No successful Main verification reports run"):
            choose_run(fake_api(good_run(), listed=[]), REPOSITORY, COMMIT, "")

    def test_a_run_that_is_not_the_released_push_to_main_is_refused(self):
        wrong = {
            "name": "Release",
            "path": ".github/workflows/release.yml",
            "head_sha": "b" * 40,
            "head_branch": "feature",
            "event": "pull_request",
            "status": "in_progress",
            "conclusion": "failure",
            "repository": {"full_name": "someone/else"},
            "head_repository": {"full_name": "someone/fork"},
        }
        for key, value in wrong.items():
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "expected"):
                    choose_run(fake_api(good_run(**{key: value})), REPOSITORY, COMMIT, "4242")

    def test_a_missing_field_is_refused_not_ignored(self):
        for key in ("name", "path", "head_sha", "head_branch", "event", "status", "conclusion"):
            run = good_run()
            del run[key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "expected"):
                choose_run(fake_api(run), REPOSITORY, COMMIT, "4242")

    def test_the_event_run_must_be_a_plain_number(self):
        for bad in ("0", "01", "4242/../1", "4242?x=1", "abc", "-1", " 4242"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "run id"):
                choose_run(fake_api(good_run()), REPOSITORY, COMMIT, bad)

    def test_the_commit_must_be_a_full_sha(self):
        with self.assertRaisesRegex(ValueError, "commit"):
            choose_run(fake_api(good_run()), REPOSITORY, "main", "")


def reports_tree(parent):
    reports = parent / "reports-site" / "reports"
    (reports / "unitree-g1" / "stock" / "runs" / "1").mkdir(parents=True)
    (reports / "index.html").write_text("<!doctype html><title>Reports</title>")
    (reports / "site.json").write_text("{}")
    (reports / "unitree-g1" / "stock" / "runs" / "1" / "report.html").write_text("<p>run</p>")
    return reports


def sealed_html(parent):
    html = parent / "manual" / "html"
    html.mkdir(parents=True)
    (html / "index.html").write_text("<h1>manual</h1>")
    (html / "build.json").write_text(json.dumps({"kind": "release"}))
    return html


class AddReportsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.html = sealed_html(self.parent)

    def test_the_tree_is_copied_into_the_manual_under_reports(self):
        reports = reports_tree(self.parent)
        count = add_reports(self.html, reports, {"kind": "release"})
        self.assertEqual(count, 3)
        self.assertEqual(
            (self.html / "reports/unitree-g1/stock/runs/1/report.html").read_text(), "<p>run</p>"
        )
        self.assertTrue((self.html / "reports/index.html").is_file())

    def test_a_release_without_reports_is_refused(self):
        for reports in (None, self.parent / "absent"):
            with self.subTest(reports=reports), self.assertRaisesRegex(ValueError, "release"):
                add_reports(self.html, reports, {"kind": "release"})
        self.assertFalse((self.html / "reports").exists())

    def test_a_development_build_may_leave_the_reports_out(self):
        self.assertEqual(add_reports(self.html, None, {"kind": "development"}), 0)
        self.assertFalse((self.html / "reports").exists())

    def test_a_tree_without_its_index_or_marker_is_refused(self):
        for name in ("index.html", "site.json"):
            reports = reports_tree(self.parent)
            (reports / name).unlink()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                add_reports(self.html, reports, {"kind": "release"})
            self.assertFalse((self.html / "reports").exists())
            for path in sorted(reports.rglob("*"), reverse=True):
                path.unlink() if path.is_file() else path.rmdir()

    def test_a_symlink_in_the_tree_is_refused(self):
        reports = reports_tree(self.parent)
        os.symlink("/etc/passwd", reports / "link.html")
        with self.assertRaisesRegex(ValueError, "symlink"):
            add_reports(self.html, reports, {"kind": "release"})
        self.assertFalse((self.html / "reports").exists())

    def test_a_manual_page_cannot_be_overwritten(self):
        (self.html / "reports").mkdir()
        with self.assertRaisesRegex(ValueError, "already"):
            add_reports(self.html, reports_tree(self.parent), {"kind": "release"})

    def test_the_seal_covers_the_reports(self):
        # The seal compares its identity with the run that verifies it. A CI run sets both.
        env = {k: v for k, v in os.environ.items() if k not in RUN_ENV}
        patched = mock.patch.dict(os.environ, env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        add_reports(self.html, reports_tree(self.parent), {"kind": "release"})
        seal(self.html, {"kind": "release"})
        verify(self.html)
        recorded = json.loads((self.html.parent / "seal.json").read_text())["files"]
        self.assertIn("reports/unitree-g1/stock/runs/1/report.html", recorded)
        (self.html / "reports/unitree-g1/stock/runs/1/report.html").write_text("<p>edited</p>")
        with self.assertRaisesRegex(ValueError, "differ from tested seal"):
            verify(self.html)

    def test_build_adds_the_reports_after_the_page_checks_and_before_the_seal(self):
        source = (ROOT / "tools/docs/build.py").read_text()
        self.assertEqual(source.count("add_reports("), 1)
        self.assertLess(source.index("check_brand(html"), source.index("add_reports("))
        self.assertLess(source.index("add_reports("), source.index("seal(html, release)"))
        self.assertIn('os.environ.get("REPORTS_DIR")', source)


# Test run 46185182030: the reports section failed on one run with "media/thresholds.json
# is cited by the evaluator results but is not in the run folder". One evaluator
# route cites the thresholds under media/, and the Action's collect step writes them at the
# run folder's root, where the other route cites them.
THRESHOLDS = b'{"limits": {"time_limit": 27.0}}\n'


def run_folder(parent, uri, thresholds=THRESHOLDS, cited=None):
    run = parent / "first" / "stock"
    run.mkdir(parents=True)
    if thresholds is not None:
        (run / "thresholds.json").write_bytes(thresholds)
    digest = cited or hashlib.sha256(THRESHOLDS).hexdigest()
    cites = [
        {"role": "manifest", "uri": "manifest.json", "sha256": "0" * 64},
        {"role": "thresholds", "uri": uri, "sha256": digest},
    ]
    (run / "report.json").write_text(json.dumps({"groups": [{"evaluator": {"files": cites}}]}))
    return run


class PlaceThresholdsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.parent = Path(self.dir.name)

    def test_the_media_citation_is_met_with_the_checked_file(self):
        run = run_folder(self.parent, "media/thresholds.json")
        self.assertEqual(place_thresholds(self.parent), [run / "media/thresholds.json"])
        self.assertEqual((run / "media/thresholds.json").read_bytes(), THRESHOLDS)
        self.assertEqual((run / "thresholds.json").read_bytes(), THRESHOLDS)

    def test_a_root_citation_changes_nothing(self):
        run = run_folder(self.parent, "thresholds.json")
        self.assertEqual(place_thresholds(self.parent), [])
        self.assertFalse((run / "media").exists())

    def test_a_file_that_is_not_the_cited_bytes_is_refused(self):
        run = run_folder(self.parent, "media/thresholds.json", cited="f" * 64)
        with self.assertRaisesRegex(ValueError, "does not match"):
            place_thresholds(self.parent)
        self.assertFalse((run / "media").exists())

    def test_a_missing_file_is_refused(self):
        run_folder(self.parent, "media/thresholds.json", thresholds=None)
        with self.assertRaisesRegex(ValueError, "has no thresholds.json"):
            place_thresholds(self.parent)

    def test_a_cited_file_that_is_already_there_is_left_alone(self):
        run = run_folder(self.parent, "media/thresholds.json")
        (run / "media").mkdir()
        (run / "media/thresholds.json").write_bytes(b"other")
        self.assertEqual(place_thresholds(self.parent), [])
        self.assertEqual((run / "media/thresholds.json").read_bytes(), b"other")

    def test_a_citation_that_leaves_the_run_folder_is_ignored(self):
        run = run_folder(self.parent, "../thresholds.json")
        self.assertEqual(place_thresholds(self.parent), [])
        self.assertFalse((run.parent / "thresholds.json").exists())

    def test_both_site_steps_place_the_thresholds_just_before_building(self):
        for name, steps, command in [
            ("manual", BUILD["steps"], "python"),
            ("test", TEST["jobs"]["reports-site"]["steps"], "python3"),
        ]:
            with self.subTest(name):
                index = next(i for i, s in enumerate(steps) if "site@" in s.get("uses", ""))
                placed = steps[index - 1]
                self.assertEqual(
                    placed["run"],
                    f"{command} tools/docs/reports_section.py place-thresholds "
                    "artifacts/verification-report",
                )
                self.assertEqual(
                    placed["name"], "Place the thresholds the report cites under media"
                )
                self.assertEqual(placed.get("if"), steps[index].get("if"))


class WorkflowTests(unittest.TestCase):
    def step(self, name):
        return next(s for s in BUILD["steps"] if s.get("name") == name)

    def names(self):
        return [s.get("name", s.get("uses", "")) for s in BUILD["steps"]]

    def test_build_has_only_the_three_required_read_scopes(self):
        self.assertEqual(MANUAL["permissions"], {"contents": "read"})
        self.assertEqual(
            BUILD["permissions"],
            {"contents": "read", "actions": "read", "deployments": "read"},
        )
        self.assertEqual(
            PUBLICATION["jobs"]["deploy"]["permissions"],
            {
                "contents": "read",
                "actions": "read",
                "deployments": "read",
                "pages": "write",
                "id-token": "write",
            },
        )
        self.assertEqual(
            MANUAL["jobs"]["deploy"]["permissions"],
            {"contents": "read", "pages": "write", "id-token": "write"},
        )

    def test_the_report_steps_run_for_a_release_only_and_in_order(self):
        steps = [
            self.step("Choose the Main verification reports run that wrote the reports"),
            self.step("Download the verification report"),
            self.step("Build the reports section"),
        ]
        for step in steps:
            self.assertEqual(step["if"], RELEASE_ONLY)
        order = [BUILD["steps"].index(s) for s in steps]
        build = BUILD["steps"].index(self.step("Build and check manual"))
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], build)

    def test_the_run_is_chosen_by_a_checked_script_not_an_expression(self):
        choose = self.step("Choose the Main verification reports run that wrote the reports")
        self.assertEqual(choose["id"], "report-run")
        self.assertEqual(choose["run"], "python tools/docs/reports_section.py select-run")
        self.assertEqual(
            choose["env"],
            {
                "GITHUB_TOKEN": "${{ github.token }}",
                "RELEASE_COMMIT": "${{ github.sha }}",
            },
        )

    def test_the_artifact_comes_from_that_run_only(self):
        download = self.step("Download the verification report")
        self.assertRegex(download["uses"], r"^actions/download-artifact@[0-9a-f]{40}$")
        self.assertEqual(
            download["with"],
            {
                "name": "verification-report",
                "path": "artifacts/verification-report",
                "run-id": "${{ steps.report-run.outputs.id }}",
                "github-token": "${{ github.token }}",
            },
        )

    def test_the_site_step_keeps_history_and_lands_outside_the_wiped_manual_directory(self):
        site = self.step("Build the reports section")
        self.assertEqual(site["id"], "reports")
        self.assertRegex(site["uses"], SITE.pattern)
        self.assertNotIn(site["with"].get("restore-history"), ("false", "'false'"))
        self.assertEqual(site["with"]["runs-dir"], "artifacts/verification-report")
        self.assertEqual(site["with"]["evaluators"], "evaluators.yml")
        self.assertEqual(
            site["with"]["site-url"], "https://docs.livingprooflabs.com/livingproof-unitree-g1/"
        )
        out = site["with"]["output-dir"]
        self.assertEqual(out, "artifacts/reports-site/reports")
        self.assertFalse(out.startswith("artifacts/manual"))
        build = self.step("Build and check manual")
        self.assertEqual(build["env"]["REPORTS_DIR"], "${{ steps.reports.outputs.reports-dir }}")

    def test_the_manual_build_uses_the_docs_venv_after_the_reports_action(self):
        # The reports site action prepends its own isolated venv (no PyYAML) to
        # GITHUB_PATH. A bare `python tools/docs/build.py` after that step then
        # fails with ModuleNotFoundError: No module named 'yaml' on a release.
        # Match booster-t1: install the lock into .cache/docs-venv and put that
        # venv first on PATH in the same step as build.py.
        install = self.step("Install docs dependencies")
        self.assertIn("python -m venv .cache/docs-venv", install["run"])
        self.assertIn(
            ".cache/docs-venv/bin/pip install -r tools/docs/requirements.lock",
            install["run"],
        )
        names = self.names()
        self.assertLess(
            names.index("Install docs dependencies"), names.index("Build the reports section")
        )
        self.assertLess(
            names.index("Build the reports section"), names.index("Build and check manual")
        )
        build = self.step("Build and check manual")
        self.assertIn('export PATH="$PWD/.cache/docs-venv/bin:$PATH"', build["run"])
        self.assertIn("python tools/docs/build.py", build["run"])
        self.assertLess(
            build["run"].index(".cache/docs-venv/bin"),
            build["run"].index("python tools/docs/build.py"),
        )

    def test_manual_and_test_workflow_use_the_same_action_release(self):
        site = self.step("Build the reports section")
        report = TEST["jobs"]["report"]["uses"]
        pin = report.rsplit("@", 1)[1]
        self.assertEqual(site["uses"].rsplit("@", 1)[1], pin)
        text = (ROOT / ".github/workflows/manual.yml").read_text()
        self.assertRegex(text, rf"site@{pin} # v\d+\.\d+\.\d+\n")


if __name__ == "__main__":
    unittest.main()
