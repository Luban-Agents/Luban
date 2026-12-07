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
            "ground-map-region",
            "ground-move-turn-stop",
            "ground-move-stop",
        }:
            from atomic_skill_backends.bullet_ground_backend import (
                GroundBackend,
                GroundEnvironment,
                GroundVerifier,
            )
            from atomic_skill_backends.bullet_ground_plant import BulletGroundPlant
            from run_catalog_ground import inputs_for

            p = BulletGroundPlant(seed=32)
            if group == "ground-map-region":
                for _ in range(120):
                    p.step(0.08, 0)
                for _ in range(40):
                    p.step(0, 0)
            env = GroundEnvironment(p, directory)
            rt.register_environment("ground", env)
            sequence = (
                ["N01", "N02", "N03"]
                if group == "ground-map-region"
                else ["M08", "M10"]
                if group == "ground-move-stop"
                else ["M09", "M08", "M10"]
            )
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
        elif group in {"flight-hover-waypoint-yaw-hold", "flight-trajectory-yaw"}:
            from atomic_skill_backends.flight_backend import (
                FlightBackend,
                FlightEnvironment,
                FlightVerifier,
            )
            from atomic_skill_backends.pyflyt_plant import PyFlytPlant
            from run_catalog_flight import inputs_for

            p = PyFlytPlant(seed=32, start_position=(0, 0, 1))
            p.warm_hover()
            env = FlightEnvironment(p)
            rt.register_environment("flight", env)
            initial = np.asarray(p.current["position_m"])
            yaw = p.current["rpy_rad"][2]
            sequence = (
                ["F05", "F06"]
                if group == "flight-trajectory-yaw"
                else ["F03", "F04", "F06", "F03"]
            )
            for index, skill in enumerate(sequence):
                inputs = inputs_for(skill, p, env)
                if index == 3:
                    inputs.update(
                        hold_position_m={"$step": "F062.outputs.final_position_m"},
                        yaw_rad=yaw + 0.45,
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
                "grasp-force-hold": ["G03", "G09", "G10"],
                "grasp-pull": ["G03", "I02"],
                "grasp-lift-align-place": ["G03", "I06", "I09", "I08"],
                "grasp-lift-flip": ["G03", "I06", "I12"],
                "grasp-insert-extract": ["G03", "I06", "I09", "I10", "I11"],
            }
            sequence = sequences[group]
            p = BulletManipulationPlant(
                object_between_fingers=True,
                receiver=group == "grasp-insert-extract",
                coupled_fingers=group == "grasp-lift-align-place",
            )
            initial = json.loads(json.dumps(p.current))
            if group == "grasp-lift-align-place":
                p.sim.changeDynamics(
                    p.support, -1, contactStiffness=5000, contactDamping=10
                )
            holder = BulletManipulationEnvironment(p)
            interaction = InteractionEnvironment(holder)
            rt.register_environment("holder", holder)
            rt.register_environment("interaction", interaction)
            for skill in sequence:
                is_hand = skill.startswith("G")
                inputs = (
                    panda_inputs(skill, p, holder)
                    if is_hand
                    else interaction_inputs(skill, p, holder, interaction, initial)
                )
                if "attachment_id" in inputs or skill == "G10":
                    inputs["attachment_id"] = {"$step": "G03.outputs.attachment_id"}
                if skill == "I06" and group == "grasp-lift-flip":
                    inputs["height_m"] = 0.12
                if skill == "I09" and not p.receiver_geometry:
                    inputs["target_object_pose"][2] += 0.06
                c = registry.resolve(skill)
                rt.register_backend(
                    c.executor.adapter_key,
                    BulletManipulationBackend() if is_hand else InteractionBackend(),
                )
                rt.register_verifier(
                    c.verifier.adapter_key,
                    BulletManipulationVerifier(holder)
                    if is_hand
                    else InteractionVerifier(interaction),
                )
                routes[skill] = "holder" if is_hand else "interaction"
                steps.append(ProgramStep(skill, skill, inputs))

        class Runner(SkillRuntimeProgramRunner):
            def run(self, skill, inputs, **kwargs):
                result = super().run(skill, inputs, **kwargs)
                if skill == "G03" and result.success and interaction is not None:
                    interaction.calibrate_attachment()
                return result

        program = AtomicProgram(
            program_id=directory.name + ":" + group, steps=tuple(steps)
        )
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
        checked = bool(raw["steps"]) and all(
            x["result"]["status"] == "succeeded"
            and x["result"]["verification"]["independent"]
            for x in raw["steps"]
        )
        payload = {
            "group": group,
            "program_result": raw,
            "passed": raw["status"] == "succeeded" and checked,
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
