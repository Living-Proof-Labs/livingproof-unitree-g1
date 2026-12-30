# SPDX-License-Identifier: Apache-2.0
"""Hatchling build hook that bundles checksum-verified G1 assets into sdist and wheel.

When building from a source distribution (or checkout) that already carries
``src/lpl_g1/_assets``, every file is verified locally via ``tools/fetch_assets.py``,
mapped through ``force_include`` so VCS ignore rules cannot drop them, and no network
call is attempted. Otherwise, ``tools/fetch_assets.py`` fetches and verifies the pinned
files once at build time (honoring ``LPL_G1_ASSET_CACHE`` for read-only source mounts)
and maps them into ``_assets/<group>/<path>`` in the output archive.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def _load_fetcher(root: Path):
    fetcher_path = root / "tools" / "fetch_assets.py"
    spec = importlib.util.spec_from_file_location("lpl_g1_fetch_assets", fetcher_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load asset fetcher at {fetcher_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cache_root() -> Path | None:
    raw = os.environ.get("LPL_G1_ASSET_CACHE")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError(f"LPL_G1_ASSET_CACHE must be an absolute path, got {raw!r}")
    return path


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable" or self.target_name not in {"wheel", "sdist"}:
            return
        root = Path(self.root)
        pins_doc = json.loads((root / "pins.json").read_text(encoding="utf-8"))
        fetcher = _load_fetcher(root)
        prefix = "lpl_g1/_assets" if self.target_name == "wheel" else "src/lpl_g1/_assets"
        force_include = build_data.setdefault("force_include", {})
        if fetcher.verify_bundled_tree(root, pins_doc):
            assets_root = root / "src" / "lpl_g1" / "_assets"
            for group_name, group in pins_doc["groups"].items():
                for rel_path in group["files"]:
                    force_include[str(assets_root / group_name / rel_path)] = (
                        f"{prefix}/{group_name}/{rel_path}"
                    )
            return
        items = fetcher.fetch(root, cache_root=_cache_root())
        for group_name, rel_path, local_path in items:
            force_include[str(local_path)] = f"{prefix}/{group_name}/{rel_path}"
