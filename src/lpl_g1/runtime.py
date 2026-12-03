# SPDX-License-Identifier: Apache-2.0
"""Prepare the installed Unitree G1 release in a new, writable directory."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil

from lpl_g1 import RUNTIME_ROOT_ENV, _BUNDLED_ROOT


def prepare(destination: Path, *, fetch: bool = False) -> Path:
    """Copy first-party inputs; network access is explicit and verifies the pinned bytes."""
    if not _BUNDLED_ROOT.is_dir():
        raise RuntimeError("This command requires a G1 wheel or source-archive installation")
    root = destination.expanduser().resolve()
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
