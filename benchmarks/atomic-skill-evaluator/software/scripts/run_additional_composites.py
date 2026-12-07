"""Bounded native programs on one continuously evolving physical world."""

import argparse
import json
import traceback
from pathlib import Path

import numpy as np
from atomic_skill_backends.guards import AtomicSemanticGuard
from followup_support import save_json
from scipy.spatial.transform import Rotation

from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)
from omni_atomic_skills.code_policy import (
    AtomicProgram,
    AtomicProgramExecutor,
    ProgramStep,
    SkillRuntimeProgramRunner,
)


def run(group, directory, project):
    registry = SkillRegistry.load_json_files(
        [project / "catalogs/v2.3/atomic_skills.json"]
    )
    rt = SkillRuntime(
        registry, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
    )
    rt.register_guard("default", AtomicSemanticGuard())
    p = None
    interaction = None
    try:
        steps = []
        routes = {}
        if group == "gimbal-capture":
            from atomic_skill_backends.bullet_gimbal_backend import (
                GimbalBackend,
                GimbalEnvironment,
                GimbalPlant,
                GimbalVerifier,
            )

            p = GimbalPlant(directory)
            env = GimbalEnvironment(p)
            for skill in ["U01", "U02"]:
                keys = (
                    [
                        "gimbal_id",
                        "reference_frame",
                        "gimbal_profile_ref",
                        "verification_profile_ref",
                    ]
                    if skill == "U01"
                    else [
                        "camera_id",
                        "capture_profile_ref",
                        "pose_stream_ref",
                        "camera_extrinsics_ref",
                        "frame_id",
                        "origin_ref",
                        "verification_profile_ref",
                    ]
                )
                inputs = {k: env.refs[k] for k in keys}
                inputs.update(
                    dict(
                        target_orientation=Rotation.from_euler("ZYX", [0.2, -0.15, 0])
                        .as_quat()
                        .tolist(),
                        max_angular_speed_radps=0.3,
                        orientation_tolerance_rad=0.01,
                        max_duration_s=8,
                    )
                    if skill == "U01"
                    else dict(
                        geotag_mode="local_pose", max_sync_error_ms=50, max_duration_s=8
                    )
                )
                c = registry.resolve(skill)
                rt.register_backend(c.executor.adapter_key, GimbalBackend())
                rt.register_verifier(c.verifier.adapter_key, GimbalVerifier(env))
                routes[skill] = "gimbal"
                steps.append(ProgramStep(skill, skill, inputs))
            rt.register_environment("gimbal", env)
        elif group in {
            "ground-map-move-stop",
            "ground-dock-stop",
            "ground-path-stop",
        }:
            from atomic_skill_backends.bullet_ground_backend import (
                GroundBackend,
                GroundEnvironment,
                GroundVerifier,
            )
            from atomic_skill_backends.bullet_ground_plant import BulletGroundPlant
            from run_catalog_ground import inputs_for

            p = BulletGroundPlant(seed=32)
            if group == "ground-map-move-stop":
                for _ in range(120):
                    p.step(0.08, 0)
                for _ in range(40):
                    p.step(0, 0)
            env = GroundEnvironment(p, directory)
            rt.register_environment("ground", env)
            sequence = {
                "ground-map-move-stop": ["N01", "N02", "N03", "M08", "M10"],
                "ground-dock-stop": ["N06", "M10"],
                "ground-path-stop": ["N05", "M10"],
            }[group]
            for skill in sequence:
                inputs = inputs_for(
                    skill, env, {"N02": {"outputs": {"occupancy_ref": "pending"}}}
                )
                if skill == "N03":
                    inputs["occupancy_ref"] = {"$step": "N02.outputs.occupancy_ref"}
                c = registry.resolve(skill)
                rt.register_backend(c.executor.adapter_key, GroundBackend())
                rt.register_verifier(c.verifier.adapter_key, GroundVerifier(env))
                routes[skill] = "ground"
                steps.append(ProgramStep(skill, skill, inputs))
        elif group in {"slider-open-close", "hinge-open-close"}:
            from atomic_skill_backends.mechanism_backend import (
                MechanismBackend,
                MechanismEnvironment,
                MechanismVerifier,
            )
            from atomic_skill_backends.mujoco_mechanism_plant import MechanismPlant
            from run_catalog_mechanisms import inputs_for

            p = MechanismPlant(
                "slider" if group.startswith("slider") else "hinge", directory
            )
            p.establish_contact()
            env = MechanismEnvironment(p)
            rt.register_environment("mechanism", env)
            skill = "A01" if group.startswith("slider") else "A02"
            c = registry.resolve(skill)
            rt.register_backend(c.executor.adapter_key, MechanismBackend())
            rt.register_verifier(c.verifier.adapter_key, MechanismVerifier(env))
            routes[skill] = "mechanism"
            for index, value in enumerate(
                [0.04, 0.012] if skill == "A01" else [0.3, 0.05]
            ):
                inputs = inputs_for(skill, env)
                inputs[
                    "target_position_m" if skill == "A01" else "target_angle_rad"
                ] = value
                steps.append(ProgramStep(skill + str(index), skill, inputs))
        elif group in {"gripper-calibrate-adjust-test", "gripper-width-hold"}:
            from atomic_skill_backends.bullet_manipulation_backend import (
                BulletManipulationBackend,
                BulletManipulationEnvironment,
                BulletManipulationVerifier,
            )
            from atomic_skill_backends.bullet_manipulation_plant import (
                BulletManipulationPlant,
            )
            from run_catalog_panda import inputs_for

            p = BulletManipulationPlant()
            env = BulletManipulationEnvironment(p)
            rt.register_environment("panda", env)
            for skill in (
                ["G01", "G10"]
                if group == "gripper-width-hold"
                else ["G11", "G01", "G12"]
            ):
                c = registry.resolve(skill)
                rt.register_backend(c.executor.adapter_key, BulletManipulationBackend())
                rt.register_verifier(
                    c.verifier.adapter_key, BulletManipulationVerifier(env)
                )
                routes[skill] = "panda"
                steps.append(ProgramStep(skill, skill, inputs_for(skill, p, env)))
        elif group in {
            "flight-takeoff-waypoint",
            "flight-hover-yaw-hold",
            "flight-track-brake-hold",
        }:
            from atomic_skill_backends.flight_backend import (
                FlightBackend,
                FlightEnvironment,
                FlightVerifier,
            )
            from atomic_skill_backends.pyflyt_plant import PyFlytPlant
            from run_catalog_flight import inputs_for

            takeoff = group == "flight-takeoff-waypoint"
            p = PyFlytPlant(
                seed=32, start_position=(0, 0, 0.05) if takeoff else (0, 0, 1)
            )
            if group == "flight-track-brake-hold":
                p.drone.z_PIDs[0].kd[:] = 0.0
                p.vertical_controller_gains = [0.4, 0.1, 0.0]
                p.vertical_controller_profile = "cf2x_vertical_v3_no_derivative"
            p.warm_hover(seconds=1.0 if takeoff else 6.0)
            env = FlightEnvironment(p)
            rt.register_environment("flight", env)
            initial = np.asarray(p.current["position_m"])
            yaw = p.current["rpy_rad"][2]
            sequence = {
                "flight-takeoff-waypoint": ["F01", "F04"],
                "flight-hover-yaw-hold": ["F03", "F06", "F03"],
                "flight-track-brake-hold": ["F05", "F08", "F03"],
            }[group]
            for index, skill in enumerate(sequence):
                inputs = inputs_for(skill, p, env)
                if takeoff and skill == "F04":
                    inputs["target_position_m"] = (initial + [0.15, 0, 0.6]).tolist()
                if skill == "F03" and index == 2:
                    prior = "F061" if group == "flight-hover-yaw-hold" else "F081"
                    inputs.update(
                        hold_position_m={"$step": prior + ".outputs.final_position_m"},
                        yaw_rad=yaw + (0.3 if group == "flight-hover-yaw-hold" else 0),
                    )
                c = registry.resolve(skill)
                rt.register_backend(
                    c.executor.adapter_key, FlightBackend(), replace_existing=True
                )
                rt.register_verifier(
                    c.verifier.adapter_key, FlightVerifier(env), replace_existing=True
                )
                routes[skill] = "flight"
                steps.append(ProgramStep(skill + str(index), skill, inputs))
        else:
            from atomic_skill_backends.bullet_interaction_backend import (
                InteractionBackend,
                InteractionEnvironment,
                InteractionVerifier,
            )
            from atomic_skill_backends.bullet_manipulation_backend import (
                BulletManipulationBackend,
                BulletManipulationEnvironment,
                BulletManipulationVerifier,
            )
            from atomic_skill_backends.bullet_manipulation_plant import (
                BulletManipulationPlant,
            )
            from run_catalog_interactions import inputs_for as interaction_inputs
            from run_catalog_panda import inputs_for as panda_inputs

            sequences = {
                "grasp-lift-hold": ["G03", "I06", "G10"],
                "grasp-lift-force-hold": ["G03", "I06", "G09", "G10"],
                "grasp-lift-force-place": ["G03", "I06", "G09", "I08"],
                "grasp-flip-restore": ["G03", "I06", "I12", "I12"],
                "grasp-align-hold": ["G03", "I06", "I09", "G09", "G10"],
                "grasp-pull-lift": ["G03", "I02", "I06"],
            }
            sequence = sequences[group]
            p = BulletManipulationPlant(
                object_between_fingers=True,
                receiver=group == "grasp-insert-extract",
                coupled_fingers=group
                in {
                    "grasp-lift-force-place",
                    "grasp-align-hold",
                    "grasp-lift-force-hold",
                },
            )
            initial = json.loads(json.dumps(p.current))
            if group == "grasp-lift-force-place":
                p.sim.changeDynamics(
                    p.support, -1, contactStiffness=5000, contactDamping=10
                )
            holder = BulletManipulationEnvironment(p)
            interaction = InteractionEnvironment(holder)
            rt.register_environment("holder", holder)
            rt.register_environment("interaction", interaction)
            for index, skill in enumerate(sequence):
                is_hand = skill.startswith("G")
                inputs = (
                    panda_inputs(skill, p, holder)
                    if is_hand
                    else interaction_inputs(skill, p, holder, interaction, initial)
                )
                if "attachment_id" in inputs or skill == "G10":
                    inputs["attachment_id"] = {"$step": "G030.outputs.attachment_id"}
                if skill == "I06" and group == "grasp-flip-restore":
                    inputs["height_m"] = 0.14
                if skill == "I09" and not p.receiver_geometry:
                    inputs["target_object_pose"][2] += 0.06
                if skill == "I12" and index == 3:
                    inputs["angle_rad"] = -float(np.pi / 2)
                if skill == "I09" and group == "grasp-align-hold":
                    inputs["position_tolerance_m"] = 0.002
                c = registry.resolve(skill)
                rt.register_backend(
                    c.executor.adapter_key,
                    BulletManipulationBackend() if is_hand else InteractionBackend(),
                    replace_existing=True,
                )
                rt.register_verifier(
                    c.verifier.adapter_key,
                    BulletManipulationVerifier(holder)
                    if is_hand
                    else InteractionVerifier(interaction),
                    replace_existing=True,
                )
                routes[skill] = "holder" if is_hand else "interaction"
                steps.append(ProgramStep(skill + str(index), skill, inputs))

        class Runner(SkillRuntimeProgramRunner):
            def run(self, skill, inputs, **kwargs):
                result = super().run(skill, inputs, **kwargs)
                if skill == "G03" and result.success and interaction is not None:
                    interaction.calibrate_attachment()
                return result

        program = AtomicProgram(
            program_id=directory.name + ":" + group, steps=tuple(steps)
        )
        initial_state = json.loads(json.dumps(p.current))
        save_json(directory / "program.json", program.to_dict())
        caps = frozenset().union(
            *(registry.resolve(s.skill).requires_capabilities for s in steps)
        )
        result = AtomicProgramExecutor(
            registry, Runner(rt, environment_by_skill=routes)
        ).execute(
            program,
            context=ExecutionContext(episode_id=directory.name, capabilities=caps),
        )
        raw = result.to_dict()
        # Independent atomic oracles cover each goal. The final raw world is
        # preserved with the program, without resets, retries or hidden motion.
        save_json(directory / "program_result.json", raw)
        checked = len({x["skill"] for x in raw["steps"]}) >= 2 and all(
            x["result"]["status"] == "succeeded"
            and x["result"]["verification"]["verdict"] == "passed"
            and x["result"]["verification"]["independent"]
            and x["result"]["observation"]["environment_executed"]
            and bool(x["result"]["outputs"])
            and x["attempts"] == 1
            for x in raw["steps"]
        )
        goal_metrics = {}
        final_goal = False
        if raw["status"] == "succeeded":
            if group.startswith("grasp-"):
                from atomic_skill_backends.bullet_interaction_backend import (
                    support_force,
                )
                from atomic_skill_backends.ee_motion_backend import (
                    orientation_error_rad,
                )

                start = np.asarray(initial_state["object"]["pose"])
                end = np.asarray(p.current["object"]["pose"])
                attachment = raw["steps"][0]["result"]["outputs"]["attachment_id"]
                held = holder.attachment_valid(attachment)
                goal_metrics.update(
                    attachment_valid=held, displacement_m=(end[:3] - start[:3]).tolist()
                )
                if group == "grasp-lift-force-place":
                    force = support_force(p.current, p.support)
                    goal_metrics["support_force_n"] = force
                    final_goal = held and force >= 0.25
                elif group == "grasp-flip-restore":
                    angle = orientation_error_rad(start[3:], end[3:])
                    goal_metrics["orientation_restore_error_rad"] = float(angle)
                    final_goal = held and angle <= 0.06 and end[2] - start[2] >= 0.12
                elif group == "grasp-align-hold":
                    target = next(
                        x.inputs["target_object_pose"]
                        for x in steps
                        if x.skill == "I09"
                    )
                    error = float(np.linalg.norm(end[:3] - target[:3]))
                    goal_metrics["final_alignment_error_m"] = error
                    final_goal = held and error <= 0.004
                elif group == "grasp-pull-lift":
                    error = float(
                        np.linalg.norm((end[:3] - start[:3]) - [-0.04, 0, 0.06])
                    )
                    goal_metrics["final_displacement_error_m"] = error
                    final_goal = held and error <= 0.006
                else:
                    final_goal = held and end[2] - start[2] >= 0.056
            elif group.startswith("ground-"):
                speed = float(np.linalg.norm(p.current["raw_velocity_mps"][:2]))
                goal_metrics.update(final_speed_mps=speed, stop_gate=p.stop_gate)
                final_goal = speed <= 0.02 and p.stop_gate
            elif group.startswith("flight-"):
                final_inputs = steps[-1].inputs
                if group == "flight-takeoff-waypoint":
                    target = final_inputs["target_position_m"]
                else:
                    target = raw["steps"][-2]["result"]["outputs"]["final_position_m"]
                error = float(
                    np.linalg.norm(np.asarray(p.current["raw_position_m"]) - target)
                )
                speed = float(np.linalg.norm(p.current["raw_velocity_mps"]))
                goal_metrics.update(final_position_error_m=error, final_speed_mps=speed)
                final_goal = error <= 0.08 and speed <= 0.04
        payload = {
            "group": group,
            "program_result": raw,
            "passed": bool(raw["status"] == "succeeded" and checked and final_goal),
            "initial_state": initial_state,
            "final_goal_verification": {
                "passed": bool(final_goal),
                "metrics": goal_metrics,
                "independent_raw_state": True,
            },
            "final_state": p.current if hasattr(p, "current") else p.trace[-1],
            "reset_between_steps": False,
            "max_attempts_per_step": 1,
            "final_verification_scope": "all sequential independent atomic goals, final raw world retained",
        }
        save_json(directory / "result.json", payload)
        return payload
    finally:
        if p is not None:
            save_json(
                directory / "physics_trajectory.json",
                {
                    "states": p.trace,
                    "commands": getattr(p, "command_trace", getattr(p, "commands", [])),
                },
            )
            p.close()


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--group", required=True)
    a.add_argument("--trials", type=int, default=50)
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for i in range(args.trials):
        d = args.output / f"trial-{i:03d}"
        d.mkdir()
        try:
            r = run(args.group, d, args.project)
            row = {
                "trial": i,
                "passed": r["passed"],
                "status": r["program_result"]["status"],
            }
        except Exception as e:
            row = {
                "trial": i,
                "passed": False,
                "status": "infrastructure_error",
                "error": str(e),
            }
            save_json(
                d / "infrastructure_error.json",
                {"error": str(e), "traceback": traceback.format_exc()},
            )
        rows.append(row)
        save_json(
            args.output / "summary.json",
            {
                "group": args.group,
                "trials": len(rows),
                "passed": sum(x["passed"] for x in rows),
                "records": rows,
            },
        )
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
