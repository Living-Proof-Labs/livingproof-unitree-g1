# SPDX-License-Identifier: Apache-2.0
"""Wheel runtime preparation must not overwrite an existing path or write into the install."""

from pathlib import Path

import pytest

from lpl_g1 import ROOT, _runtime_root, runtime


@pytest.fixture
def installed_data(tmp_path, monkeypatch):
    root = tmp_path / "installed" / "_runtime_data"
    (root / "configurations").mkdir(parents=True)
    (root / "robot.json").write_text('{"id":"unitree-g1"}\n', encoding="utf-8")
    (root / "configurations" / "stock.json").write_text('{"name":"stock"}\n', encoding="utf-8")
    (root / "configurations").chmod(0o555)
    root.chmod(0o555)
    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", root)
    yield root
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


def test_prepare_only_requests_pins_when_explicitly_enabled(installed_data, monkeypatch, tmp_path):
    from livingproof_sim_mujoco import pins

    fetched: list[Path] = []
    monkeypatch.setattr(pins, "fetch", fetched.append)
    runtime.prepare(tmp_path / "without-fetch")
    destination = runtime.prepare(tmp_path / "with-fetch", fetch=True)
    assert fetched == [destination]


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
    installed_data, monkeypatch, tmp_path, capsys
):
    from lpl_g1 import RUNTIME_ROOT_ENV, collision_audit, reference

    monkeypatch.delenv(RUNTIME_ROOT_ENV, raising=False)
    monkeypatch.setattr(runtime, "ROOT", installed_data)
    monkeypatch.setattr(collision_audit, "_BUNDLED_ROOT", installed_data)
    monkeypatch.setattr(collision_audit, "fetch", lambda *_: pytest.fail("unexpected download"))
    monkeypatch.setattr(reference, "run", lambda *_: pytest.fail("unexpected simulation"))

    assert _runtime_root(installed_data, ROOT, None) == installed_data
    assert (installed_data / "robot.json").read_text() == '{"id":"unitree-g1"}\n'
    with pytest.raises(RuntimeError, match="Prepare a new external root"):
        collision_audit.audit()
    output = tmp_path / "reference.json"
    with pytest.raises(SystemExit) as error:
        reference.main(["--out", str(output)])
    assert error.value.code == 1
    assert RUNTIME_ROOT_ENV in capsys.readouterr().err
    assert not output.exists()
    assert not (installed_data / ".cache").exists()


@pytest.mark.parametrize("location", ["bundle", "bundle-alias", "prepared-alias", "cache-alias"])
def test_installed_audit_refuses_aliases_before_downloader(
    installed_data, monkeypatch, tmp_path, location
):
    from lpl_g1 import RUNTIME_ROOT_ENV, collision_audit

    monkeypatch.setattr(runtime, "_PACKAGE", installed_data.parent)
    monkeypatch.setattr(collision_audit, "_BUNDLED_ROOT", installed_data)
    monkeypatch.setattr(collision_audit, "fetch", lambda *_: pytest.fail("unexpected download"))
    monkeypatch.setattr(
        collision_audit,
        "load_pins",
        lambda _: {"groups": {"fixture": {"dest": ".cache/model", "files": {"asset": {}}}}},
    )
    root = runtime.prepare(tmp_path / "prepared")
    configured = root
    if location == "bundle":
        configured = installed_data
    elif location in {"bundle-alias", "prepared-alias"}:
        configured = tmp_path / "alias"
        target = installed_data if location == "bundle-alias" else root
        configured.symlink_to(target, target_is_directory=True)
    else:
        (root / ".cache").symlink_to(installed_data, target_is_directory=True)

    monkeypatch.setenv(RUNTIME_ROOT_ENV, str(configured))
    monkeypatch.setattr(runtime, "ROOT", configured.resolve())
    with pytest.raises((ValueError, RuntimeError), match="Unsafe|outside|external root"):
        collision_audit.audit()
    assert not (installed_data / "model").exists()


def test_prepared_installed_tools_can_use_real_external_destinations(
    installed_data, monkeypatch, tmp_path
):
    from lpl_g1 import RUNTIME_ROOT_ENV, collision_audit

    root = runtime.prepare(tmp_path / "prepared")
    monkeypatch.setenv(RUNTIME_ROOT_ENV, str(root))
    monkeypatch.setattr(runtime, "ROOT", root)
    monkeypatch.setattr(collision_audit, "_BUNDLED_ROOT", installed_data)
    monkeypatch.setattr(collision_audit, "load_pins", lambda _: {"groups": {}})
    reached = []

    class DownloadReached(Exception):
        pass

    def fetch(destination):
        reached.append(destination)
        raise DownloadReached

    monkeypatch.setattr(collision_audit, "fetch", fetch)
    with pytest.raises(DownloadReached):
        collision_audit.audit()
    assert reached == [root]
    assert runtime.writable_output(root / "reference.json") == root / "reference.json"
    alias = root / "aliased.json"
    alias.symlink_to(installed_data / "robot.json")
    with pytest.raises(ValueError, match="unaliased regular file"):
        runtime.writable_output(alias)


def test_mutating_reference_keeps_checkout_output_behavior(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "_BUNDLED_ROOT", tmp_path / "missing")
    assert runtime.require_writable_runtime() == ROOT
    assert runtime.writable_output(Path("relative.json")) == Path("relative.json")
