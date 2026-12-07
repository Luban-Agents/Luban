"""Finite target-stream servo and base rotation on the pinned RoboCasa SDK."""

from __future__ import annotations

import numpy as np

from atomic_skill_backends.ee_motion_backend import (
    POS_STEP_M,
    ROT_STEP_RAD,
    orientation_error_rad,
    quat_error_axis_angle,
)
from atomic_skill_backends.simulator_reference import (
    matrix_quaternion,
    quaternion_matrix,
)
from omni_atomic_skills import (
    ExecutionObservation,
    PreparedCommand,
    VerificationResult,
    VerificationVerdict,
)


def yaw_from_quaternion(quaternion):
    rotation = quaternion_matrix(quaternion)
    return float(np.arctan2(rotation[1, 0], rotation[0, 0]))


class ExtensionBackend:
    backend_kind = "robocasa_finite_control_extension"

    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command={"skill": contract.skill_id, "inputs": dict(inputs)},
            metadata={"backend_kind": self.backend_kind, "success_claimed": False},
        )


class ExtensionEnvironment:
    profile_ref = "profile://catalog64/native-servo-base-v1"

    def simulation_time_s(self):
        return float(self.session.simulator.sim.data.time)

    def __init__(self, session):
        self.session = session
        self.target_packets = []

    def base_action_for_twist(self, velocity):
        s = self.session
        controller = s.simulator.robots[0].part_controllers["base"]
        sim, site = s.simulator.sim, s.reference["base_reference_site"]
        indices = controller.qvel_index
        jacp = sim.data.get_site_jacp(site).reshape(3, -1)[:, indices]
        jacr = sim.data.get_site_jacr(site).reshape(3, -1)[:, indices]
        jacobian = np.vstack([jacp[:2], jacr[2]])
        desired_joint_velocity = np.linalg.solve(jacobian, velocity)
        desired_actuator_control = []
        friction_terms = []
        for dof, target_velocity in zip(indices, desired_joint_velocity, strict=True):
            joint = int(np.flatnonzero(np.asarray(sim.model.jnt_dofadr) == dof)[0])
            actuator = int(
                np.flatnonzero(np.asarray(sim.model.actuator_trnid)[:, 0] == joint)[0]
            )
            gear = float(sim.model.actuator_gear[actuator, 0])
            gain = float(sim.model.actuator_gainprm[actuator, 0])
            friction = float(sim.model.dof_frictionloss[dof])
            feedforward = (
                np.sign(target_velocity) * friction / (gear * gain)
                if abs(target_velocity) > 1e-4
                else 0.0
            )
            desired_actuator_control.append(gear * target_velocity + feedforward)
            friction_terms.append(
                {
                    "dof": int(dof),
                    "actuator": actuator,
                    "gear": gear,
                    "gain": gain,
                    "frictionloss": friction,
                    "feedforward": float(feedforward),
                }
            )
        # Legacy base control scales normalized action by actuator ctrlrange,
        # not by output_max. It also rotates/reorders the input axes. Measure
        # that affine command map on this owned instance before stepping.
        controller.set_goal(np.zeros(3))
        bias = np.array(controller.run_controller()).copy()
        columns = []
        for basis in np.eye(3):
            controller.set_goal(basis.copy())
            columns.append(np.array(controller.run_controller()).copy() - bias)
        command_map = np.column_stack(columns)
        action = np.linalg.solve(command_map, np.array(desired_actuator_control) - bias)
        if np.max(np.abs(action)) > 1:
            action /= np.max(np.abs(action))
        self.base_mapping = {
            "site_velocity_jacobian": jacobian.tolist(),
            "native_action_affine_matrix": command_map.tolist(),
            "native_action_bias": bias.tolist(),
            "native_velocity_servo_friction_compensation": friction_terms,
        }
        return action

    def execute(self, invocation, context):
        s, inputs, skill = (
            self.session,
            invocation.inputs,
            invocation.skill_ref.skill_id,
        )
        if inputs["verification_profile_ref"] != self.profile_ref:
            return ExecutionObservation(
                environment_executed=False,
                error_code="VERIFIER_UNAVAILABLE",
                error_message="Unknown native control profile",
            )
        if skill == "M12" and (
            inputs["target_stream_ref"] != "stream://catalog64/finite-moving-ee-v1"
            or inputs["target_frame"] != "robot0_base"
        ):
            return ExecutionObservation(
                environment_executed=False,
                error_code="CAPABILITY_UNAVAILABLE",
                error_message="Unknown target stream or frame",
            )
        s.begin()
        self.target_packets = []
        start = s.reference["simulation_time_s"]
        first_ee = np.array(
            [
                *s.observation["state.end_effector_position_relative"],
                *s.observation["state.end_effector_rotation_relative"],
            ]
        )
        first_base = np.array(s.observation["state.base_position"])
        first_yaw = yaw_from_quaternion(s.observation["state.base_rotation"])
        dt = 1 / s.simulator.control_freq
        base_controller = s.simulator.robots[0].part_controllers["base"]
        scales = np.broadcast_to(np.array(base_controller.output_max), (3,))
        baseline_contacts = {
            tuple(pair) for pair in s.reference["external_robot_contacts"]
        }
        for _ in range(inputs.get("max_steps", 280)):
            elapsed = s.reference["simulation_time_s"] - start
            if elapsed >= inputs.get("max_duration_s", 14):
                break
            action = {key: value.copy() for key, value in s.zero_action.items()}
            if skill == "M12":
                phase = min(elapsed / 0.6, 1)
                target = first_ee.copy()
                target[:3] += [0.02 + 0.02 * phase, 0.01 * phase, 0]
                self.target_packets.append(
                    {
                        "pose": target.tolist(),
                        "frame_id": "robot0_base",
                        "captured_at_s": s.metadata["captured_at_s"],
                        "simulation_time_s": s.reference["simulation_time_s"],
                        "stream_version": "finite-moving-ee-v1",
                    }
                )
                current_position = np.array(
                    s.observation["state.end_effector_position_relative"]
                )
                current_quaternion = np.array(
                    s.observation["state.end_effector_rotation_relative"]
                )
                delta = target[:3] - current_position
                rotation = quat_error_axis_angle(target[3:], current_quaternion)
                if np.linalg.norm(delta) > 0.05 * dt:
                    delta *= 0.05 * dt / np.linalg.norm(delta)
                if np.linalg.norm(rotation) > 0.2 * dt:
                    rotation *= 0.2 * dt / np.linalg.norm(rotation)
                action["action.end_effector_position"] = (delta / POS_STEP_M).astype(
                    np.float32
                )
                action["action.end_effector_rotation"] = (
                    rotation / ROT_STEP_RAD
                ).astype(np.float32)
            else:
                current_position = np.array(s.observation["state.base_position"])
                yaw = yaw_from_quaternion(s.observation["state.base_rotation"])
                yaw_error = (first_yaw + inputs["angle_rad"] - yaw + np.pi) % (
                    2 * np.pi
                ) - np.pi
                correction = np.clip(
                    2 * (first_base[:2] - current_position[:2]), -0.02, 0.02
                )
                velocity = np.array(
                    [
                        *correction,
                        np.clip(
                            2 * yaw_error,
                            -inputs["angular_speed_radps"] * 0.5,
                            inputs["angular_speed_radps"] * 0.5,
                        ),
                    ]
                )
                action["action.base_motion"] = np.array(
                    [*self.base_action_for_twist(velocity), 0], dtype=np.float32
                )
                action["action.control_mode"][:] = 1.0
            s.step(action)
            new_contacts = {
                tuple(pair) for pair in s.reference["external_robot_contacts"]
            } - baseline_contacts
            if new_contacts:
                raise RuntimeError(
                    "SDK_CONTROL_SAFETY_STOP: new external robot contact"
                )
            if skill == "M12":
                position_error = float(
                    np.linalg.norm(
                        np.array(s.observation["state.end_effector_position_relative"])
                        - target[:3]
                    )
                )
                angle_error = orientation_error_rad(
                    target[3:],
                    np.array(s.observation["state.end_effector_rotation_relative"]),
                )
                if (
                    phase >= 1
                    and position_error <= inputs["position_tolerance_m"]
                    and angle_error <= inputs["orientation_tolerance_rad"]
                ):
                    break
            else:
                drift = np.linalg.norm(
                    np.array(s.reference["base_position_world_m"])[:2]
                    - np.array(s.trajectory[0]["base_position_world_m"])[:2]
                )
                if drift > inputs["translation_tolerance_m"]:
                    raise RuntimeError(
                        "SDK_CONTROL_SAFETY_STOP: base translation drift"
                    )
                if abs(yaw_error) <= inputs["angle_tolerance_rad"]:
                    break
        duration = s.reference["simulation_time_s"] - start
        if skill == "M12":
            final = np.array(
                [
                    *s.observation["state.end_effector_position_relative"],
                    *s.observation["state.end_effector_rotation_relative"],
                ]
            ).tolist()
            outputs = {
                "final_pose": final,
                "steps": len(s.actions),
                "position_error_m": position_error,
                "orientation_error_rad": angle_error,
                "duration_s": duration,
            }
        else:
            quaternion = np.array(s.observation["state.base_rotation"])
            position = np.array(s.observation["state.base_position"])
            outputs = {
                "final_base_pose": [*position.tolist(), *quaternion.tolist()],
                "actual_angle_rad": yaw_from_quaternion(quaternion) - first_yaw,
                "translation_drift_m": max(
                    np.linalg.norm(
                        np.array(row["base_position_world_m"])
                        - np.array(s.trajectory[0]["base_position_world_m"])
                    )
                    for row in s.trajectory
                ),
                "duration_s": duration,
            }
        return ExecutionObservation(
            environment_executed=True,
            outputs=outputs,
            signals={
                "done": True,
                "target_packets": self.target_packets,
                "base_output_scale": scales.tolist(),
            },
            trace=({"stage": "real_native_control", "steps": len(s.actions)},),
        )


class ExtensionVerifier:
    def __init__(self, environment):
        self.environment = environment

    def verify(self, contract, invocation, observation, context):
        env, inputs, skill = self.environment, invocation.inputs, contract.skill_id
        s = env.session
        problems, metrics = [], {}
        if skill == "M12":
            target = np.array(env.target_packets[-1]["pose"])
            position_error = float(
                np.linalg.norm(np.array(s.reference["ee_position_base_m"]) - target[:3])
            )
            rotation_error = orientation_error_rad(
                target[3:], matrix_quaternion(np.array(s.reference["ee_rotation_base"]))
            )
            metrics.update(
                raw_position_error_m=position_error,
                raw_orientation_error_rad=rotation_error,
                target_updates=len(env.target_packets),
            )
            if (
                position_error > inputs["position_tolerance_m"]
                or rotation_error > inputs["orientation_tolerance_rad"]
                or len(s.actions) > inputs["max_steps"]
                or s.reference["simulation_time_s"]
                - s.trajectory[0]["simulation_time_s"]
                > inputs["max_duration_s"]
            ):
                problems.append("finite_servo_goal_or_budget")
        else:
            rows = s.trajectory
            yaws = np.unwrap(
                [
                    np.arctan2(
                        r["base_rotation_world"][1][0], r["base_rotation_world"][0][0]
                    )
                    for r in rows
                ]
            )
            drift = max(
                np.linalg.norm(
                    np.array(r["base_position_world_m"])
                    - rows[0]["base_position_world_m"]
                )
                for r in rows
            )
            speed = np.abs(
                np.diff(yaws) / np.diff([r["simulation_time_s"] for r in rows])
            )
            metrics.update(
                raw_angle_rad=float(yaws[-1] - yaws[0]),
                raw_peak_translation_drift_m=float(drift),
                raw_peak_angular_speed_radps=float(speed.max()),
            )
            if (
                abs(yaws[-1] - yaws[0] - inputs["angle_rad"])
                > inputs["angle_tolerance_rad"]
                or drift > inputs["translation_tolerance_m"]
                or speed.max() > inputs["angular_speed_radps"]
            ):
                problems.append("base_rotation_goal_or_hold")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Wrapper feedback agrees with raw SDK sites and finite target stream",
            verifier_key="catalog64_native_" + skill,
            independent=True,
            criteria={
                "reference_scope": (
                    "wrapper observation and raw MuJoCo sites/body oracle; "
                    "shared simulation"
                )
            },
            metrics=metrics,
        )
