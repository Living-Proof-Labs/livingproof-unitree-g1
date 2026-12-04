# livingproof-unitree-g1

**Start here: documentation** — [manual source/preview](docs/index.md).
The deployment workflow is proposed; the live manual is not yet verified.

Living Proof Labs robot package for the Unitree G1 humanoid, in the [robot-capability-specs](https://github.com/Living-Proof-Labs/robot-capability-specs) v2.3.0 format (`specs/robots/`). It pins an official model and two published, ready-made walking controllers, and exposes them through a MuJoCo adapter.

Living Proof Labs does not train controllers. A robot is checked only with a controller its maker or a maintained project has already published, run unchanged.

This package publishes the adapter and the configuration profiles. The adapter does not select a world or a scenario. The definitions in `verifications/` do, for CI only: every change is checked with the [Verification Reports Action](https://github.com/Living-Proof-Labs/verification-reports-action), and each release publishes [Unitree G1's verification reports](https://docs.livingprooflabs.com/livingproof-unitree-g1/reports/). The earlier results are kept in the archived [livingproof-verification reports](https://docs.livingprooflabs.com/livingproof-verification/reports/index.html).

## Files

- `robot.json`: robot profile (`livingproof-robot-profile/0.1`). Covers the model source pinned by commit and sha256, the dimensions (each `measured`, `published` or `chosen`), the offered configurations, and `simulators: [mujoco]`.
- `manifest.json`: robot manifest (`livingproof-robot-manifest/0.1`). It cites the profile, the configuration profiles and every pinned asset, and lists the scenarios the adapter supports. It does not select a world or a scenario for a run.
- `configurations/<name>.json`: configuration profiles (`livingproof-configuration-profile/0.1`). `stock` is version 1.1.1 and `playground` is version 1.0.1. Each holds its controller artifact, gains, limits and locomotion heights. Tests check the gains and limits against the pinned upstream files.
- `pins.json`: every upstream file by repository, commit and sha256, including the robot, configuration and robot-manifest schemas at v2.3.0 (`57317e6`). The pytest session (`livingproof_sim_mujoco.pins.fetch`) downloads them into `.cache/` and verifies each one. Nothing is vendored.
- `runner.json`: runner settings that are not part of the spec, marked `chosen`: the sample rate and the stand length. A trial this adapter starts itself uses the configuration's nominal pose. There is no seed and no noise.
- `src/lpl_g1/`: the adapter, profile and schema validation, the robot scene, and the publisher reference check. Nothing here grades, and nothing here loads a world.
- `pyproject.toml` pins `livingproof-sim-mujoco` at tag `v3.0.4`. The adapter tests import that release. The pin is a tag, not a branch. v3 owns the world, and its `evidence` and `walk stand` commands take `--lock`. This package calls neither and does not add a world.

| Configuration | Controller | Publisher | License |
|---|---|---|---|
| `stock` | unitree_rl_gym `deploy/pre_train/g1/motion.pt` @ 276801e (TorchScript LSTM, torch CPU), with gains from `deploy_real/configs/g1.yaml` | Unitree Robotics | BSD-3-Clause |
| `playground` (default) | mujoco_playground `g1_policy.onnx` @ 12ad7f3 (onnxruntime), with gains from the Playground G1 MJCF | Google DeepMind | Apache-2.0 |

The robot model is the Playground G1 MJCF (Apache-2.0) with menagerie `unitree_g1` meshes @ 1b86ece (BSD-3-Clause, © Unitree). The model is the same for both configurations; selecting a configuration is the toggle.

## Actuation

Both configurations use the same in-step PD. Every 0.002 s physics step runs `mj_step1`, writes `kp (q* - q) - kd dq` from the current state into motor actuators, then runs `mj_step2`. This is the fix from [unitree-foxglove-sdk](https://github.com/Living-Proof-Labs/unitree-foxglove-sdk) (`MotorFirmwareBridge`). With the Playground gains, a test shows it reproduces the MJCF `<position>` actuators to 1e-6. The runner is `OnnxPolicy` in livingproof-sim-mujoco.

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
controller, fetch the declared files with `livingproof_sim_mujoco.pins.fetch` if they have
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
