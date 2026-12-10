# livingproof-unitree-g1

**Start here: documentation** — [manual source/preview](docs/index.md).
The deployment workflow is proposed; the live manual is not yet verified.

Living Proof Labs robot package for the Unitree G1 humanoid, in the [robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs) v2.3.0 format (`specs/robots/`). It pins an official model and two published, ready-made walking controllers, and exposes them through a MuJoCo adapter.

Living Proof Labs does not train controllers. A robot is checked only with a controller its maker or a maintained project has already published, run unchanged.

This package publishes the adapter and the configuration profiles. The adapter does not select a world or a scenario. The definitions in `verifications/` do, for CI only: every change is checked with the [Verification Reports Action](https://github.com/Living-Proof-Labs/verification-reports-action), and successful same-commit reports accompany the released manual at [Unitree G1's verification reports](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/). The earlier results are kept in the archived [livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

## Files

- `robot.json`: robot profile (`livingproof-robot-profile/0.1`). Covers the model source pinned by commit and sha256, the dimensions (each `measured`, `published` or `chosen`), the offered configurations, and `simulators: [mujoco]`.
- `manifest.json`: robot manifest (`livingproof-robot-manifest/0.1`). It cites the profile, the configuration profiles and every pinned asset, and lists the scenarios the adapter supports. It does not select a world or a scenario for a run.
- `configurations/<name>.json`: configuration profiles (`livingproof-configuration-profile/0.1`). `stock` is version 1.1.1 and `playground` is version 1.0.1. Each holds its controller artifact, gains, limits and locomotion heights. Tests check the gains and limits against the pinned upstream files.
- `pins.json`: every upstream file by repository, commit and sha256, including the robot, configuration and robot-manifest schemas at v2.3.0 (`57317e6`). The pytest session (`lpl_g1.pins.fetch`) downloads them into `.cache/` and verifies each one. Nothing is vendored.
- `runner.json`: runner settings that are not part of the spec, marked `chosen`: the sample rate and the stand length. A trial this adapter starts itself uses the configuration's nominal pose. There is no seed and no noise.
- `src/lpl_g1/`: the adapter, profile and schema validation, the robot scene, and the publisher reference check. Nothing here grades, and nothing here loads a world.
- `pyproject.toml` depends on `livingproof-sim-mujoco>=5.1.0,<6` and resolves the dev tag `v5.1.0`. The pin is a tag, not a branch. 5.x does not vendor worlds: the caller passes the world spec, and place sites use `realization.PLACE`. This package does not add a world. It requires Python >=3.12, which is what sim-mujoco 5.x requires.

| Configuration | Controller | Publisher | License |
|---|---|---|---|
| `stock` | unitree_rl_gym `deploy/pre_train/g1/motion.pt` @ 276801e (TorchScript LSTM, torch CPU), with gains from `deploy_real/configs/g1.yaml` | Unitree Robotics | BSD-3-Clause |
| `playground` (default) | mujoco_playground `g1_policy.onnx` @ 12ad7f3 (onnxruntime), with gains from the Playground G1 MJCF | Google DeepMind | Apache-2.0 |

The robot model is the Playground G1 MJCF (Apache-2.0) with menagerie `unitree_g1` meshes @ 1b86ece (BSD-3-Clause, © Unitree). The model is the same for both configurations; selecting a configuration is the toggle.

## Actuation

Both configurations use the same in-step PD. Every 0.002 s physics step runs `mj_step1`, writes `kp (q* - q) - kd dq` from the current state into motor actuators, then runs `mj_step2`. This is the fix from [unitree-foxglove-sdk](https://github.com/Living-Proof-Labs/unitree-foxglove-sdk) (`MotorFirmwareBridge`). With the Playground gains, a test shows it reproduces the MJCF `<position>` actuators to 1e-6. The closed loop lives in this package (`lpl_g1.closed_loop`).

## The `g1` robot provider

The package registers `g1` under the `livingproof.robots` entry point, so `livingproof_robot.load_robot("g1")` returns a `lpl_g1.robot.G1Robot`. It is a `Robot` and a `ControllableRobot` ([livingproof-robot](https://github.com/Living-Proof-Labs/livingproof-robot) 1.3.0 or later, which needs Python 3.12) for the `playground` configuration, and it knows nothing about any simulator:

- `model()` describes the pinned Playground MJCF for a simulator to spawn: the file's path in the prepared runtime directory and its `pins.json` sha256, the base body `pelvis`, the `knees_bent` keyframe, the 29 actuator names, the control period 0.02 s and the model sensors the policy reads (`local_linvel_pelvis`, `gyro_pelvis` and `orientation_pelvis`, a `framequat` of the pelvis IMU from which the gravity vector is computed). The model file exists after `python -m lpl_g1.runtime <new directory> --fetch`.
- `control(sensors, command)` runs the pinned `g1_policy.onnx` from plain numbers and returns position targets keyed by actuator name. `sensors` is the simulator's step observation: `sensors["sensors"][name]` is a list of floats and `sensors["joints"][name]` is `{"position", "velocity"}`. `command["velocity_command"]` is `[vx, vy, yaw rate]` and defaults to zero. Importing `lpl_g1.robot` loads no `mujoco`, `torch`, `livingproof_sim` or `livingproof_sim_mujoco`.
- `src/lpl_g1/policy.py` and `src/lpl_g1/pins.py` are the policy runner and the pin fetcher recovered from livingproof-sim-mujoco at `124a030`; `src/lpl_g1/controller.py` configures the runner from `configurations/playground.json`. The provider does not import the simulator. The adapter uses sim-mujoco 5 only to realize a world spec the caller passes.

## Tasks

For a wheel or source-archive installation, prepare a **new**, writable directory for
the bundled profiles and the checksum-verified upstream files. This does not
write into the installed package or site-packages. Choose a path without symlinks
and use a fresh directory when changing releases.

```bash
unset LIVINGPROOF_UNITREE_G1_ROOT
python -m lpl_g1.runtime "$HOME/.cache/livingproof/g1-first-run" --fetch
export LIVINGPROOF_UNITREE_G1_ROOT="$HOME/.cache/livingproof/g1-first-run"
```

Omit `--fetch` to copy the bundled data without network access. Before running a
controller, fetch the declared files with `python -m lpl_g1.runtime <directory> --fetch` if they have
not been fetched already. Installed tools that download pins or write reference
evidence require the prepared external root even when you specify another output.
The adapter remains `lpl_g1.adapter:ROBOT`.
Run source checkouts as before:

Needs [uv](https://docs.astral.sh/uv/), [Task](https://taskfile.dev) and OSMesa (`libosmesa6`).

```sh
uv sync && uv run pytest tests                           # uv sync + tests (the session fetches and verifies every pin)
uv run ruff check . && uv run ruff format --check .     # ruff
uv run pytest tests                                      # schemas, gains vs upstream, nominal pose, PD
task reference                                           # tick-by-tick match against the publishers' loops
task profile:measure                                     # width, length, mass for robot.json
```

The adapter entry point is `lpl_g1.adapter:ROBOT` (`[tool.livingproof] adapter`).

GitHub Actions runs that pytest command and ruff on `ubuntu-24.04` and `ubuntu-24.04-arm` for pull requests and pushes to `main`.

### Package publication and reports

The native `Test` matrix proves a standalone wheel and sdist through
`bash tools/check_distributions.sh build ABSOLUTE_NEW_DIRECTORY`. The protected
PR and merge-group `Robot verification gate` still requires native tests, real
reports and the report-site build. On main, the native gate drives the existing
attempt-bound Release → relay → Trusted Publishing chain independently of Pages.
Main reports run separately; manual publication waits for both the immutable
release and a successful report from that exact protected commit. Missing or
failed reports never become a successful Pages deployment.

The root Git simulator source and verification locks remain report-scoped and
unchanged. Installed package proof uses `tools/package-proof-requirements.txt`,
a hash-locked public CPU dependency closure, for both candidate and original
released archives. It does not present a registry installation as a Git snapshot.
This closure was exported from registry candidate #161's lock using pinned
`uv 0.13.8 export --frozen --no-dev --no-emit-project --no-header`; regeneration
requires review of the corresponding registry-only source lock. It is not used
by report generation and does not change the package's dependency metadata.

The receiver verifies the original wheel/sdist bytes, with isolated installs,
`pip check`, all pinned runtime assets and stock/Playground parity before upload.
Local hosts without OSMesa can explicitly select `MUJOCO_GL=egl` and
`PYOPENGL_PLATFORM=egl`; hosted native checks retain OSMesa on both architectures.
No old tag is published, and no manual upload is part of this path.
