"""Execute a registered native power grasp after a real supported pregrasp."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import gymnasium as gym
import gymnasium_robotics
from followup_support import reserve_skill_call, save_json

from atomic_skill_backends.dexterous_hand_backend import HandBackend
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.shadow_grasp_backend import (
    ShadowContactEnvironment,
    ShadowContactVerifier,
    ShadowGraspEnvironment,
    ShadowGraspVerifier,
)
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--contact-read", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    gym.register_envs(gymnasium_robotics)
    native = gym.make(
        "HandManipulateBlock_ContinuousTouchSensors-v1", relative_control=False
    )
    native.reset(seed=32)
    env = ShadowGraspEnvironment(native)
    try:
        env.warm_pregrasp()
        inputs = {
            "object_id": env.object_id,
            "target_force_n": 0.7,
            "force_tolerance_n": 0.25,
            "verification_profile_ref": env.profile_ref,
            "grasp_mode": "power",
            "finger_ids": env.fingers,
            "grasp_profile_ref": env.grasp_profile_ref,
            "closure_scale": 0.25,
            "max_slip_score": 0.2,
        }
        save_json(
            args.output / "protocol.json",
            {
                "inputs": inputs,
                "seed": 32,
                "native_environment": "HandManipulateBlock_ContinuousTouchSensors-v1",
                "peak_force_limit_n": 5,
                "post_closure_hold_s": 0.5,
                "slip_scale_m": 0.005,
                "initial_state": env.references[-1],
                "pregrasp_not_object_pose_injected": True,
            },
        )
        registry = SkillRegistry.load_json_files(
            [args.project / "catalogs/v2.2/atomic_skills.json"]
        )
        rt = SkillRuntime(
            registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
        )
        rt.register_guard("default", AtomicSemanticGuard())
        c = registry.resolve("G05")
        rt.register_backend(c.executor.adapter_key, HandBackend())
        rt.register_environment("hand", env)
        rt.register_verifier(c.verifier.adapter_key, ShadowGraspVerifier(env))
        call = reserve_skill_call(args.budget)
        result = rt.execute(
            "G05",
            inputs,
            context=ExecutionContext(
                episode_id=args.output.name,
                capabilities=frozenset(c.requires_capabilities),
            ),
            version_constraint="==2.2.0",
            environment_key="hand",
        )
        save_json(
            args.output / "result.json",
            {
                "skill": "G05",
                "call_id": call,
                "status": result.status.value,
                "result": result.to_dict(),
            },
        )
        print(
            json.dumps(
                {
                    "skill": "G05",
                    "status": result.status.value,
                    "verification": result.to_dict().get("verification"),
                }
            ),
            flush=True,
        )
        if args.contact_read and result.status.value == "succeeded":
            contact_env = ShadowContactEnvironment(env)
            c = registry.resolve("P11")
            inputs = {
                "sensor_stream_ref": contact_env.stream,
                "window_ms": 1000,
                "force_threshold_n": 0.02,
                "link_filter": [contact_env.link],
                "verification_profile_ref": contact_env.profile,
            }
            save_json(
                args.output / "contact_protocol.json",
                {
                    "inputs": inputs,
                    "prerequisite_invocation_id": result.invocation_id,
                    "native_sensor_id": contact_env.sensor,
                    "native_site_id": contact_env.site,
                },
            )
            rt.register_backend(c.executor.adapter_key, HandBackend())
            rt.register_environment("contact", contact_env)
            rt.register_verifier(
                c.verifier.adapter_key, ShadowContactVerifier(contact_env)
            )
            call = reserve_skill_call(args.budget)
            contact = rt.execute(
                "P11",
                inputs,
                context=ExecutionContext(
                    episode_id=args.output.name + ":P11",
                    capabilities=frozenset(c.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="contact",
            )
            save_json(
                args.output / "contact_result.json",
                {
                    "skill": "P11",
                    "call_id": call,
                    "status": contact.status.value,
                    "result": contact.to_dict(),
                },
            )
            print(
                json.dumps(
                    {
                        "skill": "P11",
                        "status": contact.status.value,
                        "verification": contact.to_dict()["verification"],
                    }
                ),
                flush=True,
            )
    finally:
        save_json(args.output / "physics_trajectory.json", {"states": env.references})
        native.close()


if __name__ == "__main__":
    main()
