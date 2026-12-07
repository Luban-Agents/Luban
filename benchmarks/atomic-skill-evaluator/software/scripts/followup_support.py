"""Shared real-simulator capture and bounded execution for this experiment."""

from __future__ import annotations

import fcntl
import json
import random
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from atomic_skill_backends.ee_motion_backend import (
    RoboCasaEEMotionBackend,
    RoboCasaEEMotionEnvironment,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.simulator_reference import (
    SimulatorReferenceVerifier,
    matrix_quaternion,
    quaternion_matrix,
    read_raw_reference,
)
from atomic_skill_backends.state_backend import (
    RoboCasaStateBackend,
    RoboCasaStateEnvironment,
)
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)

CAPABILITIES = frozenset(
    {
        "robot_state_provider",
        "transform_tree",
        "arm_cartesian_control",
        "collision_monitor",
    }
)


def save_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


def reserve_skill_call(path: Path) -> int:
    with path.open("r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        ledger = json.load(stream)
        if ledger["used"] >= ledger["limit"]:
            raise ValueError("Actual skill invocation budget exhausted")
        ledger["used"] += 1
        stream.seek(0)
        stream.truncate()
        json.dump(ledger, stream, indent=2)
        stream.write("\n")
        stream.flush()
        return ledger["used"]


def state_inputs(frame: str = "robot0_base") -> dict[str, Any]:
    return {
        "robot_id": "robot0",
        "fields": ["ee_pose", "base_pose", "gripper_state"],
        "target_frame": frame,
        "max_age_ms": 1000,
        "verification_profile_ref": "profile://followup/simulator-reference-v1",
    }


def motion_inputs(spec: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any]:
    skill = spec["skill"]
    position = np.array(reference["ee_position_base_m"])
    rotation = np.array(reference["ee_rotation_base"])
    axis = np.array(spec.get("axis", [0, 0, 1]), dtype=float)
    axis /= np.linalg.norm(axis)
    angle = float(spec.get("angle", 0.25))
    delta_quaternion = [*(axis * np.sin(angle / 2)).tolist(), float(np.cos(angle / 2))]
    target_quaternion = matrix_quaternion(
        quaternion_matrix(delta_quaternion) @ rotation
    )
    common = {
        "frame_id": spec.get("frame_id", "robot0_base"),
        "verification_profile_ref": "profile://followup/simulator-reference-v1",
    }
    tolerance = spec.get("tolerance", 0.004)
    if skill == "M01":
        return {
            **common,
            "target_mode": "relative_translation",
            "direction": spec.get("direction", [1, 0, 0]),
            "distance_m": spec.get("distance", 0.03),
            "speed_mps": spec.get("speed", 0.1),
            "position_tolerance_m": tolerance,
            "lateral_tolerance_m": 0.012,
            "orientation_mode": "hold",
            "orientation_tolerance_rad": 0.05,
        }
    if skill == "M03":
        return {
            **common,
            "target_orientation": target_quaternion,
            "angular_speed_radps": 0.4,
            "orientation_tolerance_rad": 0.04,
            "position_hold_tolerance_m": 0.012,
        }
    if skill == "M02":
        return {
            **common,
            "waypoints": [
                [*(position + delta).tolist(), *matrix_quaternion(rotation)]
                for delta in spec.get(
                    "waypoints", [[0.03, 0, 0], [0.03, 0.02, 0], [0, 0, 0]]
                )
            ],
            "speed_mps": 0.08,
            "waypoint_tolerance_m": tolerance,
            "stop_at_each": True,
        }
    return {
        **common,
        "target_pose": [
            *(position + spec.get("delta", [0.03, 0.01, 0])).tolist(),
            *target_quaternion,
        ],
        "max_linear_speed_mps": 0.1,
        "max_angular_speed_radps": 0.4,
        "position_tolerance_m": tolerance,
        "orientation_tolerance_rad": 0.04,
    }


class ProbeSession:
    """One episode owns the SDK; execution and the raw-state oracle stay separate."""

    def __init__(
        self,
        project: Path,
        output: Path,
        budget: Path,
        *,
        seed: int,
        max_steps: int = 240,
        task: str = "robocasa/ScrubCuttingBoard",
        hold_position_during_rotation: bool = False,
        deterministic_initialization: bool = False,
    ) -> None:
        if deterministic_initialization:
            random.seed(seed)
            np.random.seed(seed)
        import gymnasium as gym
        import robocasa  # noqa: F401 - registers the pinned SDK tasks

        self.output, self.budget = output, budget
        output.mkdir(parents=True, exist_ok=False)
        self.episode_id = (
            output.resolve().relative_to(budget.parent.resolve()).as_posix()
        )
        self.sample_index = 0
        self.env = gym.make(
            task,
            split="pretrain",
            seed=seed,
            enable_render=True,
            render_gpu_device_id=0,
            camera_heights=256,
            camera_widths=256,
        )
        self.simulator = self.env.unwrapped.env
        if deterministic_initialization:
            # Seeding does not reset every sampler and controller in this SDK.
            # Exact pairing additionally restores a common initial snapshot.
            self.simulator.rng.bit_generator.state = np.random.default_rng(
                seed
            ).bit_generator.state
            self.observation, _ = self.env.reset()
        else:
            self.observation, _ = self.env.reset(seed=seed)
        from atomic_skill_backends.robustness import apply_mujoco_dynamics

        self.perturbation = apply_mujoco_dynamics(
            self.simulator.sim.model, self.simulator.sim.data, "sdk", seed
        )
        self.zero_action = {
            key: np.zeros(spec.shape, dtype=np.float32)
            for key, spec in self.env.action_space.spaces.items()
        }
        self.trajectory: list[dict[str, Any]] = []
        self.actions: list[dict[str, Any]] = []
        self.deadline = time.monotonic() + 300
        self.episode_deadline = self.deadline
        self.step(self.zero_action)
        self.initial_reference = dict(self.reference)
        self.trajectory = [self.reference]
        registry = SkillRegistry.load_json_files(
            [project / "catalogs/v2.2/atomic_skills.json"]
        )
        self.runtime = SkillRuntime(
            registry, event_sink=JsonlEventSink(output / "runtime_events.jsonl")
        )
        self.context = ExecutionContext(
            episode_id=self.episode_id, capabilities=CAPABILITIES
        )
        self.runtime.register_guard("default", AtomicSemanticGuard())
        self.runtime.register_backend("read_robot_state", RoboCasaStateBackend())
        self.runtime.register_environment(
            "state",
            RoboCasaStateEnvironment(
                observation_provider=lambda invocation, context: self.begin(),
                sample_metadata_provider=lambda: self.metadata,
                simulation_clock=lambda: float(self.simulator.sim.data.time),
            ),
        )
        self.motion = RoboCasaEEMotionEnvironment(
            stepper=self.step,
            observation_provider=self.begin,
            control_freq=float(self.simulator.control_freq),
            max_steps=max_steps,
            hold_position_during_rotation=hold_position_during_rotation,
            simulation_clock=lambda: float(self.simulator.sim.data.time),
        )
        self.runtime.register_environment("motion", self.motion)
        oracle = SimulatorReferenceVerifier(
            lambda: self.reference, lambda: self.trajectory
        )
        for backend, verifier in [
            ("read_robot_state", "verify_read_robot_state"),
            ("move_ee_linear", "verify_move_ee_linear"),
            ("move_ee_waypoints", "verify_move_ee_waypoints"),
            ("rotate_ee_in_place", "verify_rotate_ee_in_place"),
            ("move_ee_pose", "verify_move_ee_pose"),
        ]:
            if backend != "read_robot_state":
                self.runtime.register_backend(backend, RoboCasaEEMotionBackend())
            self.runtime.register_verifier(verifier, oracle)
        self.save_frame("before")
        save_json(output / "initial_reference.json", self.reference)
        save_json(
            output / "protocol.json",
            {
                "task": task,
                "seed": seed,
                "max_steps": max_steps,
                "control_freq": float(self.simulator.control_freq),
                "evidence_scope": "real_simulator_with_raw_reference",
                "physical_robot": False,
                "deterministic_initialization": deterministic_initialization,
                "orientation_convention": (
                    "grip site position; SDK eef body orientation"
                ),
            },
        )

    def begin(self):
        self.trajectory = [self.reference]
        self.actions = []
        self.deadline = min(self.episode_deadline, time.monotonic() + 300)
        return self.observation

    def physics_snapshot(self):
        """Store pairing state without relying on the wrapped EE observation."""
        from hashlib import sha256

        data = self.simulator.sim.data
        state = {
            "qpos": np.asarray(data.qpos).tolist(),
            "qvel": np.asarray(data.qvel).tolist(),
            "act": np.asarray(data.act).tolist(),
            "simulation_time_s": float(data.time),
            "model_xml_sha256": sha256(
                self.simulator.model.get_xml().encode()
            ).hexdigest(),
        }
        state["state_sha256"] = sha256(
            json.dumps(state, sort_keys=True).encode()
        ).hexdigest()
        return state

    def export_initial_snapshot(self, directory, label):
        """Save a common real input state, not an execution outcome replay."""
        from hashlib import sha256

        directory.mkdir(parents=True, exist_ok=True)
        xml = self.simulator.model.get_xml()
        xml_hash = sha256(xml.encode()).hexdigest()
        xml_path = directory / ("model-" + xml_hash + ".xml")
        if not xml_path.exists():
            xml_path.write_text(xml)
        data = self.simulator.sim.data
        robot = self.simulator.robots[0]
        payload = {
            "model_xml_ref": str(xml_path),
            "model_xml_sha256": xml_hash,
            "flat_state": self.simulator.sim.get_state().flatten().tolist(),
            "qacc_warmstart": np.asarray(data.qacc_warmstart).tolist(),
            "ctrl": np.asarray(data.ctrl).tolist(),
            "qfrc_applied": np.asarray(data.qfrc_applied).tolist(),
            "xfrc_applied": np.asarray(data.xfrc_applied).tolist(),
            "robot_init_qpos": np.asarray(robot.init_qpos).tolist(),
            "input_reference": dict(self.reference),
            "scope": "Common initial simulator input; both arms execute fresh actions",
        }
        save_json(directory / (label + ".json"), payload)
        return payload

    def restore_initial_snapshot(self, payload):
        from hashlib import sha256

        xml = Path(payload["model_xml_ref"]).read_text()
        if sha256(xml.encode()).hexdigest() != payload["model_xml_sha256"]:
            raise ValueError("Common initial model XML changed")
        current_xml = self.simulator.model.get_xml()
        if sha256(current_xml.encode()).hexdigest() != payload["model_xml_sha256"]:
            raise ValueError("Pair scene models differ")
        robot = self.simulator.robots[0]
        robot.init_qpos = np.asarray(payload["robot_init_qpos"])
        robot.reset(deterministic=True, rng=self.simulator.rng)
        self.simulator.sim.set_state_from_flattened(np.asarray(payload["flat_state"]))
        data = self.simulator.sim.data
        for name in ["qacc_warmstart", "ctrl", "qfrc_applied", "xfrc_applied"]:
            getattr(data, name)[:] = np.asarray(payload[name])
        self.simulator.sim.forward()
        self.simulator.update_state()
        for controller in robot.part_controllers.values():
            controller.update(force=True)
        robot.composite_controller.update_state()
        robot.composite_controller.reset()
        raw = self.simulator._get_observations(force_update=True)
        self.observation = self.env.unwrapped.get_observation(raw)
        self.sample_index += 1
        self.metadata = {
            "captured_at_s": time.time(),
            "sample_id": f"{self.episode_id}:restored-input:{self.sample_index}",
            "timestamp_source": "sdk_restored_state_observation_capture",
            "simulation_time_s": float(data.time),
        }
        self.reference = read_raw_reference(self.simulator, self.metadata)
        self.initial_reference = dict(self.reference)
        self.trajectory = [self.reference]
        self.actions = []

    def step(self, action):
        if time.monotonic() > self.deadline:
            raise TimeoutError("Episode exceeded its five-minute wall-time budget")
        self.observation, *_ = self.env.step(action)
        self.sample_index += 1
        self.metadata = {
            "captured_at_s": time.time(),
            "sample_id": f"{self.episode_id}:step:{self.sample_index}",
            "timestamp_source": "sdk_step_return_wall_clock",
            "simulation_time_s": float(self.simulator.sim.data.time),
        }
        self.reference = read_raw_reference(self.simulator, self.metadata)
        self.trajectory.append(self.reference)
        self.actions.append(
            {
                "sample_id": self.metadata["sample_id"],
                "action": {
                    key: np.asarray(value).tolist() for key, value in action.items()
                },
            }
        )
        return self.observation

    def execute(self, skill, inputs, *, version_constraint="==2.2.0", context=None):
        call_id = reserve_skill_call(self.budget)
        input_reference = dict(self.reference)
        self.save_frame(f"call-{call_id}-before")
        result = self.runtime.execute(
            skill,
            inputs,
            context=context or self.context,
            version_constraint=version_constraint,
            environment_key="state" if skill == "P12" else "motion",
        )
        save_json(
            self.output / f"call-{call_id}.json",
            {
                "call_id": call_id,
                "inputs": inputs,
                "result": result.to_dict(),
                "input_reference": input_reference,
                "frames": {
                    "before": f"call-{call_id}-before.png",
                    "after": f"call-{call_id}-after.png",
                },
                "raw_trajectory": self.trajectory,
                "actions": self.actions,
            },
        )
        self.save_frame(f"call-{call_id}-after")
        self.save_frame("after")
        return result

    def save_frame(self, label):
        frame = np.asarray(self.observation["video.robot0_agentview_left"])
        if frame.ndim == 4:
            frame = frame[-1]
        Image.fromarray(frame).save(self.output / f"{label}.png")

    def close(self):
        self.env.close()
