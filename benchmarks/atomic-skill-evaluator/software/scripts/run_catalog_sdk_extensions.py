"""Execute M09/M12 on fresh owned RoboCasa episodes with raw-state checks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from followup_support import ProbeSession, reserve_skill_call, save_json

from atomic_skill_backends.sdk_control_extensions import (
    ExtensionBackend,
    ExtensionEnvironment,
    ExtensionVerifier,
)
from omni_atomic_skills import ExecutionContext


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
    records = []
    for skill in args.skill or ["M09", "M12"]:
        session = None
        try:
            session = ProbeSession(
                args.project,
                args.output / skill,
                args.budget,
                seed=32,
                deterministic_initialization=True,
            )
            env = ExtensionEnvironment(session)
            contract = session.runtime.registry.resolve(skill)
            session.runtime.register_backend(
                contract.executor.adapter_key, ExtensionBackend()
            )
            session.runtime.register_verifier(
                contract.verifier.adapter_key, ExtensionVerifier(env)
            )
            session.runtime.register_environment("extension", env)
            inputs = {"verification_profile_ref": env.profile_ref}
            if skill == "M09":
                inputs.update(
                    angle_rad=0.15,
                    angular_speed_radps=0.15,
                    angle_tolerance_rad=0.015,
                    translation_tolerance_m=0.008,
                )
            else:
                inputs.update(
                    target_stream_ref="stream://catalog64/finite-moving-ee-v1",
                    target_frame="robot0_base",
                    max_steps=180,
                    max_duration_s=9,
                    position_tolerance_m=0.004,
                    orientation_tolerance_rad=0.04,
                )
            save_json(
                session.output / "extension_protocol.json",
                {
                    "inputs": inputs,
                    "initial_reference": session.reference,
                    "target_stream": (
                        "Known finite input; 0.6s moving interval, then fixed target"
                    ),
                    "maximum_target_age_ms": 500,
                    "collision_policy": "stop on any new external contact",
                    "skill_output_scope": (
                        "local goal and constraints; "
                        "full RoboCasa task signal reported separately"
                    ),
                },
            )
            call_id = reserve_skill_call(args.budget)
            result = session.runtime.execute(
                skill,
                inputs,
                context=ExecutionContext(
                    episode_id=session.episode_id,
                    capabilities=frozenset(contract.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="extension",
            )
            row = {
                "skill": skill,
                "call_id": call_id,
                "status": result.status.value,
                "result": result.to_dict(),
            }
            records.append(row)
            save_json(session.output / "result.json", row)
            save_json(
                session.output / "raw_trajectory.json",
                {
                    "states": session.trajectory,
                    "commands": session.actions,
                    "target_packets": env.target_packets,
                },
            )
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": result.status.value,
                        "verification": result.to_dict().get("verification"),
                    }
                ),
                flush=True,
            )
        except Exception as error:
            row = {
                "skill": skill,
                "status": "infrastructure_error",
                "error": f"{type(error).__name__}: {error}",
            }
            records.append(row)
            save_json(args.output / f"{skill}_infrastructure_error.json", row)
            print(json.dumps(row), flush=True)
        finally:
            if session is not None:
                session.close()
            save_json(args.output / "partial_summary.json", {"records": records})
    save_json(args.output / "summary.json", {"records": records})


if __name__ == "__main__":
    main()
