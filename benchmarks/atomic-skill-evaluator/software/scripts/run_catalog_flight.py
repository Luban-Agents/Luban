"""Execute finite flight contracts on the published CF2x rotor simulator."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json

from atomic_skill_backends.flight_backend import (
    FlightBackend,
    FlightEnvironment,
    FlightVerifier,
    LandingPatchEnvironment,
    LandingPatchVerifier,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.pyflyt_plant import PyFlytPlant
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


def inputs_for(skill, plant, environment):
    common = {
        **{
            key: value
            for key, value in environment.registered_refs.items()
            if key not in {"corridor_ref", "landing_patch_ref", "terrain_stream_ref"}
        },
        "vehicle_id": "cf2x-32",
        "frame_convention": "ENU",
        "max_state_age_ms": 1000,
        "max_duration_s": 20.0,
        "max_speed_mps": 0.8,
        "max_acceleration_mps2": 4.0,
        "max_jerk_mps3": 300.0,
        "min_obstacle_clearance_m": 0.05,
    }
    position, yaw = plant.current["position_m"], plant.current["rpy_rad"][2]
    if skill == "F01":
        return {
            **common,
            "height_reference": "relative_takeoff_point",
            "height_m": 0.6,
            "height_tolerance_m": 0.08,
            "xy_hold_tolerance_m": 0.08,
            "max_climb_rate_mps": 0.25,
            "settle_time_s": 0.5,
        }
    if skill == "F02":
        return {
            **common,
            "max_duration_s": 58.0,
            "landing_patch_ref": environment.registered_refs["landing_patch_ref"],
            "max_descent_rate_mps": 0.12,
            "xy_tolerance_m": 0.08,
            "touchdown_speed_limit_mps": 0.08,
            "landed_confirm_s": 0.5,
        }
    if skill == "F07":
        terrain = plant.terrain_sample(position[:2])
        return {
            **common,
            "path_xy": [
                position[:2],
                [position[0] + 0.15, position[1]],
                [position[0] + 0.3, position[1] + 0.04],
            ],
            "corridor_ref": environment.registered_refs["corridor_ref"],
            "terrain_stream_ref": environment.registered_refs["terrain_stream_ref"],
            "height_reference": "AGL",
            "target_agl_m": position[2] - terrain["height_m"],
            "agl_tolerance_m": 0.08,
            "min_terrain_clearance_m": 0.5,
            "max_terrain_age_ms": 1000,
            "min_terrain_confidence": 0.9,
            "terrain_lookahead_m": 0.2,
            "max_climb_rate_mps": 0.12,
            "max_descent_rate_mps": 0.12,
        }
    if skill == "F03":
        return {
            **common,
            "hold_position_m": position,
            "yaw_rad": yaw,
            "duration_s": 2.0,
            "position_tolerance_m": 0.08,
            "yaw_tolerance_rad": 0.04,
        }
    if skill == "F04":
        return {
            **common,
            "target_position_m": (np.array(position) + [0.15, 0, 0]).tolist(),
            "target_yaw_rad": yaw + 0.15,
            "corridor_ref": environment.registered_refs["corridor_ref"],
            "position_tolerance_m": 0.08,
            "yaw_tolerance_rad": 0.04,
            "settle_time_s": 0.5,
        }
    if skill == "F06":
        return {
            **common,
            "delta_yaw_rad": 0.3,
            "angular_speed_radps": 0.25,
            "yaw_tolerance_rad": 0.04,
            "xy_drift_tolerance_m": 0.08,
            "height_drift_tolerance_m": 0.08,
        }
    if skill == "F05":
        p = np.array(position)
        samples = [
            {
                "time_from_start_s": t,
                "position_m": (p + delta).tolist(),
                "velocity_mps": velocity,
                "yaw_rad": yaw,
            }
            for t, delta, velocity in [
                (0.0, [0, 0, 0], [0.05, 0.02, 0]),
                (2.0, [0.1, 0.04, 0], [0.025, -0.02, 0]),
                (4.0, [0.15, 0, 0], [0, 0, 0]),
            ]
        ]
        return {
            **common,
            "trajectory": samples,
            "corridor_ref": environment.registered_refs["corridor_ref"],
            "max_tracking_error_m": 0.1,
            "max_time_error_s": 0.1,
            "yaw_tolerance_rad": 0.04,
            "settle_time_s": 0.5,
        }
    return {
        **common,
        "stop_speed_tolerance_mps": 0.04,
        "max_braking_distance_m": 0.4,
        "hold_position_tolerance_m": 0.1,
        "settle_time_s": 0.5,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--skill", action="append")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    records = []
    for skill in args.skill or ["F01", "F03", "F04", "F05", "F06", "F08"]:
        directory = args.output / skill
        directory.mkdir()
        plant = None
        row = {"skill": skill, "status": "infrastructure_error"}
        try:
            plant = PyFlytPlant(
                seed=32, start_position=(0, 0, 0.05) if skill == "F01" else (0, 0, 1)
            )
            if skill == "F02":
                plant.prepare_soft_landing_surface()
            if skill == "F08":
                plant.drone.z_PIDs[0].kd[:] = 0.0
                plant.vertical_controller_gains = [0.4, 0.1, 0.0]
                plant.vertical_controller_profile = "cf2x_vertical_v3_no_derivative"
            if skill != "F01":
                if skill in {"F07", "N04"}:
                    plant.add_ramp()
                plant.warm_hover()
            else:
                # Settle the real landing gear and compile the native controller
                # before admitting a takeoff call, rather than starting in free fall.
                plant.warm_hover(seconds=1.0)
            if skill == "F08":
                first = np.array(plant.current["position_m"])
                yaw = plant.current["rpy_rad"][2]
                for i in range(120):
                    plant.step(first + [0.15 * (i + 1) / 120, 0, 0], yaw)
            if skill == "N04":
                environment = LandingPatchEnvironment(plant)
                inputs = {
                    **environment.refs,
                    "max_slope_rad": 0.15,
                    "max_roughness_m": 0.005,
                    "min_clear_radius_m": 0.25,
                    "min_confidence": 0.9,
                    "max_age_ms": 1000,
                    "max_duration_s": 8,
                }
            else:
                environment = FlightEnvironment(plant)
                inputs = inputs_for(skill, plant, environment)
            save_json(
                directory / "protocol.json",
                {
                    "skill": skill,
                    "inputs": inputs,
                    "plant": plant.model_identity(),
                    "initial_state": plant.current,
                    "safety_inputs_frozen_before_invocation": True,
                    "geofence_profile": getattr(environment, "fence_profile", None),
                },
            )
            runtime = SkillRuntime(
                registry, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
            )
            runtime.register_guard("default", AtomicSemanticGuard())
            contract = registry.resolve(skill)
            runtime.register_backend(contract.executor.adapter_key, FlightBackend())
            runtime.register_environment("cf2x", environment)
            runtime.register_verifier(
                contract.verifier.adapter_key,
                LandingPatchVerifier(environment)
                if skill == "N04"
                else FlightVerifier(environment),
            )
            context = ExecutionContext(
                episode_id=f"{args.output.name}:{skill}",
                capabilities=frozenset(contract.requires_capabilities),
            )
            call_id = reserve_skill_call(args.budget)
            result = runtime.execute(
                skill,
                inputs,
                context=context,
                version_constraint="==2.2.0",
                environment_key="cf2x",
            )
            row.update(
                status=result.status.value,
                call_id=call_id,
                result=result.to_dict(),
                inputs=inputs,
            )
        except Exception as error:
            row["error"] = f"{type(error).__name__}: {error}"
        finally:
            if plant is not None:
                save_json(
                    directory / "physics_trajectory.json",
                    {
                        "states": plant.trace,
                        "commands": plant.command_trace,
                        "terrain_observations": plant.terrain_trace,
                        "plant": plant.model_identity(),
                    },
                )
                plant.close()
        records.append(row)
        save_json(directory / "result.json", row)
        save_json(args.output / "partial_summary.json", {"records": records})
        print(
            json.dumps(
                {
                    "skill": skill,
                    "status": row["status"],
                    "error": row.get("error"),
                    "reason": row.get("result", {})
                    .get("verification", {})
                    .get("reason"),
                }
            ),
            flush=True,
        )
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "scope": "real CF2x rotor execution; no physical-aircraft attestation",
        },
    )


if __name__ == "__main__":
    main()
