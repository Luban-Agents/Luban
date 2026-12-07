"""Run P10/P11/M06 against the pinned real RoboCasa FT and pose channels."""

from __future__ import annotations

import argparse
import json
import time
from hashlib import sha256
from pathlib import Path

import numpy as np
from followup_support import CAPABILITIES, ProbeSession, reserve_skill_call, save_json

from atomic_skill_backends.ee_motion_backend import (
    POS_STEP_M,
    ROT_STEP_RAD,
    quat_error_axis_angle,
)
from atomic_skill_backends.timed_sensing_backend import (
    TimedSensingBackend,
    TimedSensingEnvironment,
    TimedSensingVerifier,
)
from omni_atomic_skills import ExecutionContext


class NativeSensorIO:
    def __init__(self, session):
        self.session = session
        self.robot = session.simulator.robots[0]
        self.arm = self.robot.arms[0]
        model = session.simulator.sim.model
        self.sensor_id = "ft://robot0/right"
        self.stream_ref = "stream://catalog64/robot0/right/ft"
        self.sensor_link = self.robot.gripper[self.arm].root_body
        self.sensor_indices = {}
        for kind in ["force", "torque"]:
            name = self.robot.gripper[self.arm].important_sensors[kind + "_ee"]
            index = model.sensor_name2id(name)
            self.sensor_indices[kind] = index
        site = int(model.sensor_objid[self.sensor_indices["force"]])
        self.sensor_frame = model.site_id2name(site)
        self.bias = np.zeros(6)
        self.bias_version = "uncalibrated"
        self.calibration_noise_n = 0.0
        self.references = []

    def raw_wrench(self):
        model, data = self.session.simulator.sim.model, self.session.simulator.sim.data
        values = []
        for kind in ["force", "torque"]:
            index = self.sensor_indices[kind]
            start, length = int(model.sensor_adr[index]), int(model.sensor_dim[index])
            values.extend(np.asarray(data.sensordata[start : start + length]).tolist())
        return np.asarray(values)

    def calibrate(self):
        samples = []
        first = self.packet(record=False)
        for _ in range(40):
            self.advance(first)
            samples.append(self.raw_wrench().tolist())
        values = np.asarray(samples)
        self.bias = values[-20:].mean(axis=0)
        self.calibration_noise_n = float(np.linalg.norm(values[-20:, :3].std(axis=0)))
        calibration = {
            "samples": samples,
            "bias": self.bias.tolist(),
            "force_noise_rms_n": self.calibration_noise_n,
            "method": "stationary simulated wrist baseline; includes gravity load",
            "sensor_frame": self.sensor_frame,
            "sensor_indices": self.sensor_indices,
        }
        self.bias_version = (
            "rest-baseline-"
            + sha256(json.dumps(calibration, sort_keys=True).encode()).hexdigest()[:16]
        )
        save_json(
            self.session.output / "ft_calibration.json",
            {**calibration, "bias_version": self.bias_version},
        )

    def packet(self, *, record=True):
        s = self.session
        force = np.asarray(self.robot.ee_force[self.arm]) - self.bias[:3]
        torque = np.asarray(self.robot.ee_torque[self.arm]) - self.bias[3:]
        reference = dict(s.reference)
        direct = self.raw_wrench() - self.bias
        contacts = [
            pair
            for pair in reference["external_robot_contacts"]
            if any(name.startswith("gripper0_") for name in pair)
        ]
        if record:
            self.references.append(
                {
                    **reference,
                    "force_n": direct[:3].tolist(),
                    "torque_nm": direct[3:].tolist(),
                    "gripper_external_contacts": contacts,
                    "received_at_s": time.time(),
                }
            )
        return {
            "force_n": force.tolist(),
            "torque_nm": torque.tolist(),
            "ee_pose": [
                *np.asarray(
                    s.observation["state.end_effector_position_relative"]
                ).tolist(),
                *np.asarray(
                    s.observation["state.end_effector_rotation_relative"]
                ).tolist(),
            ],
            "captured_at_s": s.metadata["captured_at_s"],
            "received_at_s": time.time(),
            "simulation_time_s": reference["simulation_time_s"],
        }

    def begin(self):
        self.session.begin()
        # A prior call can spend wall time writing artifacts. Acquire a fresh
        # physical observation before starting the next sensor window.
        self.session.step(self.session.zero_action)
        self.references = []
        return self.packet()

    def advance(self, start):
        s = self.session
        position = np.asarray(s.observation["state.end_effector_position_relative"])
        quaternion = np.asarray(s.observation["state.end_effector_rotation_relative"])
        delta = np.asarray(start["ee_pose"][:3]) - position
        rot = quat_error_axis_angle(np.asarray(start["ee_pose"][3:]), quaternion)
        dt = 1 / s.simulator.control_freq
        if np.linalg.norm(delta) > 0.01 * dt:
            delta *= 0.01 * dt / np.linalg.norm(delta)
        if np.linalg.norm(rot) > 0.1 * dt:
            rot *= 0.1 * dt / np.linalg.norm(rot)
        action = {key: value.copy() for key, value in s.zero_action.items()}
        action["action.end_effector_position"] = (delta / POS_STEP_M).astype(np.float32)
        action["action.end_effector_rotation"] = (rot / ROT_STEP_RAD).astype(np.float32)
        s.step(action)

    def hold_step(self, start):
        self.advance(start)
        return self.packet()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[32])
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for seed in args.seeds:
        session = ProbeSession(
            args.project,
            args.output / f"seed-{seed}",
            args.budget,
            seed=seed,
            deterministic_initialization=True,
        )
        try:
            io = NativeSensorIO(session)
            io.calibrate()
            env, verifier = TimedSensingEnvironment(io), TimedSensingVerifier(io)
            context = ExecutionContext(
                episode_id=session.episode_id,
                capabilities=CAPABILITIES | {"force_torque_sensor", "contact_detector"},
            )
            runtime = session.runtime
            runtime.register_environment("timed_sensing", env)
            for skill in ["P10", "P11", "M06"]:
                contract = runtime.registry.resolve(skill)
                runtime.register_backend(
                    contract.executor.adapter_key, TimedSensingBackend()
                )
                runtime.register_verifier(contract.verifier.adapter_key, verifier)
            common = {"verification_profile_ref": "profile://catalog64/native-ft-v1"}
            cases = [
                (
                    "P10",
                    "read-ft",
                    {
                        **common,
                        "sensor_id": io.sensor_id,
                        "target_frame": io.sensor_frame,
                        "max_age_ms": 1000,
                    },
                ),
                (
                    "P11",
                    "no-contact-window",
                    {
                        **common,
                        "sensor_stream_ref": io.stream_ref,
                        "window_ms": 1000,
                        "force_threshold_n": 1.0,
                        "link_filter": [io.sensor_link],
                    },
                ),
                (
                    "M06",
                    "hold-two-seconds",
                    {
                        **common,
                        "duration_s": 2.0,
                        "position_tolerance_m": 0.004,
                        "orientation_tolerance_rad": 0.04,
                        "max_external_force_n": 15.0,
                        "max_state_age_ms": 1000,
                    },
                ),
                (
                    "P10",
                    "missing-sensor-control",
                    {
                        **common,
                        "sensor_id": "ft://missing",
                        "target_frame": io.sensor_frame,
                        "max_age_ms": 1000,
                    },
                ),
            ]
            for skill, name, inputs in cases:
                call_id = reserve_skill_call(args.budget)
                result = runtime.execute(
                    skill,
                    inputs,
                    context=context,
                    version_constraint="==2.2.0",
                    environment_key="timed_sensing",
                )
                record = {
                    "seed": seed,
                    "skill": skill,
                    "case": name,
                    "call_id": call_id,
                    "inputs": inputs,
                    "result": result.to_dict(),
                    "raw_sensor_reference": io.references,
                    "artifact_directory": str(session.output),
                }
                records.append(record)
                save_json(session.output / f"{name}.json", record)
                save_json(args.output / "partial_summary.json", {"records": records})
                print(
                    json.dumps(
                        {
                            "seed": seed,
                            "skill": skill,
                            "case": name,
                            "status": result.status.value,
                            "reason": result.verification.reason,
                        }
                    ),
                    flush=True,
                )
        finally:
            session.close()
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "complete": True,
            "scope": "real SDK FT and pose windows; shared physics oracle",
        },
    )


if __name__ == "__main__":
    main()
