"""Inspect real SDK action and sensor channels before new skill adapters."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
from followup_support import ProbeSession, save_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    session = ProbeSession(
        args.project,
        args.output,
        args.budget,
        seed=32,
        deterministic_initialization=True,
    )
    try:
        sim = session.simulator
        model, data = sim.sim.model, sim.sim.data
        robot = sim.robots[0]
        result = {
            "scope": "Real SDK capability probe; no skill attestation implied",
            "python": sys.version,
            "gpu": os.environ.get("CUDA_VISIBLE_DEVICES"),
            "task": "robocasa/ScrubCuttingBoard",
            "seed": 32,
            "action_space": {
                k: {
                    "shape": list(v.shape),
                    "low": np.asarray(v.low).tolist(),
                    "high": np.asarray(v.high).tolist(),
                }
                for k, v in session.env.action_space.spaces.items()
            },
            "observation_keys": list(session.observation),
            "robot_type": type(robot).__name__,
            "arms": list(robot.arms),
            "robot_joint_names": list(robot.robot_joints),
            "arm_qpos": robot._joint_positions.tolist(),
            "part_controllers": {
                name: {
                    "type": type(controller).__name__,
                    "control_dim": int(controller.control_dim),
                }
                for name, controller in robot.part_controllers.items()
            },
            "joint_names": list(model.joint_names),
            "actuator_names": list(model.actuator_names),
            "actuator_ctrlrange": np.asarray(model.actuator_ctrlrange).tolist(),
            "sensors": [
                {
                    "name": model.sensor_id2name(i),
                    "type": int(model.sensor_type[i]),
                    "object_id": int(model.sensor_objid[i]),
                    "dimension": int(model.sensor_dim[i]),
                    "address": int(model.sensor_adr[i]),
                    "sample": data.sensordata[
                        int(model.sensor_adr[i]) : int(
                            model.sensor_adr[i] + model.sensor_dim[i]
                        )
                    ].tolist(),
                }
                for i in range(model.nsensor)
            ],
            "grippers": {
                arm: {
                    "class": type(gripper).__name__,
                    "dof": int(gripper.dof),
                    "joints": list(gripper.joints),
                    "qpos": data.qpos[
                        robot._ref_gripper_joint_pos_indexes[arm]
                    ].tolist(),
                    "body": gripper.root_body,
                }
                for arm, gripper in robot.gripper.items()
            },
            "force_torque_from_sdk": {
                arm: {
                    "force_n": np.asarray(robot.ee_force[arm]).tolist(),
                    "torque_nm": np.asarray(robot.ee_torque[arm]).tolist(),
                }
                for arm in robot.arms
            },
            "fixture_classes": {k: type(v).__name__ for k, v in sim.fixtures.items()},
            "objects": {
                k: {"class": type(v).__name__, "root_body": v.root_body}
                for k, v in sim.objects.items()
            },
            "unified_imported": any(n.startswith("luban") for n in sys.modules),
            "raw_reference": session.reference,
        }
        save_json(args.output / "capabilities.json", result)
        print(
            json.dumps(
                {
                    "robot_type": result["robot_type"],
                    "arms": result["arms"],
                    "sensor_count": len(result["sensors"]),
                    "controllers": result["part_controllers"],
                    "force_torque": result["force_torque_from_sdk"],
                }
            ),
            flush=True,
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
