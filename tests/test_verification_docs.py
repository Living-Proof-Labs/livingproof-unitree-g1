# SPDX-License-Identifier: Apache-2.0
"""The manual says where the reports are now, and calls the archived project history.

README.md (line 10), docs/index.md (line 22) and docs/verification.md (Capability
verification) used to say reports come from livingproof-verification. That repository was
archived on 24 Nov 2026. Each page now links the reports this repository publishes and
names the archived reports as earlier history.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["README.md", "docs/index.md", "docs/verification.md"]
REPORTS = "https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/"
ARCHIVED = "https://docs.livingprooflabs.com/livingproof-verification/reports/index.html"
STALE = [
    "does not run a scenario or call the verifier workflow",
    "Capability reports are\npublished from",
    "pins a released tag of this repository and owns those integration pins",
    "Scenario and world pins live in",
]


def _text(page):
    return (ROOT / page).read_text(encoding="utf-8")


def _paragraphs(page):
    return [p for p in re.split(r"\n\s*\n", _text(page)) if p.strip()]


def test_every_page_links_the_reports_this_repository_publishes():
    for page in PAGES:
        assert REPORTS in _text(page), page


def test_every_page_names_the_archived_reports_as_earlier_history():
    for page in PAGES:
        paragraphs = [p for p in _paragraphs(page) if ARCHIVED in p]
        assert len(paragraphs) == 1, page
        assert re.search(r"\barchived\b", paragraphs[0]), page
        assert re.search(r"\bearlier\b", paragraphs[0]), page


def test_no_page_says_reports_come_from_livingproof_verification():
    for page in PAGES:
        for stale in STALE:
            assert stale not in _text(page), (page, stale)
        for paragraph in _paragraphs(page):
            if "livingproof-verification" in paragraph:
                assert re.search(r"\barchived\b", paragraph), (page, paragraph)


def test_verification_page_explains_the_gate_the_artifact_and_the_release():
    text = _text("docs/verification.md")
    for needle in (
        "verifications/",
        "Robot verification gate",
        "A robot `FAIL` grade does not fail",
        "verification-report",
        "tools/verification/lock.py",
        "Renovate",
    ):
        assert needle in text, needle


def test_nav_links_the_reports_section():
    config = yaml.safe_load((ROOT / "tools/docs/mkdocs.yml").read_text(encoding="utf-8"))
    assert {"Verification reports": REPORTS} in config["nav"]


def test_nothing_in_the_package_or_tasks_reads_the_definitions():
    paths = [
        *sorted((ROOT / "src").rglob("*.py")),
        ROOT / "Taskfile.yml",
        ROOT / "pyproject.toml",
        ROOT / "robot.json",
        ROOT / "manifest.json",
    ]
    for path in paths:
        assert "verifications" not in path.read_text(encoding="utf-8"), path
