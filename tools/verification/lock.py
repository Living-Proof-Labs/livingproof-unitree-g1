# SPDX-License-Identifier: Apache-2.0
"""Keep each verification lock in step with this repository.

    uv run --locked python tools/verification/lock.py            # rewrite the fields this repository owns
    uv run --locked python tools/verification/lock.py --check    # report drift, change nothing

A definition ``verifications/<id>.toml`` selects a scenario, a world, a plan and the
specs release. Its ``<id>.lock.json`` records what that selection resolves to. The
Verification Reports Action checks the releases it names (verifier, runner, specs, world
and reporter) against GitHub on every run. This tool owns the fields that come from this
repository and nothing else; after a locked install it needs no network:

- ``definition.sha256``: the bytes of the ``.toml``.
- ``robot``: this repository, the declared ``ref`` and the commit it peels to, the adapter in
  ``pyproject.toml`` and the configuration names.
- ``configurations``: name, version, path and sha256 of each profile in ``robot.json``.
- ``releases.runner``: the stable livingproof-sim-mujoco version locked from PyPI,
  and the commit recorded in that installed release's build provenance.
  ``repin --check`` in the verifier refuses any other tag.

The robot under test is not the declared ``ref``. It is the commit the workflow runs on.
A release that adds a commit after the declared ref does not need a new lock, but a change
to a configuration profile or to the simulator pin does: the trial reads those digests.
The specs, world, verifier and reporter pins are edited by hand from a release tag and
reviewed in the diff.
"""

from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK_FORMAT = "livingproof-verification-lock/0.2.0"
DEFINITION_FORMAT = "livingproof-verification-definition/0.1.0"
RUNNER = "livingproof-sim-mujoco"
RUNNER_REPOSITORY = "Living-Proof-Labs/livingproof-sim-mujoco"
PYPI = "https://pypi.org/simple"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions(root: Path = ROOT) -> list[Path]:
    found = []
    for path in sorted((root / "verifications").glob("*.toml")):
        if DEFINITION_FORMAT in path.read_text(encoding="utf-8"):
            found.append(path)
    return found


def runner(root: Path = ROOT) -> dict:
    """The locked registry version and the actual installed simulator source commit."""
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    packages = [p for p in lock["package"] if p["name"] == RUNNER]
    if len(packages) != 1 or packages[0]["source"] != {"registry": PYPI}:
        raise SystemExit(f"uv.lock must select exactly one {RUNNER} release from {PYPI}")
    version = packages[0]["version"]
    if re.fullmatch(r"3\.\d+\.\d+", version) is None:
        raise SystemExit(f"uv.lock must select a stable {RUNNER} v3 release, not {version}")
    dist = metadata.distribution(RUNNER)
    if dist.version != version or dist.read_text("direct_url.json") is not None:
        raise SystemExit(f"Install the locked {RUNNER} {version} from PyPI with uv sync --locked")

    # The installed simulator understands its own build record; don't infer a commit
    # from the robot checkout, a tag string or a synthetic PEP 610 Git URL.
    from livingproof_sim_mujoco.evidence import adapter_commit

    commit = adapter_commit()
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise SystemExit(f"Installed {RUNNER} {version} must record a full source commit")
    return {"repository": RUNNER_REPOSITORY, "tag": f"v{version}", "commit": commit}


def configurations(root: Path = ROOT) -> list[dict]:
    profile = json.loads((root / "robot.json").read_text(encoding="utf-8"))
    entries = []
    for entry in profile["configurations"]:
        path = root / entry["path"]
        entries.append(
            {
                "name": entry["name"],
                "version": json.loads(path.read_text(encoding="utf-8"))["version"],
                "path": entry["path"],
                "sha256": sha256(path),
            }
        )
    return entries


def declared_commit(root: Path, ref: str) -> str | None:
    """The commit a declared robot ref peels to, or None when this checkout lacks the tag."""
    done = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{ref}^{{commit}}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() or None


def expected(root: Path, definition: Path, lock: dict) -> dict:
    """``lock`` with every field this repository owns brought up to date."""
    toml = tomllib.loads(definition.read_text(encoding="utf-8"))
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    robot = toml["robot"]
    old = lock.get("robot", {})
    commit = declared_commit(root, robot["ref"])
    if commit is None and old.get("ref") == robot["ref"]:
        commit = old.get("commit")
    if commit is None:
        raise SystemExit(f"{robot['ref']} is not a tag in this checkout (fetch the tags)")
    result = json.loads(json.dumps(lock))
    result["definition"] = {"path": definition.name, "sha256": sha256(definition)}
    result["procedure"] = toml["procedure"]
    result["scenario"] = toml["scenario"]
    result["robot"] = {
        "repository": robot["repository"],
        "ref": robot["ref"],
        "commit": commit,
        "configurations": robot["configurations"],
        "adapter": project["tool"]["livingproof"]["adapter"],
    }
    result["configurations"] = configurations(root)
    result["releases"]["runner"] = runner(root)
    return result


def lock_path(definition: Path) -> Path:
    return definition.with_suffix(".lock.json")


def dump(lock: dict) -> str:
    return json.dumps(lock, indent=2) + "\n"


def drift(root: Path = ROOT) -> list[str]:
    """Problems that need a relock. Empty when every lock is current."""
    problems = []
    found = definitions(root)
    if not found:
        return ["verifications/ holds no definition"]
    for definition in found:
        path = lock_path(definition)
        if not path.is_file():
            problems.append(f"{path.name} is missing")
            continue
        lock = json.loads(path.read_text(encoding="utf-8"))
        fresh = expected(root, definition, lock)
        for key in sorted(fresh):
            if fresh[key] != lock.get(key):
                problems.append(f"{path.name}: {key} is stale; run tools/verification/lock.py")
    return problems


def write(root: Path = ROOT) -> list[Path]:
    changed = []
    for definition in definitions(root):
        path = lock_path(definition)
        lock = json.loads(path.read_text(encoding="utf-8"))
        text = dump(expected(root, definition, lock))
        if path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(path)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="report drift, change nothing")
    args = parser.parse_args(argv)
    if args.check:
        problems = drift()
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    for path in write():
        print(f"updated {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
