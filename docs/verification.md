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

`Robot verification gate` is the required check. It needs the `test` matrix and
`Verify the G1 robot`. Both run on pull requests, in the merge queue and on pushes
to `main`. The verify job records one closed-loop run of the registered `g1` robot
in MuJoCo through verify-action. A recorded verdict is the result; the gate fails
when the job does not record a run.

The recorded trial is set in `verifier/verifier.json`. It runs the `walk-hallway@0.2.0` scenario in `hallway-open` 0.2.0 (a copy under `verifier/catalog`) with the G1 stock configuration profile, commanded at 0.5 m/s for the scenario's 27 s limit. The scenario evaluator grades the run alongside Run Integrity, so the run has a scenario and a PASS or FAIL verdict. The profiles are this repository's own `robot.json` and `configurations/stock.json`. The package itself still does not select a world or a scenario for a user's run.

sim-mujoco 5.x does not ship the evidence runner the old Verification Reports Action
called. This repository no longer runs that pipeline or keeps `verifications/`
definitions. The earlier results stay available as history in the archived
[livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

The manual is published from the Release workflow. It does not wait for a report run.

This manual does not claim a passing robot grade or measured coverage, and does not copy
stale results. The source owns the robot and configuration contracts; the specs repository
owns the schemas. Independent review and live browser/deployment verification remain release
checks.
