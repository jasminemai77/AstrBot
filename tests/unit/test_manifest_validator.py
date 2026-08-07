"""Regression tests for exact Gate manifest validation."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "scripts" / "validate_pytest_manifest.py"


def _validator_module():
    spec = importlib.util.spec_from_file_location("manifest_validator", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gate_manifest_is_exact_union_of_legacy_b1_and_b2():
    validator = _validator_module()
    gate = validator.read_nodes(ROOT / "tests/manifests/gate_b_lite_v2.txt")
    sources = [
        validator.read_nodes(ROOT / "tests/manifests/legacy_gate_core.txt"),
        validator.read_nodes(ROOT / "tests/manifests/b1_stable_suite_v2.txt"),
        validator.read_nodes(ROOT / "tests/manifests/b2_authority_outbound_suite.txt"),
    ]
    union = {node for source in sources for node in source}
    assert len(gate) == len(set(gate))
    assert set(gate) == union


def test_gate_manifest_detects_missing_required_node(tmp_path):
    validator = _validator_module()
    gate = tmp_path / "gate.txt"
    required = tmp_path / "required.txt"
    gate.write_text("tests/unit/test_example.py::test_ok\n", encoding="utf-8")
    required.write_text(
        "tests/unit/test_example.py::test_ok\n"
        "tests/unit/test_example.py::test_required\n",
        encoding="utf-8",
    )
    original = validator.subprocess.run
    try:
        validator.subprocess.run = lambda *args, **kwargs: None
        import sys

        sys.argv = ["validate", str(gate), "--must-include", str(required)]
        assert validator.main() == 2
    finally:
        validator.subprocess.run = original


def test_gate_manifest_detects_external_node(tmp_path):
    validator = _validator_module()
    gate = tmp_path / "gate.txt"
    required = tmp_path / "required.txt"
    gate.write_text(
        "tests/unit/test_example.py::test_ok\n"
        "tests/unit/test_external.py::test_not_allowed\n",
        encoding="utf-8",
    )
    required.write_text("tests/unit/test_example.py::test_ok\n", encoding="utf-8")
    original = validator.subprocess.run
    try:
        validator.subprocess.run = lambda *args, **kwargs: None
        import sys

        sys.argv = ["validate", str(gate), "--must-include", str(required)]
        assert validator.main() == 2
    finally:
        validator.subprocess.run = original
