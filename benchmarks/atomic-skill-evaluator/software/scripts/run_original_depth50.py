"""Frozen camera operating envelope, RGB depth inference, held-out view seeds."""

import argparse
import json
import os
import traceback
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json
from run_catalog_depth import DepthSceneIO

from atomic_skill_backends.bullet_manipulation_plant import BulletManipulationPlant
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.metric_depth_backend import (
    MetricDepthBackend,
    MetricDepthEnvironment,
    MetricDepthVerifier,
)
from atomic_skill_backends.perception_client import LocalPerceptionClient
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--seed-start", type=int, default=4000)
    a.add_argument("--trials", type=int, default=50)
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    calibration = args.root / "affine_depth_pilot/frozen_scale_calibration.json"
    client = LocalPerceptionClient(
        "metric_depth", int(os.environ.get("ATOMIC_DEPTH_PORT", "18914"))
    )
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.5/atomic_skills.json"]
    )
    c = registry.resolve("P04")
    save_json(
        args.output / "protocol.json",
        {
            "model": client.healthcheck(),
            "scale_calibration_ref": str(calibration),
            "camera_eye_delta_center_m": [0.06, 0.03, 0.01],
            "independent_camera_jitter_m": [-0.02, 0.02],
            "trial_seeds": list(range(args.seed_start, args.seed_start + args.trials)),
            "frozen_before_trial_0": True,
            "no_prediction_based_filter": True,
            "rmse_limit_m": 0.2,
            "absrel_limit": 0.25,
            "min_valid_ratio": 0.6,
            "inputs_to_model": "RGB only",
            "scope": "same tabletop scene family, controlled viewpoint envelope",
        },
    )
    rows = []
    for i in range(args.trials):
        d = args.output / f"trial-{i:03d}"
        d.mkdir()
        p = None
        row = {"trial": i, "skill": "P04", "passed": False}
        try:
            rng = np.random.default_rng(args.seed_start + i)
            delta = np.array([0.06, 0.03, 0.01]) + rng.uniform(-0.02, 0.02, 3)
            p = BulletManipulationPlant(object_between_fingers=True)
            p.sim.changeVisualShape(
                p.object_body,
                -1,
                rgbaColor=[float(x) for x in [*rng.uniform(0.15, 0.85, 3), 1.0]],
            )
            env = MetricDepthEnvironment(
                client,
                DepthSceneIO(p, d, eye_delta=delta),
                scale_calibration=calibration,
            )
            rt = SkillRuntime(
                registry, event_sink=JsonlEventSink(d / "runtime_events.jsonl")
            )
            rt.register_guard("default", AtomicSemanticGuard())
            rt.register_backend(c.executor.adapter_key, MetricDepthBackend())
            rt.register_environment("depth", env)
            rt.register_verifier(c.verifier.adapter_key, MetricDepthVerifier(env))
            inputs = {
                "rgb_ref": env.rgb_ref,
                "camera_info_ref": env.camera_info_ref,
                "depth_range_m": [0.1, 3.0],
                "min_valid_ratio": 0.6,
                "max_age_ms": 5000,
                "verification_profile_ref": env.profile_ref,
            }
            reserve_skill_call(args.root / "skill_budget.json")
            result = rt.execute(
                "P04",
                inputs,
                context=ExecutionContext(
                    episode_id=f"original-P04-{i}",
                    capabilities=frozenset(c.requires_capabilities),
                ),
                environment_key="depth",
            )
            row.update(
                passed=result.success,
                inputs=inputs,
                eye_delta_m=delta.tolist(),
                result=result.to_dict(),
            )
            save_json(d / "model_exchange.json", client.last_exchange)
        except Exception as e:
            row.update(
                error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()
            )
        finally:
            if p is not None:
                p.close()
        save_json(d / "result.json", row)
        rows.append(row)
        save_json(
            args.output / "summary.json",
            {
                "skill": "P04",
                "trials": len(rows),
                "passed": sum(x["passed"] for x in rows),
                "records": [
                    {
                        "trial": x["trial"],
                        "passed": x["passed"],
                        "error": x.get("error"),
                    }
                    for x in rows
                ],
            },
        )
        print(
            json.dumps(
                {"trial": i, "passed": row["passed"], "error": row.get("error")}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
