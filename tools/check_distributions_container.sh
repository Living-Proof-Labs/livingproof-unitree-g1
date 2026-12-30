#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# One released development image supplies Python, uv and OSMesa to both proofs.
set -euo pipefail
[[ ! -v ACTIONS_ID_TOKEN_REQUEST_TOKEN && ! -v ACTIONS_ID_TOKEN_REQUEST_URL ]]
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
mode=${1:?Expected build or verify}
dist=${2:?Expected an absolute distribution directory}
version=${3:?Expected the exact distribution version}
[[ "$version" =~ ^[0-9]+(\.[0-9]+){2}(\.dev[0-9]+)?$ ]]
[[ "$dist" == /* && ( "$mode" == build || "$mode" == verify ) ]]
if [[ "$mode" == build ]]; then
  [[ ! -e "$dist" ]]
else
  [[ -d "$dist" && ! -L "$dist" && -n "$version" ]]
fi
image=ghcr.io/living-proof-labs/livingproof:7.0.0-development@sha256:81f8cf6bb5679f2c37397b71f76aae74ce5fa395da820727aa8a4f803927ce6b
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
scratch="$work/scratch"
metadata="$work/metadata"
mkdir -p "$scratch/home" "$scratch/tmp" "$scratch/asset-cache" "$metadata"
# Execute the unchanged released shared checker, with its official constraints.
base=https://raw.githubusercontent.com/Living-Proof-Labs/collaboration-guidelines/8fcc5d80015e27a71d4ee29740a8efc5fcddb09b/.github/actions/check-pypi-metadata
for file in check.mjs uploader-constraints.txt; do
  curl --fail --silent --show-error --location "$base/$file" -o "$metadata/$file"
done
(cd "$metadata" && sha256sum --check --strict <<'SUMS'
6b780b0be36530cdd994a3e992fee62a2693d70db294ef7a85953f7010c1c8a5  check.mjs
7826e7725285bd39fc9fb4f02bda56e0c6fb3abb227b71598248fbb4d932c755  uploader-constraints.txt
SUMS
)
mounts=(--mount "type=bind,src=$repo,dst=/source,readonly" --mount "type=bind,src=$scratch,dst=/scratch" --mount "type=bind,src=$metadata,dst=/metadata,readonly")
target=/scratch/dist
if [[ "$mode" == verify ]]; then
  mkdir "$scratch/originals"
  mounts+=(--mount "type=bind,src=$dist,dst=/scratch/originals,readonly")
  target=/scratch/originals
fi
# Optional standard development-image trust extension; never relax TLS.
if [[ -n "${DEV_EXTRA_CA:-}" ]]; then
  [[ -f "$DEV_EXTRA_CA" && ! -L "$DEV_EXTRA_CA" ]]
  mounts+=(--mount "type=bind,src=$DEV_EXTRA_CA,dst=/run/livingproof/extra-ca.crt,readonly")
fi
# The enclosing release/prepare jobs impose a 25 minute bound. No host credentials,
# socket, home, interpreter or package environment enters the container.
docker run --rm --init --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,mode=1777 "${mounts[@]}" \
  -e HOME=/scratch/home -e TMPDIR=/scratch/tmp -e UV_CACHE_DIR=/scratch/cache \
  -e UV_PROJECT_ENVIRONMENT=/scratch/unused -e UV_PYTHON_DOWNLOADS=never \
  -e LPL_G1_ASSET_CACHE=/scratch/asset-cache \
  -w /source "$image" bash -euc '
    python3 -c "import sys; assert sys.version_info[:2] == (3, 12)"
    python3 --version
    uv --version
    bash tools/check_distributions.sh "$@"
    export GITHUB_WORKSPACE=/scratch RUNNER_TEMP=/scratch/tmp METADATA_PACKAGES_DIR="$2"
    node /metadata/check.mjs
  ' g1-package-proof "$mode" "$target" "$version"
if [[ "$mode" == build ]]; then
  # Match the strict release assembly policy before reading container output.
  [[ -d "$scratch/dist" && ! -L "$scratch/dist" ]]
  wheel="livingproof_unitree_g1-$version-py3-none-any.whl"
  sdist="livingproof_unitree_g1-$version.tar.gz"
  shopt -s nullglob dotglob
  entries=("$scratch/dist"/*)
  [[ ${#entries[@]} == 3 ]]
  for asset in SHA256SUMS "$wheel" "$sdist"; do
    [[ -f "$scratch/dist/$asset" && ! -L "$scratch/dist/$asset" ]]
  done
  (cd "$scratch/dist" && sha256sum -- "$wheel" "$sdist") > "$metadata/host-SHA256SUMS"
  diff -u "$scratch/dist/SHA256SUMS" "$metadata/host-SHA256SUMS"
  mv -- "$scratch/dist" "$dist"
fi
