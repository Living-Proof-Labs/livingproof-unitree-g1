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

The recorded trial is set in `verifier/verifier.json`. It names a scenario and its world (copies under `verifier/catalog`), and uses this repository's own `robot.json` and configuration profile, at 0.5 m/s for the scenario's 27 s limit. The scenario evaluator grades the run alongside Run Integrity, so the run has a scenario and a PASS or FAIL verdict. Only CI reads that config; the package itself still does not select a world or a scenario.

sim-mujoco 5.x does not ship the evidence runner the old Verification Reports Action
called. This repository no longer runs that pipeline or keeps `verifications/`
definitions. The earlier results stay available as history in the archived
[livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

The manual is published from the Release workflow. It does not wait for a report run.

This manual does not claim a passing robot grade or measured coverage, and does not copy
stale results. The source owns the robot and configuration contracts; the specs repository
owns the schemas. Independent review and live browser/deployment verification remain release
checks.

## Versioned reports

Each release with an available `g1-verify-results` artifact publishes the
tested G1 verification run at
[Reports by version](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/),
with stable per-version links (while retained) at
`/livingproof-unitree-g1/reports/<version>/index.html#run=<uuid>` alongside the
rolling scenario overlay at `/livingproof-unitree-g1/scenarios/`. Earlier
versions are carried forward from the live site using the default retention
limit of 10 unprotected versions and the 950 MB site size guard. Pull request
preview deployments, default-branch scenario overlay refreshes, and manual
replays without a `Test` run ID/attempt preserve the published versioned
reports directory without altering release report links.

First versioned release report:
[v5.7.0](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/5.7.0/index.html)
(published by [Publish released manual run 52977585411](https://github.com/Living-Proof-Labs/livingproof-unitree-g1/actions/runs/52977585411)
from [Release run 52977281922](https://github.com/Living-Proof-Labs/livingproof-unitree-g1/actions/runs/52977281922)
and [Test run 52976885101](https://github.com/Living-Proof-Labs/livingproof-unitree-g1/actions/runs/52976885101)).
