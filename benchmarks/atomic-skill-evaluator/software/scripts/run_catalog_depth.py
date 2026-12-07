"""Metric Small depth model against a newly exposed calibrated scene."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json
from PIL import Image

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


class DepthSceneIO:
    def __init__(self, plant, output, eye_delta=None):
        self.plant, self.output = plant, output
        self.eye_delta = np.zeros(3) if eye_delta is None else np.asarray(eye_delta)

    def capture(self):
        p = self.plant
        center = np.array(p.current["object"]["pose"][:3])
        view = p.sim.computeViewMatrix(
            (center + [0.65, -0.4, 0.5] + self.eye_delta).tolist(),
            center.tolist(),
            [0, 0, 1],
        )
        near, far = 0.05, 3.0
        projection = p.sim.computeProjectionMatrixFOV(55, 1, near, far)
        captured = time.time()
        image = p.sim.getCameraImage(
            256,
            256,
            viewMatrix=view,
            projectionMatrix=projection,
            renderer=p.sim.ER_TINY_RENDERER,
        )
        rgb = np.asarray(image[2], dtype=np.uint8).reshape(256, 256, 4)[:, :, :3]
        buffer = np.asarray(image[3]).reshape(256, 256)
        depth = near * far / (far - (far - near) * buffer)
        depth[buffer > 0.9999] = np.nan
        Image.fromarray(rgb).save(self.output / "rgb.png")
        np.save(self.output / "reference_depth_m.npy", depth)
        save_json(
            self.output / "camera_info.json",
            {
                "view_matrix": view,
                "projection_matrix": projection,
                "near_m": near,
                "far_m": far,
                "captured_at_s": captured,
                "distortion": [0, 0, 0, 0, 0],
                "depth_conversion": "near*far/(far-(far-near)*buffer)",
                "rgb_and_depth_registered": True,
            },
        )
        return rgb, {"depth_m": depth, "captured_at_s": captured}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    client = LocalPerceptionClient("metric_depth", 18914)
    save_json(args.output / "model_identity.json", client.healthcheck())
    plant = BulletManipulationPlant(object_between_fingers=True)
    try:
        env = MetricDepthEnvironment(client, DepthSceneIO(plant, args.output))
        inputs = {
            "rgb_ref": env.rgb_ref,
            "camera_info_ref": env.camera_info_ref,
            "depth_range_m": [0.1, 3.0],
            "min_valid_ratio": 0.6,
            "max_age_ms": 5000,
            "verification_profile_ref": env.profile_ref,
        }
        save_json(
            args.output / "protocol.json",
            {
                "inputs": inputs,
                "plant": plant.model_identity(),
                "model_input": "RGB only, no reference depth",
                "rmse_limit_m": 0.2,
                "absolute_relative_error_limit": 0.25,
            },
        )
        registry = SkillRegistry.load_json_files(
            [args.project / "catalogs/v2.2/atomic_skills.json"]
        )
        runtime = SkillRuntime(
            registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
        )
        runtime.register_guard("default", AtomicSemanticGuard())
        contract = registry.resolve("P04")
        runtime.register_backend(contract.executor.adapter_key, MetricDepthBackend())
        runtime.register_environment("metric-depth", env)
        runtime.register_verifier(
            contract.verifier.adapter_key, MetricDepthVerifier(env)
        )
        call_id = reserve_skill_call(args.budget)
        result = runtime.execute(
            "P04",
            inputs,
            context=ExecutionContext(
                episode_id=args.output.name,
                capabilities=frozenset(contract.requires_capabilities),
            ),
            version_constraint="==2.2.0",
            environment_key="metric-depth",
        )
        save_json(
            args.output / "result.json",
            {
                "skill": "P04",
                "call_id": call_id,
                "status": result.status.value,
                "result": result.to_dict(),
            },
        )
        save_json(args.output / "model_exchange.json", client.last_exchange)
        print(
            json.dumps(
                {
                    "skill": "P04",
                    "status": result.status.value,
                    "verification": result.to_dict().get("verification"),
                }
            ),
            flush=True,
        )
    finally:
        plant.close()


if __name__ == "__main__":
    main()
