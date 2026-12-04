# SPDX-License-Identifier: Apache-2.0
"""Prepare the installed Unitree G1 release in a new, writable directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import site
import stat
import sysconfig

from lpl_g1 import ROOT, RUNTIME_ROOT_ENV, _BUNDLED_ROOT, _PACKAGE, _runtime_root


def _writable_destination(destination: Path, *, file: bool = False) -> Path:
    root = destination.expanduser()
    if not root.is_absolute():
        root = Path.cwd() / root
    if ".." in root.parts:
        raise ValueError("The runtime destination cannot contain '..' components")

    installed = {
        _PACKAGE.resolve(),
        _BUNDLED_ROOT.resolve(),
        Path(sysconfig.get_path("purelib")).resolve(),
        Path(sysconfig.get_path("platlib")).resolve(),
        Path(site.getusersitepackages()).resolve(),
    }
    if any(root.is_relative_to(directory) for directory in installed):
        raise ValueError(
            "The runtime destination must be outside the installed package and site-packages"
        )

    # Do not resolve the requested path: that would conceal symlink components.
    for part in (*reversed(root.parents), root):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if file and part == root:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"Unsafe output file {part}: expected an unaliased regular file")
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError(
                f"Unsafe runtime destination component {part}: expected a real directory"
            )
    return root


def require_writable_runtime() -> Path:
    """Return the checkout, or require the exact prepared external root for a write."""
    if not _BUNDLED_ROOT.is_dir():
        return ROOT
    configured = os.environ.get(RUNTIME_ROOT_ENV)
    if not configured or ROOT == _BUNDLED_ROOT:
        raise RuntimeError(
            f"This command writes data. Prepare a new external root with python -m lpl_g1.runtime "
            f"and set {RUNTIME_ROOT_ENV} before running it."
        )
    root = _writable_destination(Path(configured))
    if root != ROOT:
        raise RuntimeError(f"{RUNTIME_ROOT_ENV} changed; start the command with its prepared root")
    for asset in _BUNDLED_ROOT.rglob("*"):
        if asset.is_file():
            _writable_destination(root / asset.relative_to(_BUNDLED_ROOT), file=True)
    return _runtime_root(_BUNDLED_ROOT, ROOT, str(root))


def writable_output(destination: Path) -> Path:
    """Preserve explicit checkout paths; installed tools must not overwrite into site-packages."""
    require_writable_runtime()
    if not _BUNDLED_ROOT.is_dir():
        return destination
    return _writable_destination(destination, file=True)


def prepare(destination: Path, *, fetch: bool = False) -> Path:
    """Copy first-party inputs; network access is explicit and verifies the pinned bytes."""
    if not _BUNDLED_ROOT.is_dir():
        raise RuntimeError("This command requires a G1 wheel or source-archive installation")
    root = _writable_destination(destination)
    root.mkdir(parents=True, exist_ok=False)
    for asset in _BUNDLED_ROOT.rglob("*"):
        if asset.is_file():
            path = root / asset.relative_to(_BUNDLED_ROOT)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset, path)
    if fetch:
        from livingproof_sim_mujoco.pins import fetch as fetch_pins

        fetch_pins(root)
    return root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "destination", type=Path, help="New directory; existing files aren't overwritten"
    )
    parser.add_argument(
        "--fetch", action="store_true", help="Download and verify pinned model and policy files"
    )
    args = parser.parse_args(argv)
    try:
        root = prepare(args.destination, fetch=args.fetch)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Cannot prepare Unitree G1: {error}\n")
    print(f"Set {RUNTIME_ROOT_ENV} to {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
