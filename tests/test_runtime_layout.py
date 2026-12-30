# SPDX-License-Identifier: Apache-2.0
"""Wheel runtime preparation must not overwrite an existing path or write into the install."""

from pathlib import Path

import pytest

from lpl_g1 import ROOT, _runtime_root, runtime


@pytest.fixture
def installed_data(tmp_path, monkeypatch):
    import hashlib
    import json

    payload = b"asset-bytes"
    digest = hashlib.sha256(payload).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/g",
                "files": {"a.bin": {"sha256": digest, "bytes": len(payload)}},
            }
        }
    }
    root = tmp_path / "installed" / "_runtime_data"
    assets = tmp_path / "installed" / "_assets"
    (root / "configurations").mkdir(parents=True)
    (root / "robot.json").write_text('{"id":"unitree-g1"}\n', encoding="utf-8")
    (root / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    (root / "configurations" / "stock.json").write_text('{"name":"stock"}\n', encoding="utf-8")
    (assets / "g").mkdir(parents=True)
    (assets / "g" / "a.bin").write_bytes(payload)
    (root / "configurations").chmod(0o555)
    root.chmod(0o555)
    (assets / "g").chmod(0o555)
    assets.chmod(0o555)
    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", root)
    monkeypatch.setattr(runtime, "BUNDLED_ASSETS", assets)
    yield root
    assets.chmod(0o755)
    (assets / "g").chmod(0o755)
    root.chmod(0o755)
    (root / "configurations").chmod(0o755)


def test_source_checkout_does_not_relocate(tmp_path):
    assert _runtime_root(tmp_path / "absent", ROOT, str(tmp_path)) == ROOT
    assert (ROOT / "pyproject.toml").is_file()


def test_prepare_copies_exact_first_party_data_to_a_writable_runtime(installed_data, tmp_path):
    destination = tmp_path / "prepared"
    assert runtime.prepare(destination) == destination
    assert _runtime_root(installed_data, ROOT, None) == installed_data
    assert _runtime_root(installed_data, ROOT, str(destination)) == destination
    for path in installed_data.rglob("*.json"):
        assert (destination / path.relative_to(installed_data)).read_bytes() == path.read_bytes()
    assert (destination / ".cache" / "g" / "a.bin").read_bytes() == b"asset-bytes"
    assert (destination / ".cache" / "g" / "a.bin").stat().st_mode & 0o644 == 0o644
    assert destination.stat().st_mode & 0o200
    assert (destination / "configurations").stat().st_mode & 0o200
    assert not (installed_data / ".cache").exists()
    with pytest.raises(FileExistsError):
        runtime.prepare(destination)


def test_relocated_runtime_refuses_mismatched_release_data(installed_data, tmp_path):
    root = runtime.prepare(tmp_path / "prepared")
    (root / "robot.json").write_text("{}\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="robot.json does not match the installed G1 release"):
        _runtime_root(installed_data, ROOT, str(root))


def test_prepare_materializes_assets_offline_with_or_without_fetch_flag(installed_data, tmp_path):
    without_flag = runtime.prepare(tmp_path / "without-fetch")
    with_flag = runtime.prepare(tmp_path / "with-fetch", fetch=True)
    for destination in (without_flag, with_flag):
        assert (destination / ".cache" / "g" / "a.bin").read_bytes() == b"asset-bytes"


@pytest.mark.parametrize("location", ["package", "bundle", "site", "user-site"])
def test_prepare_refuses_installed_directories(installed_data, monkeypatch, tmp_path, location):
    package = installed_data.parent
    system_site = tmp_path / "system-site"
    user_site = tmp_path / "user-site"
    monkeypatch.setattr(runtime, "_PACKAGE", package)
    monkeypatch.setattr(runtime.sysconfig, "get_path", lambda _: str(system_site))
    monkeypatch.setattr(runtime.site, "getusersitepackages", lambda: str(user_site))
    protected = {
        "package": package,
        "bundle": installed_data,
        "site": system_site,
        "user-site": user_site,
    }[location]
    output = protected / "unexpected" / "runtime"
    with pytest.raises(ValueError, match="outside the installed package and site-packages"):
        runtime.prepare(output)
    assert not output.parent.exists()


@pytest.mark.parametrize("kind", ["directory-link", "dangling-link", "file"])
def test_prepare_refuses_unsafe_destination_components(installed_data, tmp_path, kind):
    actual = tmp_path / "actual"
    component = tmp_path / "component"
    if kind == "file":
        component.write_text("not a directory", encoding="utf-8")
    else:
        if kind == "directory-link":
            actual.mkdir()
        component.symlink_to(actual, target_is_directory=True)

    for output in (component, component / "unexpected" / "runtime"):
        with pytest.raises(ValueError, match="Unsafe runtime destination component"):
            runtime.prepare(output)
    if kind == "directory-link":
        assert not any(actual.iterdir())
    else:
        assert not actual.exists()


def test_prepare_accepts_new_relative_destination_with_real_parents(
    installed_data, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    assert runtime.prepare(Path("workspace/g1")) == tmp_path / "workspace" / "g1"


def test_installed_fallback_remains_readable_but_never_runs_mutating_tools(
    installed_data, monkeypatch, tmp_path
):
    from lpl_g1 import RUNTIME_ROOT_ENV

    monkeypatch.delenv(RUNTIME_ROOT_ENV, raising=False)
    monkeypatch.setattr(runtime, "ROOT", installed_data)

    assert _runtime_root(installed_data, ROOT, None) == installed_data
    assert (installed_data / "robot.json").read_text() == '{"id":"unitree-g1"}\n'
    with pytest.raises(RuntimeError, match=RUNTIME_ROOT_ENV):
        runtime.require_writable_runtime()
    output = tmp_path / "output.json"
    with pytest.raises(RuntimeError, match="Prepare a new external root"):
        runtime.writable_output(output)
    assert not output.exists()
    assert not (installed_data / ".cache").exists()


@pytest.mark.parametrize("location", ["bundle", "bundle-alias", "prepared-alias", "cache-alias"])
def test_installed_runtime_refuses_aliases_before_a_write(
    installed_data, monkeypatch, tmp_path, location
):
    from lpl_g1 import RUNTIME_ROOT_ENV

    monkeypatch.setattr(runtime, "_PACKAGE", installed_data.parent)
    root = runtime.prepare(tmp_path / "prepared")
    configured = root
    if location == "bundle":
        configured = installed_data
    elif location in {"bundle-alias", "prepared-alias"}:
        configured = tmp_path / "alias"
        target = installed_data if location == "bundle-alias" else root
        configured.symlink_to(target, target_is_directory=True)
    else:
        linked = root / "robot.json"
        linked.unlink()
        linked.symlink_to(installed_data / "robot.json")

    monkeypatch.setenv(RUNTIME_ROOT_ENV, str(configured))
    monkeypatch.setattr(runtime, "ROOT", configured.resolve())
    with pytest.raises((ValueError, RuntimeError), match="Unsafe|outside|external root"):
        runtime.writable_output(root / "output.json")
    assert not (installed_data / "model").exists()


def test_prepared_installed_tools_can_use_real_external_destinations(
    installed_data, monkeypatch, tmp_path
):
    from lpl_g1 import RUNTIME_ROOT_ENV

    root = runtime.prepare(tmp_path / "prepared")
    monkeypatch.setenv(RUNTIME_ROOT_ENV, str(root))
    monkeypatch.setattr(runtime, "ROOT", root)
    assert runtime.require_writable_runtime() == root
    assert runtime.writable_output(root / "reference.json") == root / "reference.json"
    alias = root / "aliased.json"
    alias.symlink_to(installed_data / "robot.json")
    with pytest.raises(ValueError, match="unaliased regular file"):
        runtime.writable_output(alias)


def test_checkout_output_stays_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", tmp_path / "missing")
    assert runtime.require_writable_runtime() == ROOT
    assert runtime.writable_output(Path("relative.json")) == Path("relative.json")
