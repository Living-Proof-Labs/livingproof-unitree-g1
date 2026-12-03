# SPDX-License-Identifier: Apache-2.0
"""Prepare the installed Unitree G1 release in a new, writable directory."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import site
import stat
import sysconfig

from lpl_g1 import RUNTIME_ROOT_ENV, _BUNDLED_ROOT, _PACKAGE


def _writable_destination(destination: Path) -> Path:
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
            mode = part.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ValueError(
                f"Unsafe runtime destination component {part}: expected a real directory"
            )
    return root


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
