# SPDX-License-Identifier: Apache-2.0
"""Run the actual wrapper with a benign Docker double to check host boundaries."""

import json
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/check_distributions_container.sh"


@pytest.mark.parametrize(
    "mode,fail", [("build", False), ("verify", False), ("build", True), ("verify", True)]
)
def test_container_boundary_and_failure_cleanup(tmp_path, mode, fail):
    binary = tmp_path / "bin"
    binary.mkdir()
    calls = tmp_path / "calls.json"
    docker = binary / "docker"
    docker.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
pathlib.Path(os.environ['CALLS']).write_text(json.dumps(args))
if os.environ['FAIL'] == '1': sys.exit(23)
mount = next(a for a in args if ',dst=/scratch' in a)
scratch = pathlib.Path(mount.split('src=',1)[1].split(',dst=')[0])
if args[-3] == 'build':
    (scratch / 'dist').mkdir()
    (scratch / 'dist' / 'benign.txt').write_text('fixture')
""")
    docker.chmod(0o755)
    # This test isolates Docker/mount boundaries; the checksum refusal is below.
    for name, code in {
        "curl": "#!/usr/bin/env python3\nimport pathlib,sys\npathlib.Path(sys.argv[-1]).write_text('fixture')\n",
        "sha256sum": "#!/bin/sh\ncat >/dev/null\nexit 0\n",
    }.items():
        command = binary / name
        command.write_text(code)
        command.chmod(0o755)
    dist = tmp_path / "dist"
    if mode == "verify":
        dist.mkdir()
        (dist / "original.whl").write_bytes(b"unchanged original fixture")
    result = subprocess.run(
        ["bash", str(SCRIPT), mode, str(dist), "2.6.1"],
        env={
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "TMPDIR": str(tmp_path),
            "CALLS": str(calls),
            "FAIL": str(int(fail)),
            "DEV_EXTRA_CA": "",
            "GITHUB_TOKEN": "must-not-be-forwarded",
        },
        capture_output=True,
    )
    assert result.returncode == (23 if fail else 0), result.stderr
    args = json.loads(calls.read_text())
    assert "--read-only" in args and "--cap-drop" in args and "ALL" in args
    assert "no-new-privileges" in args and "--user" in args and "--rm" in args
    assert not any("GITHUB_TOKEN" in arg or "must-not-be-forwarded" in arg for arg in args)
    assert "UV_PYTHON_DOWNLOADS=never" in args
    assert any(arg.endswith("dst=/source,readonly") for arg in args)
    assert any(
        "livingproof:2.5.1-development@sha256:be6209bfe87914d3b5c7a76ddda71e86c2982d9a1713d2e3738f58de591259e9"
        == arg.split("/")[-1]
        for arg in args
    )
    scratch = next(a for a in args if ",dst=/scratch" in a).split("src=", 1)[1].split(",dst=")[0]
    assert not Path(scratch).exists()
    if mode == "verify":
        assert any(arg.endswith("dst=/scratch/originals,readonly") for arg in args)
        assert (dist / "original.whl").read_bytes() == b"unchanged original fixture"
    else:
        assert dist.exists() != fail


def test_changed_shared_metadata_bytes_refused_before_container(tmp_path):
    binary = tmp_path / "bin"
    binary.mkdir()
    curl = binary / "curl"
    curl.write_text(
        "#!/usr/bin/env python3\nimport pathlib,sys\npathlib.Path(sys.argv[-1]).write_text('tampered benign fixture')\n"
    )
    curl.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT), "build", str(tmp_path / "dist")],
        env={**os.environ, "PATH": f"{binary}:{os.environ['PATH']}", "TMPDIR": str(tmp_path)},
        capture_output=True,
    )
    assert result.returncode != 0
    assert b"FAILED" in result.stdout
    assert not (tmp_path / "dist").exists()


def test_oidc_environment_refused_before_container(tmp_path):
    result = subprocess.run(
        ["bash", str(SCRIPT), "build", str(tmp_path / "dist")],
        env={**os.environ, "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "benign-fixture"},
        capture_output=True,
    )
    assert result.returncode != 0
    assert not (tmp_path / "dist").exists()
