# SPDX-License-Identifier: Apache-2.0
"""The robot manifest declares the scenarios this package records support for.

robot-capability-specs v2.3.0: ``scenarios`` on livingproof-robot-manifest/0.1
names those ids. The provider does not drive them. This file is excluded from
the scenario-name search because it contains those ids.
"""

import json

import pytest
from jsonschema import Draft202012Validator

from lpl_g1.pins import local, sha256

from lpl_g1 import ROOT

SPEC_TAG = "v2.3.0"
SPEC_COMMIT = "57317e617014a6df97bb7fba9d92a890af8d42e5"
ROBOT_MANIFEST_SCHEMA = "specs/robots/robot-manifest.schema.json"


def _validate(document: dict) -> None:
    schema = json.loads(local("specs", ROBOT_MANIFEST_SCHEMA, ROOT).read_text())
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(document), key=str)
    if errors:
        raise ValueError(
            "robot_manifest does not match "
            + ROBOT_MANIFEST_SCHEMA
            + ": "
            + "; ".join(error.message for error in errors[:5])
        )


def test_robot_manifest_declares_walk_hallway_and_walk_corner():
    """walk-hallway and walk-corner, valid against the v2.3.0 manifest schema."""
    path = ROOT / "manifest.json"
    manifest = json.loads(path.read_text()) if path.is_file() else {}
    assert manifest.get("scenarios") == [
        "walk-hallway",
        "walk-corner",
        "walk-corner-left",
        "walk-corner-right",
        "walk-hallway-coaming-step-over",
        "walk-hallway-threshold-5cm",
        "walk-hallway-threshold-15cm",
        "walk-hallway-doorway-90cm",
        "walk-hallway-doorway-80cm",
        "walk-hallway-watertight-doorway",
        "climb-stairs-straight",
        "descend-stairs-straight",
        "walk-ramp-ada-incline",
        "walk-ramp-ada-decline",
        "walk-ramp-industrial-incline",
        "hold-ramp-industrial-slope",
        "walk-floor-uneven",
    ]

    specs = json.loads((ROOT / "pins.json").read_text())["groups"]["specs"]
    assert specs["tag"] == SPEC_TAG
    assert specs["commit"] == SPEC_COMMIT
    schema_pin = specs["files"][ROBOT_MANIFEST_SCHEMA]
    schema = local("specs", ROBOT_MANIFEST_SCHEMA, ROOT)
    assert schema_pin["bytes"] == schema.stat().st_size
    assert schema_pin["sha256"] == sha256(schema)
    _validate(manifest)
    illegal = {**manifest, "scenarios": ["Walk-Hallway"]}
    with pytest.raises(ValueError, match="robot_manifest"):
        _validate(illegal)

    assert manifest["format"] == "livingproof-robot-manifest/0.1"
    assert manifest["robot"] == "unitree-g1"
    assert manifest["source"]["repository"] == "Living-Proof-Labs/livingproof-unitree-g1"
    assert manifest["adapter"] == {
        "entry_point": "lpl_g1.robot:make_robot",
        "package": "livingproof-unitree-g1",
    }
    profile = ROOT / manifest["profile"]["path"]
    assert manifest["profile"]["sha256"] == sha256(profile)
    profile_doc = json.loads(profile.read_text())
    offered = {item["name"]: item["path"] for item in profile_doc["configurations"]}
    cited = {item["name"]: item for item in manifest["configurations"]}
    assert set(cited) == set(offered)
    for name, item in cited.items():
        config = ROOT / item["path"]
        document = json.loads(config.read_text())
        assert item["path"] == offered[name]
        assert item["version"] == document["version"]
        assert item["sha256"] == sha256(config)
        assert item.get("default", False) == (name == profile_doc["default_configuration"])
    pins = json.loads((ROOT / "pins.json").read_text())["groups"]
    assets = [
        (
            asset["group"],
            asset["repository"],
            asset["commit"],
            asset["path"],
            asset["sha256"],
            asset["bytes"],
        )
        for asset in manifest["assets"]
    ]
    expected = [
        (group, body["repository"], body["commit"], path, entry["sha256"], entry["bytes"])
        for group, body in pins.items()
        for path, entry in body["files"].items()
    ]
    assert assets == expected
