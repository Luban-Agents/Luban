"""Execute U01/U02 with native servo dynamics and one actual RGB exposure."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from followup_support import reserve_skill_call, save_json
from scipy.spatial.transform import Rotation

from atomic_skill_backends.bullet_gimbal_backend import (
    GimbalBackend,
    GimbalEnvironment,
    GimbalPlant,
    GimbalVerifier,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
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
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    p = GimbalPlant(args.output)
    env = GimbalEnvironment(p)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    runtime = SkillRuntime(
        registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
    )
    runtime.register_guard("default", AtomicSemanticGuard())
    runtime.register_environment("gimbal", env)
    records = []
    try:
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
            if skill == "U01":
                inputs.update(
                    target_orientation=Rotation.from_euler("ZYX", [0.2, -0.15, 0])
                    .as_quat()
                    .tolist(),
                    max_angular_speed_radps=0.3,
                    orientation_tolerance_rad=0.01,
                    max_duration_s=8,
                )
            else:
                inputs.update(
                    geotag_mode="local_pose", max_sync_error_ms=50, max_duration_s=8
                )
            save_json(
                args.output / (skill + "_protocol.json"),
                {
                    "skill": skill,
                    "inputs": inputs,
                    "seed": 32,
                    "model": (
                        "native two-axis motor plant; "
                        "registered URDF in result directory"
                    ),
                    "camera_offset_m": p.camera_offset,
                },
            )
            contract = registry.resolve(skill)
            runtime.register_backend(contract.executor.adapter_key, GimbalBackend())
            runtime.register_verifier(
                contract.verifier.adapter_key, GimbalVerifier(env)
            )
            call = reserve_skill_call(args.budget)
            result = runtime.execute(
                skill,
                inputs,
                context=ExecutionContext(
                    episode_id=args.output.name + ":" + skill,
                    capabilities=frozenset(contract.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="gimbal",
            )
            row = {
                "skill": skill,
                "status": result.status.value,
                "call_id": call,
                "result": result.to_dict(),
            }
            records.append(row)
            save_json(args.output / (skill + "_result.json"), row)
            save_json(args.output / "partial_summary.json", {"records": records})
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": row["status"],
                        "reason": result.to_dict()
                        .get("verification", {})
                        .get("reason"),
                    }
                ),
                flush=True,
            )
    finally:
        save_json(
            args.output / "physics_trajectory.json",
            {"states": p.trace, "commands": p.commands},
        )
        p.close()
    save_json(args.output / "summary.json", {"records": records})


if __name__ == "__main__":
    main()
