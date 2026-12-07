"""One frozen SmolVLA chunk and a bounded official-SO101 physical rollout."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
from followup_support import save_json
from serve_independent_perception import reserve_model_call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--vlm", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    import pybullet as bullet
    import pybullet_data
    import torch
    from lerobot.configs.policies import PreTrainedConfig
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
    from pybullet_utils.bullet_client import BulletClient
    from safetensors import safe_open

    asset_manifest = json.loads((args.assets / "download_manifest.json").read_text())
    if not asset_manifest["complete"]:
        raise ValueError("Official robot description download is not complete")
    torch.manual_seed(32)
    # The SDK choice parser consumes the top-level `type` only through its base
    # class, then returns the registered concrete policy configuration.
    config = PreTrainedConfig.from_pretrained(args.model, local_files_only=True)
    if not isinstance(config, SmolVLAConfig):
        raise TypeError("The downloaded checkpoint is not a SmolVLA policy")
    config.vlm_model_name = str(args.vlm)
    config.load_vlm_weights = False
    config.device = "cuda"
    policy = (
        SmolVLAPolicy.from_pretrained(
            args.model, config=config, local_files_only=True, strict=True
        )
        .to("cuda")
        .eval()
    )
    stat_file = (
        args.model / "policy_postprocessor_step_0_unnormalizer_processor.safetensors"
    )
    with safe_open(stat_file, framework="pt", device="cpu") as f:
        action_mean = f.get_tensor("so100.buffer.action.mean").numpy()
        action_std = f.get_tensor("so100.buffer.action.std").numpy()
    network_calls = []
    network = policy.model.vlm_with_expert
    original_forward = network.forward

    def counted_forward(*args_, **kwargs_):
        call = reserve_model_call(args.budget, "smolvla_network")
        network_calls.append(call)
        return original_forward(*args_, **kwargs_)

    network.forward = counted_forward
    sim = BulletClient(connection_mode=bullet.DIRECT)
    sim.setAdditionalSearchPath(pybullet_data.getDataPath())
    sim.setGravity(0, 0, -9.81)
    sim.setTimeStep(1 / 240)
    robot_path = args.assets / "Simulation/SO101/so101_old_calib.urdf"
    robot = sim.loadURDF(str(robot_path), useFixedBase=True)
    sim.loadURDF("plane.urdf")
    joints = [
        i
        for i in range(sim.getNumJoints(robot))
        if sim.getJointInfo(robot, i)[2] == bullet.JOINT_REVOLUTE
    ]
    if len(joints) != 6:
        raise ValueError("Official six-axis robot mapping is not as expected")
    limits = np.array(
        [[sim.getJointInfo(robot, i)[8], sim.getJointInfo(robot, i)[9]] for i in joints]
    )
    # This explicit bridge is a calibration hypothesis, tested below. The old
    # URDF zero and checkpoint statistics are recorded; no transfer success assumed.
    initial = np.clip(np.deg2rad(action_mean), limits[:, 0] + 0.03, limits[:, 1] - 0.03)
    for joint, value in zip(joints, initial, strict=True):
        sim.resetJointState(robot, joint, float(value))
        sim.setJointMotorControl2(
            robot,
            joint,
            bullet.POSITION_CONTROL,
            targetPosition=float(value),
            force=1.8,
            maxVelocity=0.3,
        )
    for _ in range(240):
        sim.stepSimulation()
    tip = sim.getLinkState(robot, joints[-1], computeForwardKinematics=True)[4]
    cube_shape = sim.createCollisionShape(bullet.GEOM_BOX, halfExtents=[0.01] * 3)
    cube_visual = sim.createVisualShape(
        bullet.GEOM_BOX, halfExtents=[0.01] * 3, rgbaColor=[0.8, 0.1, 0.1, 1]
    )
    cube = sim.createMultiBody(
        baseMass=0.02,
        baseCollisionShapeIndex=cube_shape,
        baseVisualShapeIndex=cube_visual,
        basePosition=[tip[0], tip[1], 0.012],
    )
    measured_state = np.rad2deg([sim.getJointState(robot, j)[0] for j in joints])
    batch = {
        "observation.state": torch.tensor(
            measured_state, dtype=torch.float32, device="cuda"
        )[None]
    }
    cameras = [[0.5, -0.5, 0.4], [0.0, -0.45, 0.5], [0.45, 0, 0.3]]
    from PIL import Image

    for name, eye in zip(config.image_features, cameras, strict=True):
        view = sim.computeViewMatrix(eye, [0.15, 0, 0.1], [0, 0, 1])
        projection = sim.computeProjectionMatrixFOV(55, 1, 0.03, 2)
        rendered = sim.getCameraImage(
            256,
            256,
            viewMatrix=view,
            projectionMatrix=projection,
            renderer=bullet.ER_TINY_RENDERER,
        )
        rgb = np.asarray(rendered[2], dtype=np.uint8).reshape(256, 256, 4)[:, :, :3]
        Image.fromarray(rgb).save(args.output / (name.replace(".", "_") + ".png"))
        batch[name] = (
            torch.from_numpy(rgb.copy()).permute(2, 0, 1).float()[None].to("cuda") / 255
        )
    tokenizer = policy.model.vlm_with_expert.processor.tokenizer
    text = tokenizer(
        "Pick up the red block.\n",
        max_length=48,
        padding="max_length",
        truncation=True,
        return_tensors="pt",
    )
    batch["observation.language.tokens"] = text["input_ids"].to("cuda")
    batch["observation.language.attention_mask"] = (
        text["attention_mask"].to("cuda").bool()
    )
    save_json(
        args.output / "protocol.json",
        {
            "seed": 32,
            "model_path": str(args.model),
            "assets_revision": asset_manifest["revision"],
            "robot_description": str(robot_path),
            "joint_names": [sim.getJointInfo(robot, j)[1].decode() for j in joints],
            "joint_limits_rad": limits.tolist(),
            "input_state_degrees": measured_state.tolist(),
            "normalization_namespace": "so100",
            "state_normalization": (
                "unchanged; checkpoint has no observation-state statistics "
                "and SDK skips absent keys"
            ),
            "action_mean": action_mean.tolist(),
            "action_std": action_std.tolist(),
            "bridge_scope": (
                "legacy degree-to-old-URDF calibration hypothesis; "
                "SO100-to-SO101 transfer tested, not assumed"
            ),
            "maximum_joint_speed_radps": 0.3,
            "motor_force_limit_nm": 1.8,
            "rollout_horizon_s": 2.5,
            "hardware_calibrated": False,
        },
    )
    start = time.perf_counter()
    try:
        with torch.inference_mode():
            normalized = policy.predict_action_chunk(batch)
        proposal = (
            normalized.detach().float().cpu().numpy()[0] * action_std + action_mean
        )
        if proposal.shape != (50, 6) or not np.isfinite(proposal).all():
            raise ValueError("Invalid six-axis action chunk")
        save_json(
            args.output / "model_proposal.json",
            {
                "normalized": normalized.detach().float().cpu().numpy().tolist(),
                "decoded_degrees": proposal.tolist(),
                "network_call_ids": network_calls,
                "inference_wall_s": time.perf_counter() - start,
            },
        )
        states, clipped = [], 0
        for step, raw in enumerate(proposal):
            requested = np.deg2rad(raw)
            target = np.clip(requested, limits[:, 0] + 0.02, limits[:, 1] - 0.02)
            clipped += int(np.any(np.abs(target - requested) > 1e-8))
            for joint, value in zip(joints, target, strict=True):
                sim.setJointMotorControl2(
                    robot,
                    joint,
                    bullet.POSITION_CONTROL,
                    targetPosition=float(value),
                    force=1.8,
                    maxVelocity=0.3,
                )
            for _ in range(12):
                sim.stepSimulation()
            state = {
                "time_s": (step + 1) * 0.05,
                "joint_positions_rad": [sim.getJointState(robot, j)[0] for j in joints],
                "joint_velocities_radps": [
                    sim.getJointState(robot, j)[1] for j in joints
                ],
                "target_joint_positions_rad": target.tolist(),
                "object_pose": [
                    *sim.getBasePositionAndOrientation(cube)[0],
                    *sim.getBasePositionAndOrientation(cube)[1],
                ],
                "contacts": [
                    list(c[:10]) for c in sim.getContactPoints(bodyA=robot, bodyB=cube)
                ],
            }
            states.append(state)
            save_json(
                args.output / "physical_rollout.json",
                {
                    "states": states,
                    "proposal_targets_clipped": clipped,
                },
            )
            if np.any(
                np.array(state["joint_positions_rad"]) < limits[:, 0] - 0.02
            ) or np.any(np.array(state["joint_positions_rad"]) > limits[:, 1] + 0.02):
                raise RuntimeError("SMALL_VLA_SAFETY_STOP: joint limit")
        save_json(
            args.output / "physical_rollout.json",
            {"states": states, "proposal_targets_clipped": clipped},
        )
        result = {
            "policy_forward_executed": True,
            "native_motor_rollout_executed": True,
            "raw_network_forwards": len(network_calls),
            "action_chunk_shape": list(proposal.shape),
            "joint_motion_rad": (
                np.array(states[-1]["joint_positions_rad"]) - np.deg2rad(measured_state)
            ).tolist(),
            "object_lifted": states[-1]["object_pose"][2] > 0.04,
            "grasp_contact_present": bool(states[-1]["contacts"]),
            "hardware_calibrated": False,
            "atomic_skill_contract_success_claimed": False,
            "pid": os.getpid(),
        }
        save_json(args.output / "result.json", result)
        print(json.dumps(result), flush=True)
    finally:
        sim.disconnect()


if __name__ == "__main__":
    main()
