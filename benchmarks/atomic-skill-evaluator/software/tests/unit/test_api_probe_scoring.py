from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from atomic_skill_app.catalog import validate_program

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "api_program_probe", ROOT / "scripts/run_api_program_probe.py"
)
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)


@pytest.mark.parametrize("version", ["2.3.0", "==2.3.0"])
def test_equivalent_exact_versions_are_not_scored_as_model_failures(version):
    validation = validate_program(
        ROOT,
        {
            "program_id": "version-equivalence",
            "steps": [
                {
                    "step_id": "read",
                    "skill": "P12",
                    "version_constraint": version,
                    "inputs": {
                        "robot_id": "robot0",
                        "fields": ["ee_pose"],
                        "target_frame": "robot0_base",
                        "max_age_ms": 100,
                        "verification_profile_ref": "profile://state/robocasa365-v1",
                    },
                    "max_attempts": 1,
                }
            ],
        },
    )
    assert PROBE.program_case_is_correct(validation, "program", [["ee_pose"]])
    validation["program"]["steps"][0]["version_constraint"] = "*"
    assert not PROBE.program_case_is_correct(validation, "program", [["ee_pose"]])
