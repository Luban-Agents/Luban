from __future__ import annotations

import numpy as np

from atomic_skill_backends.bullet_interaction_backend import (
    pose_transform,
    transform_pose,
)


def test_registered_grasp_transform_preserves_object_pose_under_a_new_ee_pose():
    initial_ee = pose_transform([0.4, 0.1, 0.5, 0, 0, 0, 1])
    initial_object = pose_transform([0.41, 0.1, 0.48, 0, 0, 0, 1])
    grasp = np.linalg.inv(initial_ee) @ initial_object
    next_ee = pose_transform([0.45, 0.1, 0.55, 0, 0, 0, 1])
    result = transform_pose(next_ee @ grasp)
    assert np.allclose(result, [0.46, 0.1, 0.53, 0, 0, 0, 1])
