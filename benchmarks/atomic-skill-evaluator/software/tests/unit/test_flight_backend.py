from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np

from atomic_skill_backends.flight_backend import FlightEnvironment, FlightVerifier
from omni_atomic_skills import ExecutionObservation, VerificationVerdict


def test_geofence_checks_rotors_when_centre_remains_inside():
    plant = SimpleNamespace(
        envelope_corners=np.array([[-0.06, -0.06, -0.02], [0.06, 0.06, 0.02]])
    )
    env = FlightEnvironment(plant)
    env.active_skill = "F03"
    now = time.time()
    env.references = [
        {
            "time_s": 0,
            "raw_position_m": [1.99, 0, 1],
            "full_envelope_bounds_m": [[1.93, -0.06, 0.98], [2.05, 0.06, 1.02]],
            "raw_velocity_mps": [0, 0, 0],
            "contacts": [],
            "observed_clearance_m": 1,
            "captured_at_s": now,
            "control_heartbeat_at_s": now,
        }
    ]
    inputs = {
        "max_speed_mps": 1,
        "max_acceleration_mps2": 4,
        "max_jerk_mps3": 300,
        "min_obstacle_clearance_m": 0.05,
        "max_state_age_ms": 1000,
    }
    assert "full_envelope_geofence" in env.safety_metrics(inputs)["violations"]
    row = env.references[0]
    row["raw_position_m"] = [0, 0, 0.01]
    row["full_envelope_bounds_m"] = [[-0.06, -0.06, -0.02], [0.06, 0.06, 0.03]]
    assert "full_envelope_geofence" in env.safety_metrics(inputs)["violations"]
    env.active_skill = "F02"
    assert "full_envelope_geofence" not in env.safety_metrics(inputs)["violations"]


def test_trajectory_verifier_rejects_excursion_despite_perfect_endpoint_report():
    now = time.time()
    rows = [
        {
            "time_s": t,
            "raw_position_m": p,
            "raw_quaternion_xyzw": [0, 0, 0, 1],
            "raw_velocity_mps": [0, 0, 0],
            "captured_at_s": now,
            "energy_reserve_fraction": 0.9,
        }
        for t, p in [(0, [0, 0, 1]), (1, [0.5, 0, 1]), (2, [0, 0, 1])]
    ]
    env = SimpleNamespace(
        references=rows,
        plant=SimpleNamespace(
            step_period=0.01,
            env=SimpleNamespace(getEulerFromQuaternion=lambda q: [0, 0, 0]),
        ),
    )
    inputs = {
        "trajectory": [
            {"time_from_start_s": 0, "position_m": [0, 0, 1], "yaw_rad": 0},
            {"time_from_start_s": 2, "position_m": [0, 0, 1], "yaw_rad": 0},
        ],
        "max_tracking_error_m": 0.1,
        "max_time_error_s": 0.1,
        "settle_time_s": 0.1,
        "yaw_tolerance_rad": 0.04,
        "max_duration_s": 10,
    }
    observation = ExecutionObservation(
        environment_executed=True,
        outputs={"max_tracking_error_m": 0, "max_time_error_s": 0},
        signals={"safety": {"violations": []}, "settled_duration_s": 0.5},
    )
    result = FlightVerifier(env).verify(
        SimpleNamespace(skill_id="F05"),
        SimpleNamespace(inputs=inputs),
        observation,
        None,
    )
    assert result.verdict is VerificationVerdict.FAILED
    assert "trajectory_tracking" in result.reason


def test_landing_verifier_rejects_stationary_low_hover_without_contact():
    rows = [
        {
            "time_s": t,
            "raw_position_m": [0, 0, 0.05],
            "raw_quaternion_xyzw": [0, 0, 0, 1],
            "raw_velocity_mps": [0, 0, 0],
            "contacts": [],
            "armed": True,
            "captured_at_s": time.time(),
            "energy_reserve_fraction": 0.9,
        }
        for t in (0, 0.5, 1.0)
    ]
    env = SimpleNamespace(
        references=rows,
        plant=SimpleNamespace(
            env=SimpleNamespace(getEulerFromQuaternion=lambda q: [0, 0, 0])
        ),
    )
    result = FlightVerifier(env).verify(
        SimpleNamespace(skill_id="F02"),
        SimpleNamespace(
            inputs={
                "touchdown_speed_limit_mps": 0.08,
                "xy_tolerance_m": 0.08,
                "landed_confirm_s": 0.5,
                "max_descent_rate_mps": 0.12,
                "max_duration_s": 10,
            }
        ),
        ExecutionObservation(
            environment_executed=True,
            outputs={"landed_confirmed": True},
            signals={
                "safety": {"violations": []},
                "handoff": {
                    "outer_commands_during_handoff": 0,
                    "duration_s": 0.25,
                    "armed_after": False,
                },
            },
        ),
        None,
    )
    assert result.verdict is VerificationVerdict.FAILED
    assert "continuous_landed_confirmation" in result.reason
