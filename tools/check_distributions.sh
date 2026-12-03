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
  # A release from the old Git-based dependency graph can still ship on GitHub but
  # is not eligible for the future PyPI receiver.
  python3 -I - <<'PY'
import tomllib
from pathlib import Path
packages = tomllib.loads(Path("uv.lock").read_text())["package"]
sim, = (p for p in packages if p["name"] == "livingproof-sim-mujoco")
assert sim["source"] == {"registry": "https://pypi.org/simple"}, sim["source"]
torch = [p["source"] for p in packages if p["name"] == "torch"]
assert torch and all(p == {"registry": "https://download.pytorch.org/whl/cpu"} for p in torch)
PY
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
export MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa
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
  UV_PROJECT_ENVIRONMENT="$envdir" uv sync --locked --no-dev --no-install-project
  uv --no-config pip install --no-deps --python "$envdir/bin/python" "$archive"
  uv --no-config pip check --python "$envdir/bin/python"
  (
    cd "$check"
    "$envdir/bin/python" -I -m lpl_g1.runtime "$runtime"
    LIVINGPROOF_UNITREE_G1_ROOT="$runtime" "$envdir/bin/python" -I - \
      "$repo" "$seed" "$runtime" "$version" "$mode" <<'PY'
import importlib.metadata as metadata
import json
from pathlib import Path
from shutil import copytree
import sys

import lpl_g1
from lpl_g1.adapter import ROBOT
from lpl_g1.reference import run
from livingproof_sim_mujoco import pins

repo, seed, runtime = map(Path, sys.argv[1:4])
version, mode = sys.argv[4:]
assert metadata.version("livingproof-unitree-g1") == version
assert not Path(lpl_g1.__file__).resolve().is_relative_to(repo)
assert lpl_g1.ROOT == ROBOT.root == runtime
if sys.platform == "linux":
    assert metadata.version("torch").endswith("+cpu")
if mode == "verify":
    assert metadata.distribution("livingproof-sim-mujoco").read_text("direct_url.json") is None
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
assert ROBOT.robot()["id"] == "unitree-g1"
configurations = json.loads((runtime / "manifest.json").read_text())["configurations"]
assert {entry["name"] for entry in configurations} == {"stock", "playground"}
for entry in configurations:
    name = entry["name"]
    rel = entry["path"]
    assert (runtime / rel).read_bytes() == (repo / rel).read_bytes()
    result = run(name, (0.5, 0.0, 0.0), 100)
    assert result["passed"], result
    assert result["configuration_sha256"] == entry["sha256"]
    print(f"Installed {name} controller matched its first policy tick and 100-tick reference.")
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
