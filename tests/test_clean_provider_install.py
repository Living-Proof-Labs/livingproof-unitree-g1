# SPDX-License-Identifier: Apache-2.0
"""A clean wheel install without livingproof-sim-mujoco still provides ``g1``.

Keel's done check for #204: build the wheel, install it where the simulator
package is absent, resolve ``g1``, load the declared model, and produce actuator
targets from representative sensor inputs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from lpl_g1 import ROOT


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, capture_output=True, text=True, **kwargs)


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build and install the wheel")
def test_clean_wheel_install_resolves_g1_without_the_simulator(tmp_path: Path):
    dist = tmp_path / "dist"
    _run(["uv", "build", "--wheel", "--out-dir", str(dist), str(ROOT)])
    (wheel,) = dist.glob("*.whl")
    env = tmp_path / "env"
    _run(["uv", "venv", "--python", "3.12", str(env)])
    python = env / "bin" / "python"
    _run(["uv", "pip", "install", "--python", str(python), "--no-deps", str(wheel)])
    _run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "livingproof-robot>=4.1.0",
            "numpy>=2.5.4",
            "onnxruntime>=1.31.1",
        ]
    )
    runtime = tmp_path / "runtime"
    _run([str(python), "-I", "-m", "lpl_g1.runtime", str(runtime)])
    cache = ROOT / ".cache"
    assert cache.is_dir(), "the session fixture must have fetched the pins"
    shutil.copytree(cache, runtime / ".cache")
    expected_scenarios = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((ROOT / "verifier" / "scenarios").glob("*.json"))
    }
    script = textwrap.dedent(
        """
        import importlib.metadata
        import json
        import math
        import sys
        from pathlib import Path

        names = {dist.metadata["Name"] for dist in importlib.metadata.distributions()}
        assert "livingproof-sim-mujoco" not in names, sorted(names)
        try:
            import livingproof_sim_mujoco
        except ImportError:
            pass
        else:
            raise SystemExit("livingproof-sim-mujoco imported")

        from livingproof_robot import load_robot, validate_scenario_configs

        scenario_configs = validate_scenario_configs("g1")
        robot = load_robot("g1")
        model = robot.model()
        path = Path(model.path)
        assert path.is_file(), path
        import hashlib
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == model.sha256
        sensors = {
            "sensors": {
                "local_linvel_pelvis": [0.0, 0.0, 0.0],
                "gyro_pelvis": [0.0, 0.0, 0.0],
                "orientation_pelvis": [1.0, 0.0, 0.0, 0.0],
            },
            "joints": {
                name: {"position": 0.0, "velocity": 0.0} for name in model.actuators
            },
        }
        targets = robot.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
        assert list(targets) == list(model.actuators)
        assert all(type(value) is float and math.isfinite(value) for value in targets.values())
        assert "livingproof_sim_mujoco" not in sys.modules
        print(
            json.dumps(
                {
                    "actuators": len(targets),
                    "sha256": model.sha256,
                    "scenarios": scenario_configs,
                }
            )
        )
        """
    )
    child_env = os.environ.copy()
    child_env.pop("MUJOCO_GL", None)
    child_env.pop("PYOPENGL_PLATFORM", None)
    child_env.pop("PYTHONPATH", None)
    child_env["LIVINGPROOF_UNITREE_G1_ROOT"] = str(runtime)
    done = subprocess.run(
        [str(python), "-I", "-c", script],
        capture_output=True,
        text=True,
        env=child_env,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout.splitlines()[-1])
    assert summary["actuators"] == 29
    assert summary["scenarios"] == expected_scenarios
