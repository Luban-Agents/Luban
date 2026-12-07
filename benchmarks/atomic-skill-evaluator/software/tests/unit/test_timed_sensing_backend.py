from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np

from atomic_skill_backends.timed_sensing_backend import (
    TimedSensingEnvironment,
    TimedSensingVerifier,
)
from omni_atomic_skills import VerificationVerdict


class WindowIO:
    sensor_id = "ft://test"
    sensor_frame = "sensor-site"
    sensor_link = "gripper"
    stream_ref = "stream://test"
    bias_version = "calibrated-test"
    calibration_noise_n = 0.001

    def __init__(self):
        self.step_index = 0
        self.references = []

    def sample(self):
        position = [0.01 if self.step_index == 1 else 0.0, 0, 0]
        now = time.time()
        packet = {
            "force_n": [0, 0, 0],
            "torque_nm": [0, 0, 0],
            "ee_pose": [*position, 0, 0, 0, 1],
            "simulation_time_s": self.step_index * 0.1,
            "captured_at_s": now,
            "received_at_s": now,
        }
        self.references.append(
            {
                **packet,
                "ee_position_base_m": position,
                "ee_rotation_base": np.eye(3).tolist(),
                "gripper_external_contacts": [],
            }
        )
        return packet

    def begin(self):
        return self.sample()

    def hold_step(self, start):
        self.step_index += 1
        return self.sample()


def invocation(skill, inputs):
    return SimpleNamespace(skill_ref=SimpleNamespace(skill_id=skill), inputs=inputs)


def test_hold_rejects_intermediate_drift_even_when_endpoints_match():
    io = WindowIO()
    inputs = {
        "duration_s": 0.2,
        "position_tolerance_m": 0.004,
        "orientation_tolerance_rad": 0.04,
        "max_external_force_n": 1,
        "max_state_age_ms": 1000,
    }
    call = invocation("M06", inputs)
    obs = TimedSensingEnvironment(io).execute(call, None)
    assert obs.outputs["max_position_drift_m"] == 0.01
    assert obs.outputs["duration_s"] == 0.2
    result = TimedSensingVerifier(io).verify(
        SimpleNamespace(skill_id="M06"), call, obs, None
    )
    assert result.verdict is VerificationVerdict.FAILED


def test_contact_false_consumes_the_entire_window_and_keeps_null_normal():
    io = WindowIO()
    call = invocation(
        "P11",
        {
            "sensor_stream_ref": io.stream_ref,
            "window_ms": 200,
            "force_threshold_n": 1,
            "link_filter": [io.sensor_link],
        },
    )
    obs = TimedSensingEnvironment(io).execute(call, None)
    assert io.step_index == 2
    assert obs.outputs["in_contact"] is False
    assert obs.outputs["normal"] is None
    assert (
        TimedSensingVerifier(io)
        .verify(SimpleNamespace(skill_id="P11"), call, obs, None)
        .verdict
        is VerificationVerdict.PASSED
    )


def test_unregistered_ft_frame_fails_before_execution():
    io = WindowIO()
    call = invocation(
        "P10",
        {
            "sensor_id": io.sensor_id,
            "target_frame": "unknown-frame",
            "max_age_ms": 1000,
        },
    )
    obs = TimedSensingEnvironment(io).execute(call, None)
    assert not obs.environment_executed
    assert obs.error_code == "FRAME_UNRESOLVED"
