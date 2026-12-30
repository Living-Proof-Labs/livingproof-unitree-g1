# SPDX-License-Identifier: Apache-2.0
"""Runtime code under src/lpl_g1 makes no network imports or network calls."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import socket
import stat
import subprocess
from email.message import EmailMessage
from pathlib import Path

import pytest

from lpl_g1 import ROOT, pins, runtime
from lpl_g1.robot import G1Robot

FORBIDDEN_NET_MODULES = {
    "urllib",
    "urllib3",
    "http",
    "socket",
    "ssl",
    "ftplib",
    "requests",
    "httpx",
    "aiohttp",
    "subprocess",
    "asyncio",
    "xmlrpc",
    "smtplib",
}
FORBIDDEN_URL_SUBSTRINGS = (
    "raw.githubusercontent.com",
    "https://",
    "http://",
)


def _block_network_and_subprocesses(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args, **kwargs):
        raise AssertionError(f"Unexpected network or subprocess call attempted: {args!r}")

    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)
    monkeypatch.setattr(socket.socket, "connect_ex", fail)
    monkeypatch.setattr(socket.socket, "sendto", fail)
    monkeypatch.setattr(socket.socket, "sendmsg", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runtime_package_has_no_network_imports_or_download_urls():
    package = ROOT / "src" / "lpl_g1"
    bundled_assets = package / "_assets"
    offenders: list[str] = []
    for path in sorted(package.rglob("*.py")):
        # Source distributions unpack upstream Playground Python files (with Apache
        # license URLs in comments) under src/lpl_g1/_assets/.
        if bundled_assets in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top in FORBIDDEN_NET_MODULES:
                        offenders.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                if top in FORBIDDEN_NET_MODULES:
                    offenders.append(f"{path.name}: from {node.module}")
        for needle in FORBIDDEN_URL_SUBSTRINGS:
            if needle in text:
                offenders.append(f"{path.name}: contains {needle!r}")
    assert offenders == []


@pytest.mark.parametrize(
    "bad_attr", ["fetch", "url_for", "_download", "DownloadError", "SizeMismatch"]
)
def test_runtime_pins_module_no_longer_exposes_downloader(bad_attr):
    assert not hasattr(pins, bad_attr)


def test_verify_model_and_control_attempt_no_network_calls(monkeypatch):
    _block_network_and_subprocesses(monkeypatch)
    pins.verify(ROOT)
    robot = G1Robot(ROOT)
    model = robot.model()
    assert Path(model.path).is_file()
    sensors = {
        "sensors": {
            "local_linvel_pelvis": [0.0, 0.0, 0.0],
            "gyro_pelvis": [0.0, 0.0, 0.0],
            "orientation_pelvis": [1.0, 0.0, 0.0, 0.0],
        },
        "joints": {name: {"position": 0.0, "velocity": 0.0} for name in model.actuators},
    }
    targets = robot.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
    assert list(targets) == list(model.actuators)
    assert len(targets) == 29
    assert all(type(value) is float for value in targets.values())


def test_prepare_materializes_offline_and_cleans_up_on_corrupt_asset(tmp_path, monkeypatch):
    _block_network_and_subprocesses(monkeypatch)
    body = b"expected-bytes"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "playground": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/playground",
                "files": {"file.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    pkg = tmp_path / "pkg" / "lpl_g1"
    bundled_data = pkg / "_runtime_data"
    bundled_data.mkdir(parents=True)
    (bundled_data / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    (bundled_data / "robot.json").write_text('{"id": "unitree-g1"}\n', encoding="utf-8")
    bundled_assets = pkg / "_assets"

    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", bundled_data)
    monkeypatch.setattr(runtime, "BUNDLED_ASSETS", bundled_assets)

    # Missing _assets must fail before creating the runtime directory.
    missing_dest = tmp_path / "missing-runtime"
    with pytest.raises(FileNotFoundError, match="missing or not a real directory"):
        runtime.prepare(missing_dest)
    assert not missing_dest.exists()

    # Corrupt bundled asset must fail and leave no partial runtime directory behind.
    asset = bundled_assets / "playground" / "file.bin"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"corrupt!-bytes")
    corrupt_dest = tmp_path / "corrupt-runtime"
    with pytest.raises(pins.ChecksumError, match=digest):
        runtime.prepare(corrupt_dest)
    assert not corrupt_dest.exists()

    # Valid bundled asset materializes offline with readable non-world-writable permissions
    # whether fetch is False or True.
    asset.write_bytes(body)
    for idx, fetch_flag in enumerate((False, True)):
        good_dest = tmp_path / f"good-runtime-{idx}"
        assert runtime.prepare(good_dest, fetch=fetch_flag) == good_dest
        materialized = good_dest / ".cache" / "playground" / "file.bin"
        assert materialized.read_bytes() == body
        assert stat.S_IMODE(materialized.stat().st_mode) == 0o644
        dir_mode = stat.S_IMODE(good_dest.stat().st_mode)
        assert dir_mode & 0o755 == 0o755 and not (dir_mode & 0o002)


def test_prepare_and_materialize_reject_symlinks(tmp_path, monkeypatch):
    _block_network_and_subprocesses(monkeypatch)
    body = b"hello"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/g",
                "files": {"a.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    pkg = tmp_path / "pkg" / "lpl_g1"
    bundled_data = pkg / "_runtime_data"
    bundled_data.mkdir(parents=True)
    manifest = bundled_data / "pins.json"
    manifest.write_text(json.dumps(pins_doc), encoding="utf-8")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(body)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "a.bin").write_bytes(body)

    # Symlinked manifest is refused directly.
    manifest_link = tmp_path / "pins-link.json"
    manifest_link.symlink_to(manifest)
    with pytest.raises(ValueError, match="Unsafe pins manifest"):
        pins.load_pins(tmp_path, manifest_path=manifest_link)

    # Symlinked assets_dir is refused by prepare() and validate_bundled_assets().
    assets_link = pkg / "_assets"
    assets_link.symlink_to(outside_dir, target_is_directory=True)
    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", bundled_data)
    monkeypatch.setattr(runtime, "BUNDLED_ASSETS", assets_link)
    with pytest.raises(FileNotFoundError, match="not a real directory"):
        runtime.prepare(tmp_path / "dest-assets-link")
    assets_link.unlink()

    # Symlinked asset file is refused by prepare(), validate_bundled_assets(), and materialize().
    assets = pkg / "_assets"
    (assets / "g").mkdir(parents=True)
    (assets / "g" / "a.bin").symlink_to(outside)
    monkeypatch.setattr(runtime, "BUNDLED_ASSETS", assets)
    with pytest.raises(ValueError, match="unsafe"):
        pins.validate_bundled_assets(assets, manifest)
    with pytest.raises(ValueError, match="unsafe"):
        runtime.prepare(tmp_path / "dest-file-link")
    dest_dir = tmp_path / "dest-materialize"
    dest_dir.mkdir()
    with pytest.raises(ValueError, match="unsafe"):
        pins.materialize(dest_dir, assets, manifest_path=manifest)

    # Symlinked intermediate group directory is refused.
    (assets / "g" / "a.bin").unlink()
    (assets / "g").rmdir()
    (assets / "g").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(ValueError, match="unsafe"):
        pins.validate_bundled_assets(assets, manifest)

    # Symlinked destination path inside runtime root is refused by materialize().
    (assets / "g").unlink()
    (assets / "g").mkdir()
    (assets / "g" / "a.bin").write_bytes(body)
    dest_cache = dest_dir / ".cache" / "g"
    dest_cache.mkdir(parents=True)
    (dest_cache / "a.bin").symlink_to(outside)
    with pytest.raises(ValueError, match="unsafe"):
        pins.materialize(dest_dir, assets, manifest_path=manifest)


def test_verify_bundled_tree_rejects_extra_tampered_and_symlink_entries(tmp_path):
    fetcher = _load_module("lpl_g1_fetch_assets_test", ROOT / "tools" / "fetch_assets.py")
    body = b"ok"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/g",
                "files": {"a.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    assert fetcher.verify_bundled_tree(tmp_path, pins_doc) is False

    # Dangling symlink at _assets must fail loudly instead of falling back.
    assets = tmp_path / "src" / "lpl_g1" / "_assets"
    assets.parent.mkdir(parents=True)
    assets.symlink_to(tmp_path / "missing-target", target_is_directory=True)
    with pytest.raises(RuntimeError, match="must be a real directory"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)
    assets.unlink()

    target = assets / "g" / "a.bin"
    target.parent.mkdir(parents=True)
    target.write_bytes(body)
    assert fetcher.verify_bundled_tree(tmp_path, pins_doc) is True

    # Unexpected extra file.
    extra = assets / "g" / "extra.bin"
    extra.write_bytes(b"extra")
    with pytest.raises(RuntimeError, match="unexpected unpinned file"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)
    extra.unlink()

    # Unexpected empty directory.
    empty_dir = assets / "unexpected-empty"
    empty_dir.mkdir()
    with pytest.raises(RuntimeError, match="unexpected unpinned directory"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)
    empty_dir.rmdir()

    # Wrong byte length.
    target.write_bytes(b"longer-than-ok")
    with pytest.raises(RuntimeError, match="expected 2 bytes"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)

    # Same byte length, wrong sha256.
    target.write_bytes(b"no")
    with pytest.raises(RuntimeError, match="sha256"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)

    # Symlinked asset file.
    target.unlink()
    outside = tmp_path / "outside"
    outside.write_bytes(body)
    target.symlink_to(outside)
    with pytest.raises(RuntimeError, match="not a real regular file|symlink"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)

    # Symlinked intermediate group directory.
    target.unlink()
    target.parent.rmdir()
    outside_dir = tmp_path / "outside-group"
    outside_dir.mkdir()
    (outside_dir / "a.bin").write_bytes(body)
    target.parent.symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symlink|not a real directory"):
        fetcher.verify_bundled_tree(tmp_path, pins_doc)


def test_fetch_supports_readonly_source_via_cache_root_and_bounds_body(tmp_path, monkeypatch):
    fetcher = _load_module("lpl_g1_fetch_assets_ro", ROOT / "tools" / "fetch_assets.py")
    body = b"pinned"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/g",
                "files": {"a.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    ro_source = tmp_path / "ro-source"
    ro_source.mkdir()
    (ro_source / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    ro_source.chmod(0o555)
    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    try:

        class _Response:
            def __init__(self, data: bytes):
                self.data = data
                self.status = 200
                self.headers = EmailMessage()

            def read(self, size: int = -1) -> bytes:
                if size < 0:
                    chunk, self.data = self.data, b""
                    return chunk
                chunk, self.data = self.data[:size], self.data[size:]
                return chunk

        items = fetcher.fetch(ro_source, lambda _url: _Response(body), cache_root=cache_root)
        expected_dest = cache_root / ".cache" / "g" / "a.bin"
        assert items == [("g", "a.bin", expected_dest)]
        assert expected_dest.read_bytes() == body
        assert stat.S_IMODE(expected_dest.stat().st_mode) == 0o644

        # Oversized body stops reading at expected_bytes + 1 rather than draining unbounded data.
        monkeypatch.setattr(fetcher.time, "sleep", lambda _s: None)
        huge_dest_cache = tmp_path / "huge-cache"
        huge_dest_cache.mkdir()
        with pytest.raises(fetcher.DownloadError) as exc:
            fetcher.fetch(
                ro_source,
                lambda _url: _Response(b"x" * 10000),
                cache_root=huge_dest_cache,
            )
        assert isinstance(exc.value.__cause__, fetcher.SizeMismatch)
        assert exc.value.__cause__.actual == len(body) + 1
    finally:
        ro_source.chmod(0o755)


def test_hatch_build_hook_force_includes_staged_assets_for_both_targets(tmp_path, monkeypatch):
    import sys
    import types

    if importlib.util.find_spec("hatchling") is None:
        iface = types.ModuleType("hatchling.builders.hooks.plugin.interface")

        class _BuildHookInterface:
            def __init__(self, root, config, build_config, metadata, directory, target_name):
                self.root = root
                self.config = config
                self.build_config = build_config
                self.metadata = metadata
                self.directory = directory
                self.target_name = target_name

        iface.BuildHookInterface = _BuildHookInterface
        for pkg_name in (
            "hatchling",
            "hatchling.builders",
            "hatchling.builders.hooks",
            "hatchling.builders.hooks.plugin",
        ):
            monkeypatch.setitem(sys.modules, pkg_name, types.ModuleType(pkg_name))
        monkeypatch.setitem(sys.modules, iface.__name__, iface)

    hook_mod = _load_module("lpl_g1_hatch_build_test", ROOT / "hatch_build.py")
    body = b"asset"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/g",
                "files": {"a.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    (tmp_path / ".gitignore").write_text("src/lpl_g1/_assets/\n", encoding="utf-8")
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    (tools_dir / "fetch_assets.py").write_bytes((ROOT / "tools" / "fetch_assets.py").read_bytes())
    staged = tmp_path / "src" / "lpl_g1" / "_assets" / "g" / "a.bin"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(body)

    for target, expected_prefix in (("sdist", "src/lpl_g1/_assets"), ("wheel", "lpl_g1/_assets")):
        hook = hook_mod.CustomBuildHook(
            root=str(tmp_path),
            config={},
            build_config=None,
            metadata=None,
            directory=str(tmp_path / "out"),
            target_name=target,
        )
        build_data: dict = {}
        hook.initialize("standard", build_data)
        assert build_data["force_include"] == {str(staged): f"{expected_prefix}/g/a.bin"}
