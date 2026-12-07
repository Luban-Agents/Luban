from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from atomic_skill_backends.simulator_reference import (
    SimulatorReferenceVerifier,
    matrix_quaternion,
    quaternion_matrix,
    rotation_error,
)
from omni_atomic_skills import ExecutionObservation, VerificationVerdict


def test_reference_rotation_handles_quaternion_sign_and_quarter_turn():
    rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    assert matrix_quaternion(rotation) == pytest.approx([0, 0, 2**-0.5, 2**-0.5])
    assert np.allclose(quaternion_matrix([0, 0, 2**-0.5, 2**-0.5]), rotation)
    assert rotation_error(rotation, np.eye(3)) == pytest.approx(np.pi / 2)


@pytest.mark.parametrize("corrupt", [False, True])
def test_direct_reference_rejects_wrong_wrapped_state(corrupt):
    captured = time.time()
    reference = {
        "sample_id": "step-1",
        "captured_at_s": captured,
        "ee_position_base_m": [1, 2, 3],
        "ee_rotation_base": np.eye(3).tolist(),
        "gripper_qpos": [0.02, -0.02],
    }
    observation = ExecutionObservation(
        environment_executed=True,
        outputs={
            "ee_pose": [1.1 if corrupt else 1, 2, 3, 0, 0, 0, 1],
            "robot_id": "robot0",
            "frame_id": "robot0_base",
            "captured_at_s": captured,
        },
        signals={"sample_id": "step-1", "sync_error_ms": 0},
    )
    result = SimulatorReferenceVerifier(lambda: reference, lambda: []).verify(
        SimpleNamespace(skill_id="P12"),
        SimpleNamespace(
            inputs={
                "fields": ["ee_pose"],
                "target_frame": "robot0_base",
                "max_age_ms": 1000,
            }
        ),
        observation,
        None,
    )
    assert result.verdict is (
        VerificationVerdict.FAILED if corrupt else VerificationVerdict.PASSED
    )
    assert result.criteria["independent_physical_sensor"] is False
    assert result.criteria["visual_6d_pose_verified"] is False
