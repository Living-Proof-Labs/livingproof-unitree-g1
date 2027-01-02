# livingproof-unitree-g1

**Start here: documentation** — [rendered manual](https://docs.livingprooflabs.com/livingproof-unitree-g1/) ([manual source](docs/index.md)).

Living Proof Labs robot package for the Unitree G1 humanoid, in the [robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs) format (`livingproof-robot-manifest/0.1`; robot contract schemas are validated from `livingproof-scenario-parameters>=6.0.0`). It pins an official model and two published, ready-made walking controllers, and registers the Playground controller as the `g1` robot for `livingproof_robot.load_robot("g1")`.

Living Proof Labs does not train controllers. A robot is checked only with a controller its maker or a maintained project has already published, run unchanged.

This package does not select a world or a scenario, and it does not import a simulator. Physics and world translation stay with the simulator that loads the robot by name. `Robot verification gate` requires the native test matrix and a recorded MuJoCo run of the registered `g1` robot. Release verification reports are published at [versioned reports](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/); earlier results remain in the archived [livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

## Files

- `robot.json`: robot profile (`livingproof-robot-profile/0.1`). Covers the model source pinned by commit and sha256, the dimensions (each `measured`, `published` or `chosen`), the offered configurations, and `simulators: [mujoco]`. Its measured dimensions still cite the historical `profile:measure` task. The file is unchanged so its published sha256 stays.
- `manifest.json`: robot manifest (`livingproof-robot-manifest/0.1`). It cites the profile, the configuration profiles and every pinned asset, and lists the scenarios this package declares support for. Its `adapter` field names `lpl_g1.robot:make_robot`. The package does not register a `[tool.livingproof]` adapter. It does not select a world or a scenario for a run.
- `configurations/<name>.json`: configuration profiles (`livingproof-configuration-profile/0.1`). `stock` is version 1.1.1 and `playground` is version 1.0.1. Each holds its controller artifact, gains, limits and locomotion heights. The provider runs `playground`. `stock` stays as a published record; the provider does not load its TorchScript policy.
- `pins.json`: every upstream model and controller file by repository, commit, bytes and sha256. `tools/fetch_assets.py` downloads them at build/test time into `.cache/` and verifies each one, and `hatch_build.py` bundles them into the sdist and wheel so runtime commands work offline. Nothing is vendored in Git. Robot contract schemas are validated during tests from the `livingproof-scenario-parameters>=6.0.0` dev dependency (Apache-2.0); `pins.json` no longer keeps a `robot-capability-specs` `specs` group.
- `runner.json`: runner settings that are not part of the spec, marked `chosen`: the sample rate and the stand length. There is no seed and no noise.
- `src/lpl_g1/`: the `g1` provider: model description, policy and offline asset verification/materialization. Importing it loads no simulator and performs no network access.
- `pyproject.toml` depends on `livingproof-robot`, numpy and onnxruntime. It does not depend on `livingproof-sim-mujoco`. It requires Python >=3.12.

| Configuration | Controller | Publisher | License |
|---|---|---|---|
| `stock` | unitree_rl_gym `deploy/pre_train/g1/motion.pt` @ 276801e (TorchScript LSTM), with gains from `deploy_real/configs/g1.yaml`. The provider does not load it | Unitree Robotics | BSD-3-Clause |
| `playground` (default) | mujoco_playground `g1_policy.onnx` @ 12ad7f3 (onnxruntime), with gains from the Playground G1 MJCF. This is the policy `load_robot("g1")` runs | Google DeepMind | Apache-2.0 |

The robot model is the Playground G1 MJCF (Apache-2.0) with menagerie `unitree_g1` meshes @ 1b86ece (BSD-3-Clause, © Unitree). The model description is the same for both configuration records. The provider reads `configurations/playground.json` only.

## The `g1` robot provider

The package registers `g1` under the `livingproof.robots` entry point, so `livingproof_robot.load_robot("g1")` returns a `lpl_g1.robot.G1Robot`. It is a `Robot` and a `ControllableRobot` ([livingproof-robot](https://github.com/Living-Proof-Labs/livingproof-robot) 1.3.0 or later, which needs Python 3.12), and it knows nothing about any simulator:

- `model()` describes the pinned Playground MJCF for a simulator to spawn: the file's path in the prepared runtime directory and its sha256, the base body `pelvis`, the `knees_bent` keyframe, the 29 actuator names, the control period 0.02 s and the model sensors the controller reads (`local_linvel_pelvis`, `gyro_pelvis` and `orientation_pelvis`, a `framequat` of the pelvis IMU from which the gravity vector is computed, plus five horizontal rangefinders on `torso_link`: `range_front`, `range_front_left`, `range_front_right`, `range_left`, and `range_right`). The model file exists offline after `python -m lpl_g1.runtime <new directory>`.
- `control(sensors, command)` runs the pinned `g1_policy.onnx` from plain numbers and returns position targets keyed by actuator name. `sensors` is the simulator's step observation: `sensors["sensors"][name]` is a list of floats and `sensors["joints"][name]` is `{"position", "velocity"}`. `command["velocity_command"]` is `[vx, vy, yaw rate]` and defaults to zero. Importing `lpl_g1.robot` loads no `mujoco`, `torch`, `livingproof_sim` or `livingproof_sim_mujoco`.
- `src/lpl_g1/policy.py` and `src/lpl_g1/pins.py` are the policy runner and offline pin verifier/materializer recovered from livingproof-sim-mujoco at `124a030` (HTTP downloading moved to build/test-time `tools/fetch_assets.py`); `src/lpl_g1/controller.py` configures the runner from `configurations/playground.json`. The provider does not import the simulator. Physics and world translation stay with the simulator.

**Stock is not what the provider runs.** The code that ran the TorchScript stock policy was the legacy adapter. That code is deleted. `configurations/stock.json` and the unitree_rl_gym pins stay, and `robot.json` still lists stock, so the published profile digest stays.

## Tasks

For a wheel or source-archive installation, prepare a **new**, writable directory for
the bundled profiles and checksum-verified assets. This runs offline with no network
access and does not write into the installed package or site-packages. Choose a path
without symlinks and use a fresh directory when changing releases.

```bash
unset LIVINGPROOF_UNITREE_G1_ROOT
python -m lpl_g1.runtime "$HOME/.cache/livingproof/g1-first-run"
export LIVINGPROOF_UNITREE_G1_ROOT="$HOME/.cache/livingproof/g1-first-run"
```

The `--fetch` flag is kept solely as a deprecated compatibility no-op and makes no
network calls.

Needs [uv](https://docs.astral.sh/uv/) and [Task](https://taskfile.dev). Tests that compile the described MJCF import MuJoCo; CI sets `MUJOCO_GL=osmesa`. From a source checkout, fetch and verify the build-time assets before running pytest:

```sh
uv sync
uv run python tools/fetch_assets.py
uv run pytest tests
uv run ruff check . && uv run ruff format --check .
task runtime
```

`task runtime` runs `python -m lpl_g1.runtime .cache/g1-runtime` offline from bundled assets.

GitHub Actions runs that asset fetch, pytest command, and ruff on `ubuntu-24.04` and `ubuntu-24.04-arm` for pull requests and pushes to `main`.

### Package publication and reports

The native `Test` matrix proves a standalone wheel and sdist through
`bash tools/check_distributions.sh build ABSOLUTE_NEW_DIRECTORY`. The protected
`Robot verification gate` requires that matrix and `Verify the G1 robot` on pull
requests, in the merge queue and on pushes to `main`. On main, that gate drives
the existing attempt-bound Release → relay → Trusted Publishing chain
independently of Pages. The manual is published from Release for that exact
protected commit.

The distribution check installs the locked runtime dependencies, without
`livingproof-sim-mujoco`, and checks that the installed provider returns 29
finite actuator targets. It does not present a registry installation as a Git
snapshot.

The receiver verifies the original wheel/sdist bytes, with isolated installs
and `pip check`, before upload. The recorded MuJoCo run uses the simulator
already in the shared livingproof image. That image is unchanged.
No old tag is published, and no manual upload is part of this path.
