"""Capture one real SDK state and the metadata needed for reference checks."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=3)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    import gymnasium as gym
    import robocasa  # noqa: F401 - register the pinned SDK environment

    env = None
    try:
        env = gym.make(
            "robocasa/ScrubCuttingBoard",
            split="pretrain",
            seed=args.seed,
            enable_render=True,
            render_gpu_device_id=0,
            camera_heights=256,
            camera_widths=256,
        )
        observation, _ = env.reset(seed=args.seed)
        action = {
            key: np.zeros(spec.shape, dtype=np.float32)
            for key, spec in env.action_space.spaces.items()
        }
        observation, *_ = env.step(action)
        captured_at = time.time()
        simulator = env.unwrapped.env
        robot = simulator.robots[0]
        model, data = simulator.sim.model, simulator.sim.data
        image_refs = []
        for key, value in observation.items():
            if key.startswith("video."):
                frame = np.asarray(value)
                if frame.ndim == 4:
                    frame = frame[-1]
                image = args.output / (key + ".png")
                Image.fromarray(frame.astype(np.uint8)).save(image)
                image_refs.append(image.name)
        metadata = {
            "evidence_scope": "real_simulator_reference_preflight",
            "physical_robot": False,
            "seed": args.seed,
            "task": "robocasa/ScrubCuttingBoard",
            "captured_at_s": captured_at,
            "simulation_time_s": float(data.time),
            "python": sys.version,
            "gpu": os.environ.get("CUDA_VISIBLE_DEVICES"),
            "control_freq": float(simulator.control_freq),
            "state_observation": {
                key: np.asarray(value).tolist()
                for key, value in observation.items()
                if key.startswith("state.")
            },
            "images": image_refs,
            "site_names": list(model.site_names),
            "body_names": list(model.body_names),
            "joint_names": list(model.joint_names),
            "camera_names": list(model.camera_names),
            "robot_class": type(robot).__name__,
            "robot_root_body": robot.robot_model.root_body,
            "robot_eef_site_id": {
                key: int(index) for key, index in robot.eef_site_id.items()
            },
            "robot_gripper_joints": {
                key: list(gripper.joints) for key, gripper in robot.gripper.items()
            },
            "robot_gripper_qpos_index": {
                key: [int(index) for index in indices]
                for key, indices in robot._ref_gripper_joint_pos_indexes.items()
            },
            "robot_reference_base_body_id": (
                int(robot._ref_base_body_id)
                if hasattr(robot, "_ref_base_body_id")
                else None
            ),
            "robot_reference_base_center_id": (
                int(robot._ref_base_center_site_id)
                if hasattr(robot, "_ref_base_center_site_id")
                else None
            ),
            "base_pose_sources": {
                name: getattr(type(robot), name).fget.__code__.co_filename
                for name in ["base_to_eef_pos", "base_to_eef_quat"]
                if isinstance(getattr(type(robot), name, None), property)
            },
            "unified_imported": any(
                name == "luban" or name.startswith("luban.")
                for name in sys.modules
            ),
        }
        for name in ["gripper0_right_grip_site", "robot0_base_center"]:
            if name in model.site_names:
                index = model.site_name2id(name)
                metadata[name] = {
                    "position_world_m": np.asarray(data.site_xpos[index]).tolist(),
                    "rotation_world": np.asarray(data.site_xmat[index])
                    .reshape(3, 3)
                    .tolist(),
                }
        (args.output / "reference_preflight.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n"
        )
        print(
            json.dumps(
                {
                    key: metadata[key]
                    for key in [
                        "seed",
                        "simulation_time_s",
                        "robot_class",
                        "robot_eef_site_id",
                        "robot_gripper_qpos_index",
                        "robot_reference_base_body_id",
                        "robot_reference_base_center_id",
                        "unified_imported",
                    ]
                }
            ),
            flush=True,
        )
    finally:
        if env is not None:
            env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
