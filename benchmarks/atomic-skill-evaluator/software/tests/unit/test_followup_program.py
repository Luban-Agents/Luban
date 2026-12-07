from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture
def api_module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("run_followup_api")


def test_program_spatial_budget_covers_the_whole_sequence(api_module):
    calls = []
    session = SimpleNamespace(
        reference={"ee_position_base_m": [0, 0, 0], "ee_rotation_base": np.eye(3)},
        execute=lambda *args, **kwargs: calls.append(args),
    )
    runner = api_module.BoundedProgramRunner(session, {})
    inputs = {
        "target_mode": "relative_translation",
        "distance_m": 0.1,
        "frame_id": "robot0_base",
        "speed_mps": 0.1,
    }
    runner.run("M01", inputs, version_constraint="==2.2.0", context=None)
    with pytest.raises(ValueError, match="spatial execution budget"):
        runner.run("M01", inputs, version_constraint="==2.2.0", context=None)
    assert len(calls) == 1


def test_succeeded_steps_do_not_replace_the_requested_program_goal(api_module):
    session = SimpleNamespace(reference={"ee_position_base_m": [0, 0, 0]})
    result = SimpleNamespace(
        success=True,
        step_results=[
            SimpleNamespace(
                result=SimpleNamespace(
                    skill_ref=SimpleNamespace(skill_id="P12"),
                    outputs={"ee_pose": [0, 0, 0, 0, 0, 0, 1], "frame_id": "world"},
                )
            )
        ],
    )
    goal = api_module.program_goal(
        {"fields": ["base_pose"], "frame": "world"}, session, result
    )
    assert goal["passed"] is False


def test_api_budget_rejects_a_request_before_transmission(api_module, tmp_path):
    path = tmp_path / "api.json"
    path.write_text(json.dumps({"limit": 1, "used": 0}))
    assert api_module.reserve_api(path) == 1
    with pytest.raises(ValueError, match="budget exhausted"):
        api_module.reserve_api(path)


def test_fault_control_cannot_pass_because_of_an_unrelated_infrastructure_error(
    monkeypatch,
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = importlib.import_module("run_followup_motion")
    assert (
        module.control_behavior_correct(
            {"id": "p12-stale", "fault": "stale"},
            {"status": "infrastructure_error", "error_code": "CAPABILITY_UNAVAILABLE"},
        )
        is False
    )
