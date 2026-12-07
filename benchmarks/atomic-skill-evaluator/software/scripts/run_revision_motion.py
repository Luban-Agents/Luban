"""Fresh raw-state verified SDK calls, one owned physical scene per seed."""

import argparse
import json
import traceback
from pathlib import Path

from atomic_skill_backends.timed_sensing_backend import (
    TimedSensingBackend,
    TimedSensingEnvironment,
    TimedSensingVerifier,
)
from followup_support import (
    CAPABILITIES,
    ProbeSession,
    motion_inputs,
    save_json,
    state_inputs,
)
from run_catalog_sensing import NativeSensorIO

from omni_atomic_skills import ExecutionContext


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--budget", type=Path, required=True)
    p.add_argument("--seeds", type=int, nargs="+", required=True)
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for seed in a.seeds:
        s = None
        try:
            s = ProbeSession(
                a.project,
                a.output / f"seed-{seed}",
                a.budget,
                seed=seed,
                max_steps=240,
                hold_position_during_rotation=True,
                deterministic_initialization=True,
            )
            for skill, spec in [
                ("P12", {}),
                ("M01", {"distance": 0.03}),
                ("M02", {}),
                ("M03", {"angle": 0.15}),
                ("M04", {"angle": 0.15, "delta": [0.02, 0.01, 0]}),
            ]:
                s.step(s.zero_action)
                inputs = (
                    state_inputs()
                    if skill == "P12"
                    else motion_inputs({"skill": skill, **spec}, s.reference)
                )
                r = s.execute(skill, inputs)
                row = {"seed": seed, "skill": skill, "result": r.to_dict()}
                rows.append(row)
                print(
                    json.dumps(
                        {
                            "seed": seed,
                            "skill": skill,
                            "status": r.status.value,
                            "reason": r.verification.reason,
                        }
                    ),
                    flush=True,
                )
            io = NativeSensorIO(s)
            io.calibrate()
            env = TimedSensingEnvironment(io)
            s.runtime.register_environment("sensing", env)
            common = {"verification_profile_ref": "profile://catalog64/native-ft-v1"}
            for skill, inputs in [
                (
                    "P10",
                    dict(
                        sensor_id=io.sensor_id,
                        target_frame=io.sensor_frame,
                        max_age_ms=1000,
                    ),
                ),
                (
                    "P11",
                    dict(
                        sensor_stream_ref=io.stream_ref,
                        window_ms=1000,
                        force_threshold_n=1.0,
                        link_filter=[io.sensor_link],
                    ),
                ),
                (
                    "M06",
                    dict(
                        duration_s=2.0,
                        position_tolerance_m=0.004,
                        orientation_tolerance_rad=0.04,
                        max_external_force_n=15.0,
                        max_state_age_ms=1000,
                    ),
                ),
            ]:
                c = s.runtime.registry.resolve(skill)
                s.runtime.register_backend(
                    c.executor.adapter_key, TimedSensingBackend()
                )
                s.runtime.register_verifier(
                    c.verifier.adapter_key, TimedSensingVerifier(io)
                )
                r = s.runtime.execute(
                    skill,
                    {**common, **inputs},
                    environment_key="sensing",
                    context=ExecutionContext(
                        episode_id=s.episode_id,
                        capabilities=CAPABILITIES
                        | {"force_torque_sensor", "contact_detector"},
                    ),
                )
                row = {
                    "seed": seed,
                    "skill": skill,
                    "inputs": {**common, **inputs},
                    "result": r.to_dict(),
                    "raw_sensor_reference": io.references,
                }
                rows.append(row)
                save_json(s.output / (skill + "_result.json"), row)
                print(
                    json.dumps(
                        {
                            "seed": seed,
                            "skill": skill,
                            "status": r.status.value,
                            "reason": r.verification.reason,
                        }
                    ),
                    flush=True,
                )
        except Exception as e:
            row = {
                "seed": seed,
                "status": "infrastructure_error",
                "error": str(e),
                "traceback": traceback.format_exc(),
            }
            rows.append(row)
            print(json.dumps(row), flush=True)
        finally:
            if s is not None:
                s.close()
            save_json(a.output / "summary.json", {"records": rows})


if __name__ == "__main__":
    main()
