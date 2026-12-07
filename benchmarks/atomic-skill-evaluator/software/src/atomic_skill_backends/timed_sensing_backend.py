"""Native FT readings and finite sensing/hold windows from an owned SDK IO."""

from __future__ import annotations

import time

import numpy as np

from omni_atomic_skills import (
    ExecutionObservation,
    PreparedCommand,
    VerificationResult,
    VerificationVerdict,
)

from .simulator_reference import quaternion_matrix, rotation_error


class TimedSensingBackend:
    backend_kind = "native_simulator_sensing"

    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command={"skill": contract.skill_id, "inputs": dict(inputs)},
            metadata={"backend_kind": self.backend_kind, "success_claimed": False},
        )


class TimedSensingEnvironment:
    """IO supplies real packets, raw references, and finite pose-hold steps."""

    def simulation_time_s(self):
        return float(self.io.session.simulator.sim.data.time)

    def __init__(self, io):
        self.io = io

    def execute(self, invocation, context):
        skill = invocation.skill_ref.skill_id
        inputs = dict(invocation.inputs)
        packet = self.io.begin()
        trace = [packet]
        if skill == "P10":
            if inputs["sensor_id"] != self.io.sensor_id:
                return ExecutionObservation(
                    environment_executed=False,
                    error_code="CAPABILITY_UNAVAILABLE",
                    error_message="Requested FT sensor is not registered",
                )
            if inputs["target_frame"] != self.io.sensor_frame:
                return ExecutionObservation(
                    environment_executed=False,
                    error_code="FRAME_UNRESOLVED",
                    error_message=(
                        "This sensor profile measures in its registered site frame"
                    ),
                )
            outputs = {
                "force_n": packet["force_n"],
                "torque_nm": packet["torque_nm"],
                "frame_id": self.io.sensor_frame,
                "captured_at_s": packet["captured_at_s"],
                "bias_version": self.io.bias_version,
            }
        else:
            if skill == "P11" and (
                inputs["sensor_stream_ref"] != self.io.stream_ref
                or any(
                    link != self.io.sensor_link
                    for link in inputs.get("link_filter", [])
                )
            ):
                return ExecutionObservation(
                    environment_executed=False,
                    error_code="CAPABILITY_UNAVAILABLE",
                    error_message=(
                        "Requested contact stream or link filter is not registered"
                    ),
                )
            duration = (
                inputs["window_ms"] / 1000 if skill == "P11" else inputs["duration_s"]
            )
            start = packet["simulation_time_s"]
            while packet["simulation_time_s"] - start < duration - 1e-9:
                packet = self.io.hold_step(trace[0])
                trace.append(packet)
            forces = np.asarray([p["force_n"] for p in trace])
            peak_force = float(np.linalg.norm(forces, axis=1).max())
            if skill == "P11":
                peak = trace[int(np.argmax(np.linalg.norm(forces, axis=1)))]
                contact = peak_force >= inputs["force_threshold_n"]
                normal = (
                    (-np.asarray(peak["force_n"]) / peak_force).tolist()
                    if contact and peak_force > 0
                    else None
                )
                outputs = {
                    "in_contact": contact,
                    "contact_link": self.io.sensor_link if contact else None,
                    "normal": normal,
                    "peak_force_n": peak_force,
                    "confidence": float(
                        np.clip(
                            1
                            - self.io.calibration_noise_n
                            / (abs(peak_force - inputs["force_threshold_n"]) + 1e-6),
                            0,
                            1,
                        )
                    ),
                }
            elif skill == "M06":
                start_pos = np.asarray(trace[0]["ee_pose"][:3])
                start_rot = quaternion_matrix(trace[0]["ee_pose"][3:])
                outputs = {
                    "max_position_drift_m": max(
                        float(np.linalg.norm(np.asarray(p["ee_pose"][:3]) - start_pos))
                        for p in trace
                    ),
                    "max_orientation_drift_rad": max(
                        rotation_error(quaternion_matrix(p["ee_pose"][3:]), start_rot)
                        for p in trace
                    ),
                    "peak_external_force_n": peak_force,
                    "duration_s": packet["simulation_time_s"] - start,
                }
            else:
                raise ValueError("Unsupported timed sensing skill")
        return ExecutionObservation(
            environment_executed=True,
            outputs=outputs,
            signals={
                "done": True,
                "sensor_id": self.io.sensor_id,
                "bias_version": self.io.bias_version,
                "samples": trace,
                "force_measurement": (
                    "native simulated FT sensor after recorded rest calibration"
                ),
            },
            trace=({"stage": "native_sensor_window", "sample_count": len(trace)},),
        )


class TimedSensingVerifier:
    def __init__(self, io):
        self.io = io

    def verify(self, contract, invocation, observation, context):
        skill, inputs, outputs = (
            contract.skill_id,
            invocation.inputs,
            observation.outputs,
        )
        samples = self.io.references
        problems, metrics = [], {}
        if not samples:
            return VerificationResult(
                verdict=VerificationVerdict.INCONCLUSIVE,
                reason="Raw sensor reference is missing",
                independent=False,
            )
        ref_forces = np.asarray([s["force_n"] for s in samples])
        peak_force = float(np.linalg.norm(ref_forces, axis=1).max())
        metrics["raw_sensor_peak_force_n"] = peak_force
        if skill == "P10":
            last = samples[-1]
            for key in ["force_n", "torque_nm"]:
                error = float(np.max(np.abs(np.asarray(outputs[key]) - last[key])))
                metrics["reference_" + key + "_error"] = error
                if error > 1e-6:
                    problems.append(f"{key} differs from raw sensor reference")
            age_ms = (time.time() - outputs["captured_at_s"]) * 1000
            metrics["age_ms"] = age_ms
            if not 0 <= age_ms <= inputs["max_age_ms"]:
                problems.append("FT capture is stale or future dated")
            if (
                outputs["frame_id"] != inputs["target_frame"]
                or outputs["bias_version"] != self.io.bias_version
            ):
                problems.append("Sensor frame or calibration version mismatches")
        elif skill == "P11":
            duration = (
                samples[-1]["simulation_time_s"] - samples[0]["simulation_time_s"]
            )
            metrics["window_duration_s"] = duration
            if duration < inputs["window_ms"] / 1000 - 1e-9:
                problems.append("Contact window ended early")
            geometric_contact = any(s["gripper_external_contacts"] for s in samples)
            expected = peak_force >= inputs["force_threshold_n"]
            if bool(outputs["in_contact"]) != expected:
                problems.append("Contact conclusion differs from raw wrench window")
            if expected and not geometric_contact:
                problems.append("FT threshold fired without raw geometric contact")
            if abs(outputs["peak_force_n"] - peak_force) > 1e-6:
                problems.append("Contact peak force differs from reference")
        else:
            first = samples[0]
            drift = max(
                float(
                    np.linalg.norm(
                        np.asarray(s["ee_position_base_m"])
                        - first["ee_position_base_m"]
                    )
                )
                for s in samples
            )
            angle = max(
                rotation_error(s["ee_rotation_base"], first["ee_rotation_base"])
                for s in samples
            )
            duration = samples[-1]["simulation_time_s"] - first["simulation_time_s"]
            metrics.update(
                reference_drift_m=drift,
                reference_angle_rad=angle,
                held_duration_s=duration,
            )
            if (
                drift > inputs["position_tolerance_m"] + 1e-6
                or angle > inputs["orientation_tolerance_rad"] + 1e-6
            ):
                problems.append("Raw pose drift exceeds requested hold tolerance")
            if (
                peak_force > inputs["max_external_force_n"]
                or duration < inputs["duration_s"] - 1e-9
            ):
                problems.append(
                    "Force limit exceeded or requested hold duration incomplete"
                )
            ages = [
                (sample["received_at_s"] - sample["captured_at_s"]) * 1000
                for sample in samples
            ]
            if any(not 0 <= age <= inputs["max_state_age_ms"] for age in ages):
                problems.append("A held-pose sensor sample was stale or future dated")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Native sensor and independent raw-state window agree",
            verifier_key="catalog64_native_" + skill,
            independent=True,
            criteria={
                "reference_scope": (
                    "separate SDK sensor/raw state paths; shared simulator physics"
                ),
                "physical_robot": False,
                "raw_sample_count": len(samples),
                "bias_version": self.io.bias_version,
                "duration_clock": "simulation_time_s; capture age uses wall clock",
            },
            metrics=metrics,
        )
