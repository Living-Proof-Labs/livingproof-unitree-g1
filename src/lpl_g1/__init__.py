# SPDX-License-Identifier: Apache-2.0
"""Unitree G1 robot package for the livingproof simulators."""

import os
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parent
_BUNDLED_ROOT = _PACKAGE / "_runtime_data"
BUNDLED_ASSETS = _PACKAGE / "_assets"
RUNTIME_ROOT_ENV = "LIVINGPROOF_UNITREE_G1_ROOT"


def _runtime_root(bundle: Path, checkout: Path, configured: str | None) -> Path:
    """Keep source callers in their checkout; installed callers may relocate exact data."""
    if not bundle.is_dir():
        return checkout
    if configured is None:
        return bundle
    root = Path(configured).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise RuntimeError(f"{RUNTIME_ROOT_ENV} must name an absolute, prepared runtime directory")
    for asset in bundle.rglob("*"):
        if not asset.is_file():
            continue
        relative = asset.relative_to(bundle)
        candidate = root / relative
        if not candidate.is_file() or candidate.read_bytes() != asset.read_bytes():
            raise RuntimeError(
                f"{root}: {relative} does not match the installed G1 release. "
                f"Unset {RUNTIME_ROOT_ENV} and prepare a fresh path with python -m lpl_g1.runtime."
            )
    return root.resolve()


ROOT = _runtime_root(_BUNDLED_ROOT, _PACKAGE.parents[1], os.environ.get(RUNTIME_ROOT_ENV))
