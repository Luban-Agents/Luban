"""Two physical servo axes and one synchronized local-pose camera exposure."""

from __future__ import annotations

import time
from hashlib import sha256
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from atomic_skill_backends.robustness import apply_bullet_dynamics
from omni_atomic_skills import (
    ExecutionObservation,
    PreparedCommand,
    VerificationResult,
    VerificationVerdict,
)

GIMBAL_URDF = """<robot name="catalog64_gimbal">
<link name="mount"/>
<link name="yaw_carriage">
 <inertial><mass value="0.03"/><inertia ixx="0.001" iyy="0.001"
 izz="0.001" ixy="0" ixz="0" iyz="0"/></inertial>
 <visual><geometry><box size="0.06 0.06 0.02"/></geometry></visual>
 <collision><geometry><box size="0.06 0.06 0.02"/></geometry></collision>
</link>
<joint name="yaw" type="revolute"><parent link="mount"/>
 <child link="yaw_carriage"/><axis xyz="0 0 1"/>
 <limit lower="-0.7" upper="0.7" effort="0.2" velocity="0.2"/>
</joint>
<link name="camera_carriage">
 <inertial><mass value="0.02"/><inertia ixx="0.001" iyy="0.001"
 izz="0.001" ixy="0" ixz="0" iyz="0"/></inertial>
 <visual><geometry><box size="0.04 0.04 0.03"/></geometry></visual>
 <collision><geometry><box size="0.04 0.04 0.03"/></geometry></collision>
</link>
<joint name="pitch" type="revolute"><parent link="yaw_carriage"/>
 <child link="camera_carriage"/><origin xyz="0 0 0.06"/>
 <axis xyz="0 1 0"/>
 <limit lower="-0.7" upper="0.7" effort="0.2" velocity="0.2"/>
</joint></robot>"""


def quaternion_error(left, right):
    return float(
        (Rotation.from_quat(left).inv() * Rotation.from_quat(right)).magnitude()
    )


class GimbalPlant:
    period = 1 / 120
    mount_position = [0.2, 0.1, 1.0]
    camera_offset = [0.04, 0, 0]

    def __init__(self, directory):
        import pybullet as bullet
        import pybullet_data
        from pybullet_utils.bullet_client import BulletClient

        self.directory = Path(directory)
        description = self.directory / "gimbal.urdf"
        description.write_text(GIMBAL_URDF)
        self.sim = BulletClient(connection_mode=bullet.DIRECT)
        self.sim.setAdditionalSearchPath(pybullet_data.getDataPath())
        self.sim.setGravity(0, 0, -9.81)
        self.sim.setTimeStep(1 / 240)
        self.sim.loadURDF("plane.urdf")
        self.robot = self.sim.loadURDF(
            str(description), self.mount_position, useFixedBase=True
        )
        self.sim.loadURDF("cube_small.urdf", [0.8, 0.2, 0.025], useFixedBase=True)
        self.perturbation = apply_bullet_dynamics(self.sim, "gimbal")
        self.time_s, self.trace, self.commands = 0.0, [], []
        self.capture()

    def capture(self):
        joint_states = [self.sim.getJointState(self.robot, j) for j in range(2)]
        link = self.sim.getLinkState(self.robot, 1, computeForwardKinematics=True)
        fk = Rotation.from_euler("ZYX", [joint_states[0][0], joint_states[1][0], 0])
        row = {
            "captured_at_s": time.time(),
            "time_s": self.time_s,
            "joint_positions_rad": [s[0] for s in joint_states],
            "joint_velocities_radps": [s[1] for s in joint_states],
            "encoder_orientation": fk.as_quat().tolist(),
            "raw_link_pose": [*link[4], *link[5]],
            "raw_mount_pose": [
                *self.sim.getBasePositionAndOrientation(self.robot)[0],
                *self.sim.getBasePositionAndOrientation(self.robot)[1],
            ],
        }
        self.trace.append(row)
        return row

    def step(self, target):
        for joint, value in enumerate(target):
            self.sim.setJointMotorControl2(
                self.robot,
                joint,
                self.sim.POSITION_CONTROL,
                targetPosition=float(value),
                force=0.2,
                maxVelocity=0.15,
            )
        self.commands.append(
            {"time_s": self.time_s, "targets_rad": list(map(float, target))}
        )
        for _ in range(2):
            self.sim.stepSimulation()
            self.time_s += 1 / 240
        return self.capture()

    def camera_pose(self, row):
        rotation = Rotation.from_quat(row["encoder_orientation"])
        position = (
            np.asarray(self.mount_position)
            + [0, 0, 0.06]
            + rotation.apply(self.camera_offset)
        )
        return [*position.tolist(), *rotation.as_quat().tolist()]

    def close(self):
        self.sim.disconnect()


class GimbalBackend:
    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command={"skill": contract.skill_id, "inputs": dict(inputs)},
            metadata={"success_claimed": False, "backend_kind": "bullet_gimbal"},
        )


class GimbalEnvironment:
    refs = {
        "gimbal_id": "gimbal-2axis-32",
        "reference_frame": "catalog64_local",
        "gimbal_profile_ref": "gimbal://catalog64/yaw-pitch-v1",
        "camera_id": "gimbal-camera-32",
        "capture_profile_ref": "capture://catalog64/rgb256-v1",
        "pose_stream_ref": "pose://catalog64/gimbal-encoder-v1",
        "camera_extrinsics_ref": "extrinsics://catalog64/gimbal-40mm-v1",
        "frame_id": "catalog64_local",
        "origin_ref": "origin://catalog64/gimbal-mount-v1",
        "verification_profile_ref": "profile://catalog64/gimbal-camera-v1",
    }

    def simulation_time_s(self):
        return float(self.plant.time_s)

    def __init__(self, plant):
        self.plant = plant

    def execute(self, invocation, context):
        skill, inputs = invocation.skill_ref.skill_id, invocation.inputs
        for key, expected in self.refs.items():
            if key in inputs and inputs[key] != expected:
                raise ValueError("Unregistered gimbal/camera reference: " + key)
        p = self.plant
        self.begin = len(p.trace) - 1
        start = p.time_s
        if skill == "U01":
            yaw, pitch, roll = Rotation.from_quat(
                inputs["target_orientation"]
            ).as_euler("ZYX")
            if abs(roll) > 1e-5 or max(abs(yaw), abs(pitch)) > 0.7:
                raise ValueError("Two-axis gimbal cannot reach requested orientation")
            target = np.array([yaw, pitch])
            reference = np.array(p.trace[-1]["joint_positions_rad"])
            while p.time_s - start < inputs["max_duration_s"]:
                delta = target - reference
                length = float(np.linalg.norm(delta))
                step = min(0.12, inputs["max_angular_speed_radps"]) * p.period
                if length > step:
                    delta *= step / length
                reference += delta
                row = p.step(reference)
                if (
                    quaternion_error(
                        row["encoder_orientation"], inputs["target_orientation"]
                    )
                    < min(0.002, inputs["orientation_tolerance_rad"])
                    and np.linalg.norm(row["joint_velocities_radps"]) < 0.01
                ):
                    break
            return ExecutionObservation(
                environment_executed=True,
                outputs={
                    "actual_orientation": row["encoder_orientation"],
                    "orientation_error_rad": quaternion_error(
                        row["encoder_orientation"], inputs["target_orientation"]
                    ),
                    "reference_frame": inputs["reference_frame"],
                    "duration_s": p.time_s - start,
                },
                signals={"raw_axis_trace": p.trace[self.begin :]},
            )
        if skill != "U02" or inputs["geotag_mode"] != "local_pose":
            raise ValueError("This camera has a local pose stream only")
        from PIL import Image

        before = p.capture()
        pose = p.camera_pose(before)
        rotation = Rotation.from_quat(pose[3:])
        view = p.sim.computeViewMatrix(
            pose[:3],
            (np.array(pose[:3]) + rotation.apply([1, 0, 0])).tolist(),
            rotation.apply([0, 0, 1]).tolist(),
        )
        projection = p.sim.computeProjectionMatrixFOV(60, 1, 0.03, 3.0)
        rendered = p.sim.getCameraImage(
            256,
            256,
            viewMatrix=view,
            projectionMatrix=projection,
            renderer=p.sim.ER_TINY_RENDERER,
        )
        after = p.capture()
        captured = (before["captured_at_s"] + after["captured_at_s"]) / 2
        rgb = np.asarray(rendered[2], dtype=np.uint8).reshape(256, 256, 4)[:, :, :3]
        image = p.directory / "local_pose_frame.png"
        Image.fromarray(rgb).save(image)
        self.capture_record = {
            "before": before,
            "after": after,
            "render_simulation_time_s": p.time_s,
            "image_sha256": sha256(image.read_bytes()).hexdigest(),
            "exposure_count": 1,
        }
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "image_ref": str(image),
                "camera_pose": pose,
                "frame_id": inputs["frame_id"],
                "origin_ref": inputs["origin_ref"],
                "captured_at_s": captured,
                "sync_error_ms": (after["captured_at_s"] - before["captured_at_s"])
                * 500,
                "geotag": {
                    "mode": "local_pose",
                    "latitude_deg": None,
                    "longitude_deg": None,
                    "altitude_m": None,
                    "altitude_datum": None,
                },
            },
            signals={
                "capture_record": self.capture_record,
                "exposure_scope": (
                    "single fixed-simulation-state CPU renderer call "
                    "bracketed by native pose reads"
                ),
            },
        )


class GimbalVerifier:
    def __init__(self, environment):
        self.environment = environment

    def verify(self, contract, invocation, observation, context):
        p = self.environment.plant
        rows = p.trace[self.environment.begin :]
        problems = []
        if any(
            np.linalg.norm(np.asarray(r["raw_mount_pose"][:3]) - p.mount_position)
            > 1e-6
            for r in rows
        ):
            problems.append("mount_moved")
        if contract.skill_id == "U01":
            error = quaternion_error(
                rows[-1]["raw_link_pose"][3:], invocation.inputs["target_orientation"]
            )
            peak = max(float(np.linalg.norm(r["joint_velocities_radps"])) for r in rows)
            if (
                error > invocation.inputs["orientation_tolerance_rad"]
                or peak > invocation.inputs["max_angular_speed_radps"]
                or any(
                    max(abs(v) for v in r["joint_positions_rad"]) > 0.7 for r in rows
                )
                or observation.outputs["duration_s"]
                > invocation.inputs["max_duration_s"]
            ):
                problems.append("raw_gimbal_goal_or_limits")
            metrics = {
                "raw_orientation_error_rad": error,
                "peak_angular_speed_radps": peak,
            }
        else:
            from PIL import Image

            record = self.environment.capture_record
            raw = record["before"]["raw_link_pose"]
            expected_position = np.asarray(raw[:3]) + Rotation.from_quat(raw[3:]).apply(
                p.camera_offset
            )
            pose = observation.outputs["camera_pose"]
            image = Path(observation.outputs["image_ref"])
            with Image.open(image) as loaded:
                loaded.load()
                if loaded.size != (256, 256):
                    problems.append("capture_dimensions")
            geotag = observation.outputs["geotag"]
            if (
                record["exposure_count"] != 1
                or sha256(image.read_bytes()).hexdigest() != record["image_sha256"]
                or np.linalg.norm(expected_position - pose[:3]) > 1e-5
                or quaternion_error(raw[3:], pose[3:]) > 1e-5
                or observation.outputs["sync_error_ms"]
                > invocation.inputs["max_sync_error_ms"]
                or any(
                    geotag[key] is not None
                    for key in (
                        "latitude_deg",
                        "longitude_deg",
                        "altitude_m",
                        "altitude_datum",
                    )
                )
            ):
                problems.append("capture_pose_sync_or_local_geotag")
            metrics = {
                "position_crosscheck_m": float(
                    np.linalg.norm(expected_position - pose[:3])
                ),
                "sync_error_ms": observation.outputs["sync_error_ms"],
                "exposure_count": 1,
            }
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Encoder FK agrees with native link pose and actual finite observation",
            verifier_key="catalog64_gimbal_" + contract.skill_id,
            independent=True,
            criteria={
                "reference_scope": (
                    "joint encoder FK and direct link state; shared native simulator"
                ),
                "geographic_fix": False,
                "hardware": False,
            },
            metrics=metrics,
        )
