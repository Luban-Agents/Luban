"""Finite CF2x flight skills with raw physical state verification."""

from __future__ import annotations

import time

import numpy as np

from omni_atomic_skills import (
    ExecutionObservation,
    PreparedCommand,
    VerificationResult,
    VerificationVerdict,
)


def yaw_error(left, right):
    return float(abs((left - right + np.pi) % (2 * np.pi) - np.pi))


class FlightBackend:
    backend_kind = "pyflyt_cf2x"

    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command={"skill": contract.skill_id, "inputs": dict(inputs)},
            metadata={"backend_kind": self.backend_kind, "success_claimed": False},
        )


class FlightEnvironment:
    """One owned rotor plant; references and full trajectories stay available."""

    def simulation_time_s(self):
        return float(self.plant.env.elapsed_time)

    def __init__(self, plant):
        self.plant = plant
        self.references = []
        self.begin_index = 0
        self.registered_refs = {
            "frame_id": "catalog64_enu",
            "origin_ref": "origin://catalog64/cf2x-v1",
            "safety_profile_ref": "safety://catalog64/cf2x-full-envelope-v2",
            "geofence_ref": "fence://catalog64/full-envelope-pad-v2",
            "corridor_ref": "corridor://catalog64/full-envelope-pad-v2",
            "verification_profile_ref": "profile://catalog64/cf2x-full-envelope-v2",
            "landing_patch_ref": "patch://catalog64/cf2x-ground-v1",
            "terrain_stream_ref": "terrain://catalog64/cf2x-downward-ray-v1",
        }
        self.fence_profile = {
            "flight_lower_m": [-2.0, -2.0, 0.0],
            "flight_upper_m": [2.0, 2.0, 2.0],
            "landing_pad_half_width_m": 0.3,
            "landing_pad_lower_m": min(
                -0.03, float(plant.envelope_corners[:, 2].min()) - 0.03
            ),
            "landing_pad_scope": (
                "CAD overhang plus registered 20 mm compliant ground-contact allowance"
            ),
            "checked_volume": "complete rotated airframe and swept rotors",
        }

    def step(self, position, yaw):
        row = self.plant.step(position, yaw)
        self.references = self.plant.trace[self.begin_index :]
        safety = self.safety_metrics(self.active_inputs)
        if safety["violations"]:
            raise RuntimeError("FLIGHT_SAFETY_STOP: " + "; ".join(safety["violations"]))
        return row

    def run_to(self, target, yaw, inputs, *, settle=0.5, speed=0.1):
        p = self.plant
        reference = np.asarray(p.current["position_m"])
        target = np.asarray(target)
        start = p.current["time_s"]
        settled = 0.0
        settled_since = None
        position_tolerance = inputs.get(
            "position_tolerance_m", inputs.get("height_tolerance_m", 0.08)
        )
        while p.current["time_s"] - start < inputs["max_duration_s"]:
            delta = target - reference
            distance = float(np.linalg.norm(delta))
            if distance > speed * p.step_period:
                delta *= speed * p.step_period / distance
            reference += delta
            row = self.step(reference, yaw)
            error = float(np.linalg.norm(np.asarray(row["position_m"]) - target))
            if (
                error <= position_tolerance
                and np.linalg.norm(row["raw_velocity_mps"])
                <= inputs.get("controller_settle_speed_mps", 0.04)
                and yaw_error(row["rpy_rad"][2], yaw)
                <= inputs.get("yaw_tolerance_rad", 0.04)
            ):
                if settled_since is None:
                    settled_since = row["time_s"]
                settled = row["time_s"] - settled_since
            else:
                settled = 0.0
                settled_since = None
            if settled >= settle:
                break
        return settled

    def handoff(self, *, landed=False):
        p = self.plant
        start, first_tick = p.current["time_s"], p.native_control_ticks
        commands = len(p.command_trace)
        if landed:
            if (
                not p.current["contacts"]
                or np.linalg.norm(p.current["raw_velocity_mps"]) > 0.02
            ):
                raise RuntimeError("Cannot disarm without stationary ground contact")
            p.env.set_armed([False])
        while p.current["time_s"] - start < 0.25 - 1e-9:
            row = p.advance_native()
            if self.active_inputs.get("height_reference") == "AGL":
                row["terrain"] = p.terrain_sample(row["position_m"][:2])
        self.references = p.trace[self.begin_index :]
        return {
            "owner": "cf2x-ground-disarmed-v1" if landed else p.lease_owner,
            "mode": "disarmed_on_ground" if landed else "cf2x_position_7",
            "native_ticks_during_handoff": p.native_control_ticks - first_tick,
            "outer_commands_during_handoff": len(p.command_trace) - commands,
            "duration_s": p.current["time_s"] - start,
            "armed_after": p.current["armed"],
        }

    def execute(self, invocation, context):
        skill, inputs = invocation.skill_ref.skill_id, dict(invocation.inputs)
        self.active_skill = skill
        self.active_inputs = inputs
        p = self.plant
        if inputs["vehicle_id"] != "cf2x-32" or inputs["frame_convention"] != "ENU":
            return ExecutionObservation(
                environment_executed=False,
                error_code="CAPABILITY_UNAVAILABLE",
                error_message="Vehicle or coordinate convention is not registered",
            )
        for key, ref in self.registered_refs.items():
            if key in inputs and inputs[key] != ref:
                return ExecutionObservation(
                    environment_executed=False,
                    error_code="VERIFIER_UNAVAILABLE",
                    error_message=f"Unregistered flight reference: {key}",
                )
        if skill == "F03" and inputs["duration_s"] > inputs["max_duration_s"]:
            return ExecutionObservation(
                environment_executed=False,
                error_code="BUDGET_EXCEEDED",
                error_message="Hover window exceeds the work budget",
            )
        # Re-read the actual current state after protocol/artifact IO. This
        # measures the initial terrain and aircraft pose at the same wall time.
        p.capture()
        self.begin_index = len(p.trace) - 1
        first = p.current
        start_pos = np.asarray(first["position_m"])
        start_yaw = first["rpy_rad"][2]
        start_time = first["time_s"]
        settled = 0.0
        touchdown_speed = None
        if skill == "F01":
            target = start_pos + [0, 0, inputs["height_m"]]
            settled = self.run_to(
                target,
                start_yaw,
                inputs,
                settle=inputs["settle_time_s"],
                speed=min(0.1, inputs["max_climb_rate_mps"]),
            )
        elif skill == "F04":
            settled = self.run_to(
                inputs["target_position_m"],
                inputs["target_yaw_rad"],
                inputs,
                settle=inputs["settle_time_s"],
            )
        elif skill == "F03":
            while p.current["time_s"] - start_time < inputs["duration_s"] - 1e-9:
                self.step(inputs["hold_position_m"], inputs["yaw_rad"])
            settled = p.current["time_s"] - start_time
        elif skill == "F06":
            target_yaw = start_yaw + inputs["delta_yaw_rad"]
            commanded = start_yaw
            while p.current["time_s"] - start_time < inputs["max_duration_s"]:
                delta = np.clip(
                    target_yaw - commanded,
                    -inputs["angular_speed_radps"] * p.step_period,
                    inputs["angular_speed_radps"] * p.step_period,
                )
                commanded += float(delta)
                row = self.step(start_pos, commanded)
                if (
                    yaw_error(row["rpy_rad"][2], target_yaw)
                    <= inputs["yaw_tolerance_rad"]
                    and abs(row["raw_angular_velocity_radps"][2]) <= 0.03
                ):
                    break
        elif skill == "F05":
            trajectory = inputs["trajectory"]
            final_t = trajectory[-1]["time_from_start_s"]
            while p.current["time_s"] - start_time < final_t - 1e-9:
                elapsed = p.current["time_s"] - start_time
                upper = next(
                    (
                        i
                        for i, sample in enumerate(trajectory)
                        if sample["time_from_start_s"] >= elapsed
                    ),
                    len(trajectory) - 1,
                )
                lower = max(0, upper - 1)
                a, b = trajectory[lower], trajectory[upper]
                weight = (elapsed - a["time_from_start_s"]) / max(
                    1e-9, b["time_from_start_s"] - a["time_from_start_s"]
                )
                pos = (
                    np.asarray(a["position_m"]) * (1 - weight)
                    + np.asarray(b["position_m"]) * weight
                )
                yaw = a["yaw_rad"] * (1 - weight) + b["yaw_rad"] * weight
                self.step(pos, yaw)
            settled = self.run_to(
                trajectory[-1]["position_m"],
                trajectory[-1]["yaw_rad"],
                inputs,
                settle=inputs["settle_time_s"],
            )
        elif skill == "F08":
            target = start_pos.copy()
            settled = self.run_to(
                target,
                start_yaw,
                {**inputs, "controller_settle_speed_mps": 0.03},
                settle=inputs["settle_time_s"] + 0.5,
            )
        elif skill == "F02":
            patch = p.terrain_sample(start_pos[:2])
            velocity_command = p.begin_velocity_landing()
            contact_since = None
            while p.current["time_s"] - start_time < inputs["max_duration_s"] - 0.3:
                height = p.current["position_m"][2] - patch["height_m"]
                descent = min(
                    inputs["max_descent_rate_mps"], 0.04 if height > 0.16 else 0.015
                )
                velocity_command += float(
                    np.clip(
                        -descent - velocity_command,
                        -0.15 * p.step_period,
                        0.15 * p.step_period,
                    )
                )
                previous = p.current
                xy_velocity = np.clip(
                    0.8 * (start_pos[:2] - np.asarray(previous["position_m"][:2])),
                    -0.02,
                    0.02,
                )
                yaw_rate = float(
                    np.clip((start_yaw - previous["rpy_rad"][2]) * 0.8, -0.1, 0.1)
                )
                row = p.step_velocity(xy_velocity, yaw_rate, velocity_command)
                self.references = p.trace[self.begin_index :]
                safety = self.safety_metrics(inputs)
                if safety["violations"]:
                    raise RuntimeError(
                        "FLIGHT_SAFETY_STOP: " + "; ".join(safety["violations"])
                    )
                if row["contacts"] and not previous["contacts"]:
                    touchdown_speed = abs(previous["raw_velocity_mps"][2])
                if row["contacts"] and np.linalg.norm(row["raw_velocity_mps"]) <= 0.02:
                    if contact_since is None:
                        contact_since = row["time_s"]
                    settled = row["time_s"] - contact_since
                    if settled >= 0.2:
                        break
                else:
                    contact_since, settled = None, 0.0
            if settled < 0.2 or touchdown_speed is None:
                raise RuntimeError(
                    "LANDING_NOT_CONFIRMED: continuous physical touchdown absent"
                )
            p.begin_ground_unload()
            confirmed_since = None
            settled = 0.0
            while p.current["time_s"] - start_time < inputs["max_duration_s"] - 0.3:
                row = p.step_ground_unload()
                self.references = p.trace[self.begin_index :]
                safety = self.safety_metrics(inputs)
                if safety["violations"]:
                    raise RuntimeError(
                        "FLIGHT_SAFETY_STOP: " + "; ".join(safety["violations"])
                    )
                supported = sum(c[9] for c in row["contacts"]) >= 0.8 * p.mass_kg * 9.81
                if (
                    supported
                    and max(row["rotor_rpm"]) < 200
                    and np.linalg.norm(row["raw_velocity_mps"]) < 0.02
                ):
                    confirmed_since = (
                        row["time_s"] if confirmed_since is None else confirmed_since
                    )
                    settled = row["time_s"] - confirmed_since
                    if settled >= inputs["landed_confirm_s"]:
                        break
                else:
                    confirmed_since = None
            if settled < inputs["landed_confirm_s"]:
                raise RuntimeError(
                    "LANDING_LOAD_NOT_CONFIRMED: pad support or rotor unload incomplete"
                )
        elif skill == "F07":
            reference = start_pos.copy()
            first["terrain"] = p.terrain_sample(start_pos[:2])
            for xy in inputs["path_xy"][1:]:
                goal = np.asarray(xy)
                while p.current["time_s"] - start_time < inputs["max_duration_s"] - 0.3:
                    delta = goal - reference[:2]
                    distance = float(np.linalg.norm(delta))
                    if distance > 0.08 * p.step_period:
                        delta *= 0.08 * p.step_period / distance
                    reference[:2] += delta
                    direction = goal - np.asarray(p.current["position_m"][:2])
                    direction /= max(1e-9, float(np.linalg.norm(direction)))
                    lookahead = p.terrain_sample(
                        reference[:2] + direction * inputs["terrain_lookahead_m"]
                    )
                    terrain = p.terrain_sample(reference[:2])
                    target_z = terrain["height_m"] + inputs["target_agl_m"]
                    if (
                        lookahead["height_m"] + inputs["min_terrain_clearance_m"]
                        > target_z
                    ):
                        raise RuntimeError("TERRAIN_LOOKAHEAD_CLEARANCE")
                    reference[2] += float(
                        np.clip(
                            target_z - reference[2],
                            -inputs["max_descent_rate_mps"] * p.step_period,
                            inputs["max_climb_rate_mps"] * p.step_period,
                        )
                    )
                    row = self.step(reference, start_yaw)
                    row["terrain"] = p.terrain_sample(row["position_m"][:2])
                    if (
                        np.linalg.norm(np.asarray(row["position_m"][:2]) - goal)
                        <= 0.015
                        and np.linalg.norm(row["raw_velocity_mps"]) <= 0.04
                    ):
                        break
                if (
                    np.linalg.norm(np.asarray(p.current["position_m"][:2]) - goal)
                    > 0.015
                ):
                    raise RuntimeError("TERRAIN_PATH_INCOMPLETE")
        else:
            return ExecutionObservation(
                environment_executed=False,
                error_code="CAPABILITY_UNAVAILABLE",
                error_message="Unknown finite flight contract",
            )
        handoff = self.handoff(landed=skill == "F02")
        self.references = p.trace[self.begin_index :]
        last = p.current
        positions = np.asarray([r["position_m"] for r in self.references])
        yaws = np.unwrap([r["rpy_rad"][2] for r in self.references])
        outputs = {
            "final_position_m": last["position_m"],
            "frame_id": inputs["frame_id"],
            "origin_ref": inputs["origin_ref"],
            "flight_state": "airborne"
            if last["raw_position_m"][2] > 0.12
            else "landed",
            "final_flight_mode": handoff["mode"],
            "handoff_owner": handoff["owner"],
            "safety_violation_count": 0,
            "duration_s": last["time_s"] - start_time,
        }
        if skill == "F01":
            outputs.update(
                relative_height_m=max(0, float(positions[-1, 2] - start_pos[2])),
                max_xy_drift_m=float(
                    np.linalg.norm(positions[:, :2] - start_pos[:2], axis=1).max()
                ),
            )
        elif skill == "F03":
            outputs.update(
                max_position_error_m=float(
                    np.linalg.norm(positions - inputs["hold_position_m"], axis=1).max()
                ),
                max_yaw_error_rad=max(yaw_error(y, inputs["yaw_rad"]) for y in yaws),
                held_duration_s=last["time_s"] - start_time,
            )
        elif skill == "F04":
            outputs.update(
                position_error_m=float(
                    np.linalg.norm(positions[-1] - inputs["target_position_m"])
                ),
                yaw_error_rad=yaw_error(yaws[-1], inputs["target_yaw_rad"]),
            )
        elif skill == "F06":
            outputs.update(
                actual_delta_yaw_rad=float(yaws[-1] - yaws[0]),
                max_xy_drift_m=float(
                    np.linalg.norm(positions[:, :2] - start_pos[:2], axis=1).max()
                ),
                max_height_drift_m=float(np.abs(positions[:, 2] - start_pos[2]).max()),
            )
        elif skill == "F05":
            errors = []
            for row in self.references:
                elapsed = min(
                    row["time_s"] - start_time, trajectory[-1]["time_from_start_s"]
                )
                expected = np.array(
                    [
                        np.interp(
                            elapsed,
                            [sample["time_from_start_s"] for sample in trajectory],
                            [sample["position_m"][axis] for sample in trajectory],
                        )
                        for axis in range(3)
                    ]
                )
                errors.append(
                    float(np.linalg.norm(np.array(row["position_m"]) - expected))
                )
            outputs.update(
                max_tracking_error_m=max(errors),
                max_time_error_s=p.step_period,
                completed_samples=len(trajectory),
            )
        elif skill == "F08":
            outputs.update(
                residual_speed_mps=float(np.linalg.norm(last["raw_velocity_mps"])),
                braking_distance_m=float(
                    np.linalg.norm(positions - start_pos, axis=1).max()
                ),
                hold_position_error_m=float(np.linalg.norm(positions[-1] - start_pos)),
            )
        elif skill == "F02":
            outputs.update(
                landed_confirmed=True, touchdown_vertical_speed_mps=touchdown_speed
            )
        elif skill == "F07":
            agl = [
                r["position_m"][2] - r["terrain"]["height_m"] for r in self.references
            ]
            outputs.update(
                max_agl_error_m=max(abs(v - inputs["target_agl_m"]) for v in agl),
                min_observed_clearance_m=max(0, min(agl)),
                completed_path_fraction=1.0,
            )
        safety = self.safety_metrics(inputs)
        outputs["safety_violation_count"] = len(safety["violations"])
        return ExecutionObservation(
            environment_executed=True,
            outputs=outputs,
            signals={
                "done": True,
                "settled_duration_s": settled,
                "raw_flight_trace": self.references,
                "safety": safety,
                "handoff": handoff,
                "plant_model": p.model_identity(),
            },
            trace=(
                {"stage": "cf2x_rotor_execution", "steps": len(self.references) - 1},
            ),
        )

    def safety_metrics(self, inputs):
        rows = self.references
        times = np.array([r["time_s"] for r in rows])
        velocity = np.array([r["raw_velocity_mps"] for r in rows])
        acceleration = np.diff(velocity, axis=0) / np.diff(times)[:, None]
        jerk = np.diff(acceleration, axis=0) / np.diff(times)[1:, None]
        result = {
            "peak_speed_mps": float(np.linalg.norm(velocity, axis=1).max()),
            "peak_acceleration_mps2": float(np.linalg.norm(acceleration, axis=1).max())
            if len(acceleration)
            else 0.0,
            "peak_jerk_mps3": float(np.linalg.norm(jerk, axis=1).max())
            if len(jerk)
            else 0.0,
            "violations": [],
        }
        for key, limit in [
            ("peak_speed_mps", "max_speed_mps"),
            ("peak_acceleration_mps2", "max_acceleration_mps2"),
            ("peak_jerk_mps3", "max_jerk_mps3"),
        ]:
            if result[key] > inputs[limit] + 1e-6:
                result["violations"].append(key)
        result["geofence_profile"] = self.fence_profile
        for row in rows:
            lower, upper = np.asarray(row["full_envelope_bounds_m"])
            pad_contact_operation = (
                self.active_skill in {"F01", "F02"}
                and row["raw_position_m"][2] < 0.12
                and np.all(np.maximum(np.abs(lower[:2]), np.abs(upper[:2])) <= 0.3)
            )
            minimum_z = (
                self.fence_profile["landing_pad_lower_m"]
                if pad_contact_operation
                else 0.0
            )
            if (
                np.any(lower[:2] < -2)
                or np.any(upper[:2] > 2)
                or lower[2] < minimum_z
                or upper[2] > 2
            ):
                result["violations"].append("full_envelope_geofence")
                break
        if any(r["contacts"] and r["raw_position_m"][2] > 0.12 for r in rows):
            result["violations"].append("airborne_contact")
        airborne = [r for r in rows if r["raw_position_m"][2] > 0.12]
        result["min_observed_clearance_m"] = min(
            (r["observed_clearance_m"] for r in airborne), default=0.0
        )
        if (
            airborne
            and result["min_observed_clearance_m"] < inputs["min_obstacle_clearance_m"]
        ):
            result["violations"].append("obstacle_clearance")
        if any(
            r["captured_at_s"] - r["control_heartbeat_at_s"]
            > inputs["max_state_age_ms"] / 1000
            for r in rows
        ):
            result["violations"].append("control_heartbeat_stale")
        return result


class FlightVerifier:
    def __init__(self, environment):
        self.environment = environment

    def verify(self, contract, invocation, observation, context):
        skill, inputs = (
            contract.skill_id,
            invocation.inputs,
        )
        rows = self.environment.references
        problems = list(observation.signals["safety"]["violations"])
        p = np.array([r["raw_position_m"] for r in rows])
        yaw = np.unwrap(
            [
                self.environment.plant.env.getEulerFromQuaternion(
                    r["raw_quaternion_xyzw"]
                )[2]
                for r in rows
            ]
        )
        duration = rows[-1]["time_s"] - rows[0]["time_s"]
        if skill == "F01":
            if (
                abs(p[-1, 2] - p[0, 2] - inputs["height_m"])
                > inputs["height_tolerance_m"]
                or np.linalg.norm(p[:, :2] - p[0, :2], axis=1).max()
                > inputs["xy_hold_tolerance_m"]
            ):
                problems.append("takeoff_height_or_horizontal_hold")
        elif skill == "F03":
            if (
                np.linalg.norm(p - inputs["hold_position_m"], axis=1).max()
                > inputs["position_tolerance_m"]
                or max(yaw_error(y, inputs["yaw_rad"]) for y in yaw)
                > inputs["yaw_tolerance_rad"]
                or duration < inputs["duration_s"] - 1e-6
            ):
                problems.append("hover_window")
        elif skill == "F04":
            if (
                np.linalg.norm(p[-1] - inputs["target_position_m"])
                > inputs["position_tolerance_m"]
                or yaw_error(yaw[-1], inputs["target_yaw_rad"])
                > inputs["yaw_tolerance_rad"]
            ):
                problems.append("waypoint_error")
        elif skill == "F06":
            if (
                abs(yaw[-1] - yaw[0] - inputs["delta_yaw_rad"])
                > inputs["yaw_tolerance_rad"]
                or np.linalg.norm(p[:, :2] - p[0, :2], axis=1).max()
                > inputs["xy_drift_tolerance_m"]
                or np.abs(p[:, 2] - p[0, 2]).max() > inputs["height_drift_tolerance_m"]
            ):
                problems.append("yaw_or_translation_drift")
        elif skill == "F05":
            trajectory = inputs["trajectory"]
            times = np.array([s["time_from_start_s"] for s in trajectory])
            elapsed = np.array([r["time_s"] - rows[0]["time_s"] for r in rows])
            expected = np.array(
                [
                    np.interp(
                        elapsed, times, [s["position_m"][axis] for s in trajectory]
                    )
                    for axis in range(3)
                ]
            ).T
            if (
                np.linalg.norm(p - expected, axis=1).max()
                > inputs["max_tracking_error_m"]
                or self.environment.plant.step_period > inputs["max_time_error_s"]
                or max(
                    yaw_error(observed, reference)
                    for observed, reference in zip(
                        yaw,
                        np.interp(elapsed, times, [s["yaw_rad"] for s in trajectory]),
                        strict=True,
                    )
                )
                > inputs["yaw_tolerance_rad"]
            ):
                problems.append("trajectory_tracking")
        elif skill == "F02":
            contacts = [bool(r["contacts"]) for r in rows]
            first_contact = next(
                (i for i in range(1, len(rows)) if contacts[i] and not contacts[i - 1]),
                None,
            )
            raw_touchdown = (
                abs(rows[first_contact - 1]["raw_velocity_mps"][2])
                if first_contact is not None
                else float("inf")
            )
            confirmed_since = rows[-1]["time_s"]
            for row in reversed(rows):
                if (
                    not row["contacts"]
                    or np.linalg.norm(row["raw_velocity_mps"]) > 0.02
                ):
                    break
                confirmed_since = row["time_s"]
            if (
                raw_touchdown > inputs["touchdown_speed_limit_mps"]
                or np.linalg.norm(p[:, :2] - p[0, :2], axis=1).max()
                > inputs["xy_tolerance_m"]
                or rows[-1]["time_s"] - confirmed_since < inputs["landed_confirm_s"]
                or rows[-1]["armed"]
            ):
                problems.append("touchdown_or_continuous_landed_confirmation")
            if (
                max(-r["raw_velocity_mps"][2] for r in rows)
                > inputs["max_descent_rate_mps"]
            ):
                problems.append("descent_rate")
        elif skill == "F07":
            oracle_heights = np.array(
                [self.environment.plant.terrain_height_oracle(xy) for xy in p[:, :2]]
            )
            agl = p[:, 2] - oracle_heights
            if (
                np.abs(agl - inputs["target_agl_m"]).max() > inputs["agl_tolerance_m"]
                or agl.min() < inputs["min_terrain_clearance_m"]
            ):
                problems.append("raw_agl_or_terrain_clearance")
            for goal in inputs["path_xy"]:
                if np.linalg.norm(p[:, :2] - goal, axis=1).min() > 0.02:
                    problems.append("terrain_path_waypoint_not_reached")
            for row, height in zip(rows, oracle_heights, strict=True):
                sample = row.get("terrain")
                if (
                    sample is None
                    or abs(sample["height_m"] - height) > 0.002
                    or abs(row["captured_at_s"] - sample["captured_at_s"]) * 1000
                    > inputs["max_terrain_age_ms"]
                    or sample["confidence"] < inputs["min_terrain_confidence"]
                ):
                    problems.append("terrain_observation_geometry_or_age")
                    break
            if (
                max(r["raw_velocity_mps"][2] for r in rows)
                > inputs["max_climb_rate_mps"]
                or max(-r["raw_velocity_mps"][2] for r in rows)
                > inputs["max_descent_rate_mps"]
            ):
                problems.append("terrain_vertical_rate")
        else:
            if (
                np.linalg.norm(rows[-1]["raw_velocity_mps"])
                > inputs["stop_speed_tolerance_mps"]
                or np.linalg.norm(p - p[0], axis=1).max()
                > inputs["max_braking_distance_m"]
                or np.linalg.norm(p[-1] - p[0]) > inputs["hold_position_tolerance_m"]
            ):
                problems.append("brake_or_hold")
        handoff = observation.signals.get("handoff", {})
        if (
            handoff.get("outer_commands_during_handoff") != 0
            or handoff.get("duration_s", 0) < 0.2
        ):
            problems.append("native_handoff_window_absent")
        if skill != "F02" and (
            not handoff.get("armed_after")
            or handoff.get("native_ticks_during_handoff", 0) < 20
        ):
            problems.append("native_flight_controller_did_not_continue")
        if skill in {"F01", "F04", "F05", "F08"}:
            if skill == "F01":
                target, target_yaw = p[0] + [0, 0, inputs["height_m"]], yaw[0]
                tolerance = inputs["height_tolerance_m"]
            elif skill == "F04":
                target, target_yaw = (
                    inputs["target_position_m"],
                    inputs["target_yaw_rad"],
                )
                tolerance = inputs["position_tolerance_m"]
            elif skill == "F05":
                target = inputs["trajectory"][-1]["position_m"]
                target_yaw = inputs["trajectory"][-1]["yaw_rad"]
                tolerance = inputs["max_tracking_error_m"]
            else:
                target, target_yaw = p[0], yaw[0]
                tolerance = inputs["hold_position_tolerance_m"]
            settle_start = rows[-1]["time_s"]
            for i in range(len(rows) - 1, -1, -1):
                if (
                    np.linalg.norm(p[i] - target) > tolerance
                    or yaw_error(yaw[i], target_yaw)
                    > inputs.get("yaw_tolerance_rad", 0.04)
                    or np.linalg.norm(rows[i]["raw_velocity_mps"])
                    > inputs.get("stop_speed_tolerance_mps", 0.04)
                ):
                    break
                settle_start = rows[i]["time_s"]
            if rows[-1]["time_s"] - settle_start < inputs["settle_time_s"] - 1e-6:
                problems.append("raw_settle_window_incomplete")
        if duration > inputs["max_duration_s"] + 1e-6:
            problems.append("flight_duration_budget")
        if any((time.time() - r["captured_at_s"]) * 1000 < 0 for r in rows):
            problems.append("future_capture")
        if any(r["energy_reserve_fraction"] < 0.2 for r in rows):
            problems.append("simulation_energy_reserve")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Rotor execution agrees with direct PyBullet state and finite goal",
            verifier_key="catalog64_flight_" + skill,
            independent=True,
            criteria={
                "reference_scope": (
                    "native flight state and direct PyBullet pose; shared simulator"
                ),
                "physical_aircraft": False,
                "energy_model": (
                    "explicit simulation work reservoir; hardware calibration pending"
                ),
                "raw_samples": len(rows),
            },
            metrics={
                "duration_s": duration,
                **{
                    k: v
                    for k, v in observation.signals["safety"].items()
                    if k != "violations"
                },
            },
        )


class LandingPatchEnvironment:
    """One finite, registered patch observed with actual collision rays."""

    def simulation_time_s(self):
        return float(self.plant.env.elapsed_time)

    def __init__(self, plant):
        self.plant = plant
        self.refs = {
            "candidate_patch_ref": "candidate://catalog64/ramp-patch-v1",
            "surface_observation_ref": "surface://catalog64/ray-grid-v1",
            "airframe_geometry_ref": "geometry://catalog64/cf2x-rotors-v1",
            "frame_id": "catalog64_enu",
            "verification_profile_ref": "profile://catalog64/landing-patch-v1",
        }
        self.center = np.array([0.5, 0.6])
        self.radius = 0.3

    def execute(self, invocation, context):
        inputs = invocation.inputs
        if any(inputs[k] != v for k, v in self.refs.items()):
            raise ValueError("Unregistered landing observation reference")
        samples = [
            self.plant.terrain_sample(self.center + [x, y])
            for x in np.linspace(-self.radius, self.radius, 11)
            for y in np.linspace(-self.radius, self.radius, 11)
        ]
        design = np.array([[*s["xy_m"], 1] for s in samples])
        heights = np.array([s["height_m"] for s in samples])
        coefficients = np.linalg.lstsq(design, heights, rcond=None)[0]
        slope = float(np.arctan(np.linalg.norm(coefficients[:2])))
        roughness = float(np.abs(design @ coefficients - heights).max())
        suitable = (
            slope <= inputs["max_slope_rad"]
            and roughness <= inputs["max_roughness_m"]
            and self.radius >= inputs["min_clear_radius_m"]
        )
        self.samples = samples
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "landing_patch_ref": "patch://catalog64/ramp-patch-observed-v1",
                "suitability": "suitable" if suitable else "unsuitable",
                "slope_rad": slope,
                "roughness_m": roughness,
                "clear_radius_m": self.radius,
                "confidence": 1.0,
                "captured_at_s": min(s["captured_at_s"] for s in samples),
                "frame_id": inputs["frame_id"],
            },
            signals={
                "raw_surface_rays": samples,
                "confidence_kind": "complete deterministic ray coverage",
            },
        )


class LandingPatchVerifier:
    def __init__(self, environment):
        self.environment = environment

    def verify(self, contract, invocation, observation, context):
        p = self.environment.plant
        errors = [
            abs(s["height_m"] - p.terrain_height_oracle(s["xy_m"]))
            for s in self.environment.samples
        ]
        _, quaternion = p.env.getBasePositionAndOrientation(p.ramp)
        normal = np.asarray(p.env.getMatrixFromQuaternion(quaternion)).reshape(3, 3)[
            :, 2
        ]
        slope = float(np.arccos(np.clip(normal[2], -1, 1)))
        problems = []
        if max(errors) > 0.002 or abs(observation.outputs["slope_rad"] - slope) > 0.01:
            problems.append("surface_geometry_crosscheck")
        if (
            time.time() - observation.outputs["captured_at_s"]
        ) * 1000 > invocation.inputs["max_age_ms"]:
            problems.append("surface_observation_stale")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Collision rays agree with independent registered surface geometry",
            verifier_key="catalog64_landing_patch_N04",
            independent=True,
            criteria={
                "reference_scope": (
                    "ray intersection and body-transform plane equation; "
                    "shared simulator"
                ),
                "physical_landing_permission": False,
            },
            metrics={
                "max_surface_height_error_m": max(errors),
                "oracle_slope_rad": slope,
                "ray_count": len(errors),
            },
        )
