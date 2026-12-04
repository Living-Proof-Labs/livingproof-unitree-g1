# Verification and publishing

From the checkout, with Python 3.12, uv and Task 3.54.0 installed:

```sh
uv venv .venv-docs
uv pip sync --python .venv-docs/bin/python tools/docs/requirements.lock
.venv-docs/bin/python tools/docs/build.py
```

Open `artifacts/manual/html/index.html` through a local HTTP server. The build
checks local page/fragment destinations and shared branding. It generates Task
reference using native `task --list --json` and `task --summary`; it does not run
robot tasks. The environment needs network access for the pinned brand stylesheet.

The Repository manual workflow builds pull requests, retains the rendered manual
for 14 days, and deploys only main through GitHub Pages. A maintainer must configure
Pages to use GitHub Actions and permit deployment from main to `github-pages`.
Changing repository/security settings requires separate confirmation. This PR
neither changes settings nor proves that a site is live.

Expected publication: <https://docs.livingprooflabs.com/livingproof-unitree-g1/>.
Verify the actual deployment URL after merge, including README navigation, nested
pages, keyboard/mobile use, search, and the source SHA in `build.json`.

## Capability verification

Every change to this repository is checked by producing a report. The `report` job in
`.github/workflows/test.yml` runs the [Verification Reports Action](https://github.com/Living-Proof-Labs/verification-reports-action)
at an exact release, on pull requests, in the merge queue and on pushes to `main`. It runs
each definition under `verifications/` against the commit under test and uploads the reports
as the `verification-report` artifact. A pull request run keeps that artifact for review.

- `verifications/*.toml` and `verifications/*.lock.json` are the definitions and their locks.
  They were ported from the archived livingproof-verification with the same scenarios, worlds, plans and
  specs releases. The adapter never reads them. `evaluators.yml` declares the evaluators.
- `Robot verification gate` needs both the `test` matrix and the `report` job, so a change
  that can no longer produce a report fails the gate. A robot `FAIL` grade does not fail
  the gate: the report was written, and its grade says how the robot did.
- The calling job grants `contents: read` and `pull-requests: write`, because the Action's
  comment job declares the second. `comment` stays false, so nothing is ever posted.
- Renovate bumps the pinned Action release. The bump pull request runs `Test`, so the
  reports run again on the new release.
- The trial reads the digest of each configuration profile and the simulator pin recorded in
  a lock. After changing a profile in `configurations/`, `robot.json` or the simulator pin, run
  `uv run --locked python tools/verification/lock.py` after syncing the locked simulator, and commit the lock diff. The tests fail on a stale lock.
  The specs, world, verifier and reporter pins are edited by hand from a release tag.

A release publishes the reports section through the Repository manual workflow, from the
`verification-report` artifact of the `Test` run for the released commit, at
<https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/>. The page lists the latest result per scenario, with a history per scenario. History
carries over from the previous deployment, and the copied recordings are kept for seven days.

The earlier results were published from the livingproof-verification repository, which was
archived on 24 Nov 2026. They stay available as earlier history in the archived
[livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

This manual does not claim a passing robot grade or measured coverage, and does not copy
stale results. The source owns the robot and configuration contracts; the specs repository
owns the schemas. Independent review and live browser/deployment verification remain release
checks.
