#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Build once for publication, or verify existing archives without modifying them.
set -euo pipefail
shopt -s nullglob

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
mode=${1:?usage: check_distributions.sh build|verify ABSOLUTE_DIST [VERSION]}
dist=${2:?Expected an absolute distribution directory}
expected=${3:-}
[[ "$dist" == /* && ( "$mode" == build || "$mode" == verify ) ]]
cd "$repo"
if [[ "$mode" == build ]]; then
  mkdir -- "$dist"
  uv --no-config build --wheel --sdist --no-sources --no-python-downloads \
    --no-create-gitignore --out-dir "$dist"
else
  [[ -n "$expected" && -d "$dist" ]]
fi

wheels=("$dist"/livingproof_unitree_g1-*-py3-none-any.whl)
sdists=("$dist"/livingproof_unitree_g1-*.tar.gz)
shopt -s dotglob
entries=("$dist"/*)
shopt -u dotglob
[[ ${#entries[@]} == 2 && ${#wheels[@]} == 1 && ${#sdists[@]} == 1 ]]
[[ -f "${wheels[0]}" && ! -L "${wheels[0]}" && -f "${sdists[0]}" && ! -L "${sdists[0]}" ]]
version=${wheels[0]##*/livingproof_unitree_g1-}
version=${version%-py3-none-any.whl}
[[ "$version" =~ ^[0-9]+(\.[0-9]+){2}(\.dev[0-9]+)?$ ]]
[[ "${sdists[0]##*/}" == "livingproof_unitree_g1-$version.tar.gz" ]]
[[ -z "$expected" || "$version" == "$expected" ]]

tmp=$(mktemp -d)
tmp=$(cd "$tmp" && pwd -P)
trap 'rm -rf -- "$tmp"' EXIT
unset LIVINGPROOF_UNITREE_G1_ROOT PYTHONPATH
(
  cd "$dist"
  sha256sum -- "${wheels[0]##*/}" "${sdists[0]##*/}"
) > "$tmp/original-checksums"

# The first install checks a copied CI pin cache (when available), otherwise fetches
# the approved bytes. The second independently installs and rechecks that cache.
seed="$repo"
for archive in "${wheels[0]}" "${sdists[0]}"; do
  check=$(mktemp -d "$tmp/installed.XXXXXXXX")
  envdir="$check/env"
  runtime="$check/runtime"
  # Runtime dependencies from this repository's lock. No simulator, torch or CPU index.
  uv --no-config venv --python python3 "$envdir"
  UV_PROJECT_ENVIRONMENT="$envdir" uv --no-config sync --project "$repo" \
    --locked --no-dev --no-install-project
  uv --no-config pip install --no-deps --python "$envdir/bin/python" "$archive"
  uv --no-config pip check --python "$envdir/bin/python"
  (
    cd "$check"
    "$envdir/bin/python" -I -m lpl_g1.runtime "$runtime"
    LIVINGPROOF_UNITREE_G1_ROOT="$runtime" "$envdir/bin/python" -I - \
      "$repo" "$seed" "$runtime" "$version" "$mode" <<'PY'
import importlib.metadata as metadata
import json
import math
from pathlib import Path
from shutil import copytree
import sys

import lpl_g1
from lpl_g1 import pins

repo, seed, runtime = map(Path, sys.argv[1:4])
version, mode = sys.argv[4:]
assert metadata.version("livingproof-unitree-g1") == version
assert not Path(lpl_g1.__file__).resolve().is_relative_to(repo)
assert lpl_g1.ROOT == runtime
for name in ("livingproof-sim-mujoco", "mujoco", "torch", "imageio"):
    try:
        metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue
    raise SystemExit(f"{name} is installed")
assert all(
    (runtime / r).read_bytes() == (repo / r).read_bytes()
    for r in ("robot.json", "manifest.json", "runner.json", "pins.json")
)
groups = json.loads((runtime / "pins.json").read_text(encoding="utf-8"))["groups"].values()
for rel in {Path(*Path(group["dest"]).parts[:2]) for group in groups}:
    if (seed / rel).is_dir():
        copytree(seed / rel, runtime / rel, dirs_exist_ok=True)
verified = pins.fetch(runtime)
assert len(verified) == sum(len(group["files"]) for group in groups)
import livingproof_robot
from livingproof_robot import ControllableRobot, Robot, available_robots, load_robot

assert "g1" in available_robots()
g1 = load_robot("g1")
assert isinstance(g1, Robot) and isinstance(g1, ControllableRobot)
g1_model = g1.model()
assert Path(g1_model.path).is_file() and g1_model.sha256 == pins.sha256(Path(g1_model.path))
assert Path(g1_model.path).is_relative_to(runtime)
sensors = {
    "sensors": {
        "local_linvel_pelvis": [0.0, 0.0, 0.0],
        "gyro_pelvis": [0.0, 0.0, 0.0],
        "orientation_pelvis": [1.0, 0.0, 0.0, 0.0],
    },
    "joints": {name: {"position": 0.0, "velocity": 0.0} for name in g1_model.actuators},
}
targets = g1.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
assert list(targets) == list(g1_model.actuators)
assert len(targets) == 29
assert all(type(value) is float and math.isfinite(value) for value in targets.values())
print("Installed G1 resolved as load_robot('g1') and returned 29 finite actuator targets.")
expected_scenarios = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((repo / "verifier" / "scenarios").glob("*.json"))
}
matches = list(metadata.entry_points(group="livingproof.robot_scenarios", name="g1"))
assert len(matches) == 1, matches
scenario_dir = matches[0].load()()
scenario_configs = {
    entry.name[:-5]: json.loads(entry.read_text(encoding="utf-8"))
    for entry in sorted(scenario_dir.iterdir(), key=lambda item: item.name)
    if entry.name.endswith(".json")
}
assert scenario_configs == expected_scenarios
if hasattr(livingproof_robot, "validate_scenario_configs"):
    assert livingproof_robot.validate_scenario_configs("g1") == expected_scenarios
print(f"Validated {len(scenario_configs)} packaged G1 scenario configs.")
configurations = json.loads((runtime / "manifest.json").read_text())["configurations"]
assert {entry["name"] for entry in configurations} == {"stock", "playground"}
for entry in configurations:
    rel = entry["path"]
    assert (runtime / rel).read_bytes() == (repo / rel).read_bytes()
PY
  )
  # Only the pinned runtime bytes are reused; each archive gets its own fresh environment.
  rm -rf -- "$envdir"
  seed="$runtime"
done
(
  cd "$dist"
  sha256sum --check --strict "$tmp/original-checksums"
  if [[ "$mode" == build ]]; then
    cp "$tmp/original-checksums" SHA256SUMS
  fi
)
