"""Run bounded P12 and M01-M04 experiments on an installed RoboCasa SDK."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from atomic_skill_backends.ee_motion_backend import (
    MoveEeLinearVerifier,
    MoveEePoseVerifier,
    MoveEeWaypointsVerifier,
    RoboCasaEEMotionBackend,
    RoboCasaEEMotionEnvironment,
    RotateEeInPlaceVerifier,
    quat_multiply,
    quat_normalize,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.state_backend import (
    RoboCasaStateBackend,
    RoboCasaStateEnvironment,
)
from atomic_skill_backends.verifiers import ReadRobotStateVerifier
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


def run_seed(registry, seed, seed_root, max_steps, records):
    import gymnasium as gym

    env = None
    try:
        env = gym.make(
            "robocasa/ScrubCuttingBoard",
            split="pretrain",
            seed=seed,
            enable_render=True,
            render_gpu_device_id=0,
            camera_heights=256,
            camera_widths=256,
        )
        observation, _ = env.reset(seed=seed)
        zero = {
            key: np.zeros(spec.shape, dtype=np.float32)
            for key, spec in env.action_space.spaces.items()
        }
        observation, *_ = env.step(zero)
        simulator = env.unwrapped.env
        control_freq = float(simulator.control_freq)
        live_observation = dict(observation)
        motion_samples = []
        active_case = "initial"

        def pose():
            return [
                float(x)
                for x in live_observation["state.end_effector_position_relative"]
            ], quat_normalize(live_observation["state.end_effector_rotation_relative"])

        def save_frame(label):
            frame = np.asarray(live_observation["video.robot0_agentview_left"])
            if frame.ndim == 4:
                frame = frame[-1]
            Image.fromarray(frame).save(seed_root / f"{label}.png")

        def stepper(action):
            nonlocal live_observation
            live_observation, *_ = env.step(action)
            position, quaternion = pose()
            motion_samples.append(
                {
                    "case": active_case,
                    "sample": len(motion_samples),
                    "ee_position": position,
                    "ee_quaternion": quaternion.tolist(),
                }
            )
            return live_observation

        runtime = SkillRuntime(
            registry, event_sink=JsonlEventSink(seed_root / "runtime_events.jsonl")
        )
        runtime.register_guard("default", AtomicSemanticGuard())
        state_env = RoboCasaStateEnvironment(
            observation_provider=lambda invocation, context: live_observation
        )
        runtime.register_environment("state", state_env)
        runtime.register_backend("read_robot_state", RoboCasaStateBackend())
        runtime.register_verifier(
            "verify_read_robot_state", ReadRobotStateVerifier(independent=False)
        )
        motion_env = RoboCasaEEMotionEnvironment(
            stepper=stepper,
            observation_provider=lambda: live_observation,
            control_freq=control_freq,
            max_steps=max_steps,
        )
        runtime.register_environment("motion", motion_env)
        for backend, verifier_key, verifier in [
            ("move_ee_linear", "verify_move_ee_linear", MoveEeLinearVerifier()),
            (
                "move_ee_waypoints",
                "verify_move_ee_waypoints",
                MoveEeWaypointsVerifier(),
            ),
            (
                "rotate_ee_in_place",
                "verify_rotate_ee_in_place",
                RotateEeInPlaceVerifier(),
            ),
            ("move_ee_pose", "verify_move_ee_pose", MoveEePoseVerifier()),
        ]:
            runtime.register_backend(backend, RoboCasaEEMotionBackend())
            runtime.register_verifier(verifier_key, verifier)
        capabilities = frozenset(
            {
                "robot_state_provider",
                "transform_tree",
                "arm_cartesian_control",
                "collision_monitor",
            }
        )

        def execute(name, skill, inputs, *, negative=False, expected_code=None):
            nonlocal active_case
            active_case = name
            save_frame(name + "-before")
            start = time.perf_counter()
            result = runtime.execute(
                skill,
                inputs,
                environment_key="state" if skill == "P12" else "motion",
                context=ExecutionContext(
                    episode_id=f"atomic-{seed}-{name}", capabilities=capabilities
                ),
            )
            elapsed = time.perf_counter() - start
            save_frame(name + "-after")
            payload = result.to_dict()
            (seed_root / (name + ".json")).write_text(
                json.dumps(
                    {
                        "inputs": inputs,
                        "evidence_scope": "real_simulator_probe",
                        "fault_injection": negative,
                        "result": payload,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
            )
            outputs = dict(result.outputs)
            signals = dict(result.observation.signals) if result.observation else {}
            verdict = result.verification.verdict.value
            code = result.error_code
            correct = (
                (verdict == "passed")
                if not negative
                else (
                    result.status.value == "failed"
                    and (expected_code is None or code == expected_code)
                )
            )
            row = {
                "seed": seed,
                "case": name,
                "skill": skill,
                "control": negative,
                "expected_behavior_met": correct,
                "status": result.status.value,
                "verdict": verdict,
                "error_code": code,
                "reason": result.verification.reason,
                "duration_wall_s": elapsed,
                "outputs": outputs,
                "signals": signals,
                "independent": result.verification.independent,
                "invocation_id": result.invocation_id,
            }
            records.append(row)
            print(
                json.dumps(
                    {
                        k: row[k]
                        for k in [
                            "seed",
                            "case",
                            "status",
                            "verdict",
                            "expected_behavior_met",
                        ]
                    }
                ),
                flush=True,
            )
            return row

        state_inputs = {
            "robot_id": "robot0",
            "fields": ["ee_pose", "base_pose", "gripper_state"],
            "target_frame": "robot0_base",
            "max_age_ms": 100,
            "verification_profile_ref": "profile://state/robocasa365-v1",
        }
        execute("P12-positive", "P12", state_inputs)
        execute(
            "P12-unsupported",
            "P12",
            {**state_inputs, "fields": ["joint_effort"]},
            negative=True,
            expected_code="CAPABILITY_UNAVAILABLE",
        )
        execute(
            "P12-frame",
            "P12",
            {**state_inputs, "target_frame": "unresolved_frame"},
            negative=True,
            expected_code="FRAME_UNRESOLVED",
        )
        original_provider = state_env.observation_provider
        state_env.observation_provider = lambda invocation, context: {
            k: v for k, v in live_observation.items() if k != "state.gripper_qpos"
        }
        execute(
            "P12-missing",
            "P12",
            state_inputs,
            negative=True,
            expected_code="SENSOR_STALE",
        )
        state_env.observation_provider = original_provider
        state_env.clock = lambda: time.time() - 1.0
        execute("P12-stale", "P12", state_inputs, negative=True)
        state_env.clock = time.time

        def rotated(quaternion, angle):
            delta = np.array([0, 0, np.sin(angle / 2), np.cos(angle / 2)])
            return quat_normalize(quat_multiply(delta, quaternion)).tolist()

        position, quaternion = pose()
        linear_inputs = {
            "target_mode": "absolute_position",
            "target_position": (np.asarray(position) + [0.03, 0.01, 0]).tolist(),
            "frame_id": "robot0_base",
            "speed_mps": 0.1,
            "position_tolerance_m": 0.008,
            "orientation_mode": "hold",
            "orientation_tolerance_rad": 0.08,
            "lateral_tolerance_m": 0.015,
            "verification_profile_ref": "profile://motion/linear-v1",
        }
        execute("M01-linear", "M01", linear_inputs)
        position, quaternion = pose()
        execute(
            "M02-waypoints",
            "M02",
            {
                "waypoints": [
                    [*(np.asarray(position) + [0.02, 0.01, 0]), *quaternion],
                    [*position, *quaternion],
                ],
                "frame_id": "robot0_base",
                "speed_mps": 0.1,
                "waypoint_tolerance_m": 0.008,
                "stop_at_each": True,
                "verification_profile_ref": "profile://motion/waypoints-v1",
            },
        )
        position, quaternion = pose()
        execute(
            "M03-rotate",
            "M03",
            {
                "target_orientation": rotated(quaternion, 0.25),
                "frame_id": "robot0_base",
                "angular_speed_radps": 0.4,
                "orientation_tolerance_rad": 0.05,
                "position_hold_tolerance_m": 0.01,
                "verification_profile_ref": "profile://motion/rotate-v1",
            },
        )
        position, quaternion = pose()
        execute(
            "M04-pose",
            "M04",
            {
                "target_pose": [
                    *(np.asarray(position) + [-0.02, -0.01, -0.01]),
                    *rotated(quaternion, -0.15),
                ],
                "frame_id": "robot0_base",
                "max_linear_speed_mps": 0.1,
                "max_angular_speed_radps": 0.4,
                "position_tolerance_m": 0.008,
                "orientation_tolerance_rad": 0.05,
                "verification_profile_ref": "profile://motion/pose-v1",
            },
        )
        execute(
            "M01-frame",
            "M01",
            {**linear_inputs, "frame_id": "world"},
            negative=True,
            expected_code="FRAME_UNRESOLVED",
        )
        position, _ = pose()
        motion_env.max_steps = 2
        execute(
            "M01-budget",
            "M01",
            {
                **linear_inputs,
                "target_position": (np.asarray(position) + [0.1, 0, 0]).tolist(),
            },
            negative=True,
        )
        (seed_root / "motion_samples.json").write_text(
            json.dumps(motion_samples, indent=2) + "\n"
        )
        (seed_root / "environment.json").write_text(
            json.dumps(
                {
                    "control_freq": control_freq,
                    "state_keys": [k for k in observation if k.startswith("state.")],
                    "full_task_success": bool(simulator._check_success()),
                    "purpose": "atomic_probe_only",
                },
                indent=2,
            )
            + "\n"
        )
    finally:
        if env is not None:
            env.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument("--max-steps", type=int, default=160)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Output already exists; choose a new experiment directory")
    args.output.mkdir(parents=True)

    import robocasa
    import robosuite

    catalog = args.project / "catalogs/v2.2/atomic_skills.json"
    registry = SkillRegistry.load_json_files([catalog])
    identity = {
        "task": "robocasa/ScrubCuttingBoard",
        "split": "pretrain",
        "seeds": args.seeds,
        "motion_step_budget": args.max_steps,
        "evidence_scope": "real_simulator_probe",
        "physical_robot": False,
        "verification_independent": False,
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "robocasa_source": robocasa.__file__,
        "robosuite_source": robosuite.__file__,
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "catalog_sha256": hashlib.sha256(catalog.read_bytes()).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "motion_backend_sha256": hashlib.sha256(
            (
                args.project / "src/atomic_skill_backends/ee_motion_backend.py"
            ).read_bytes()
        ).hexdigest(),
        "unified_imported": "luban" in sys.modules,
    }
    (args.output / "protocol.json").write_text(
        json.dumps(identity, ensure_ascii=False, indent=2) + "\n"
    )
    records = []
    failures = []
    for seed in args.seeds:
        seed_root = args.output / f"seed-{seed}"
        seed_root.mkdir()
        print(f"START seed={seed}", flush=True)
        try:
            run_seed(registry, seed, seed_root, args.max_steps, records)
        except Exception as exc:
            failures.append(
                {"seed": seed, "type": type(exc).__name__, "error": str(exc)}
            )
            print(f"SEED ERROR {seed}: {type(exc).__name__}: {exc}", flush=True)

    summary = {
        "protocol": identity,
        "records": records,
        "infrastructure_errors": failures,
        "case_count": len(records),
        "positive_count": sum(not x["control"] for x in records),
        "positive_passed": sum(
            not x["control"] and x["expected_behavior_met"] for x in records
        ),
        "control_count": sum(x["control"] for x in records),
        "controls_correct": sum(
            x["control"] and x["expected_behavior_met"] for x in records
        ),
        "status_counts": dict(Counter(x["status"] for x in records)),
        "unified_imported": "luban" in sys.modules,
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    with (args.output / "results.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as stream:
        fields = [
            "seed",
            "case",
            "skill",
            "control",
            "expected_behavior_met",
            "status",
            "verdict",
            "error_code",
            "duration_wall_s",
            "reason",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    print(
        json.dumps(
            {
                k: summary[k]
                for k in [
                    "case_count",
                    "positive_passed",
                    "positive_count",
                    "controls_correct",
                    "control_count",
                    "infrastructure_errors",
                ]
            }
        ),
        flush=True,
    )
    return 2 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
