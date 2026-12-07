"""Freeze scale from a known blue-plane calibration target; test unseen views."""

from __future__ import annotations

import argparse
import json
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
    cal = args.output / "calibration"
    cal.mkdir()
    p = BulletManipulationPlant(object_between_fingers=True)
    try:
        obj = p.current["object"]["pose"]
        shape = p.sim.createVisualShape(
            p.sim.GEOM_BOX,
            halfExtents=[0.35, 0.35, 0.001],
            rgbaColor=[0.05, 0.05, 0.85, 1],
        )
        p.sim.createMultiBody(
            baseMass=0,
            baseVisualShapeIndex=shape,
            basePosition=[obj[0] + 0.25, obj[1] - 0.1, 0.001],
        )
        io = DepthSceneIO(p, cal)
        rgb, _ = io.capture()
        camera = json.loads((cal / "camera_info.json").read_text())
        mask = (
            (rgb[:, :, 2] > 70)
            & (rgb[:, :, 2] > 1.7 * rgb[:, :, 0])
            & (rgb[:, :, 2] > 1.7 * rgb[:, :, 1])
        )
        y, x = np.where(mask)
        view = np.array(camera["view_matrix"]).reshape(4, 4, order="F")
        projection = np.array(camera["projection_matrix"]).reshape(4, 4, order="F")
        inverse = np.linalg.inv(projection @ view)
        points = []
        for clip_z in (-1, 1):
            ndc = np.column_stack(
                [
                    2 * (x + 0.5) / 256 - 1,
                    1 - 2 * (y + 0.5) / 256,
                    np.full(len(x), clip_z),
                    np.ones(len(x)),
                ]
            )
            h = ndc @ inverse.T
            points.append(h[:, :3] / h[:, 3:])
        direction = points[1] - points[0]
        factor = (0.002 - points[0][:, 2]) / direction[:, 2]
        world = points[0] + factor[:, None] * direction
        camera_points = np.column_stack([world, np.ones(len(world))]) @ view.T
        expected = -camera_points[:, 2]
        response = client.analyze(
            {"video.robot0_agentview_left": rgb},
            queries=["depth"],
            session_id=args.output.name + ":calibration",
            frame_index=0,
            task={"depth_range_m": [0.01, 20]},
        )
        raw = np.load(response["raw_answers"][0]["depth_ref"])
        pred = raw[y, x]
        valid = (
            np.isfinite(pred)
            & (pred > 0.01)
            & np.isfinite(expected)
            & (expected > 0.1)
            & (expected < 3)
        )
        if valid.sum() < 100:
            raise RuntimeError("Registered calibration board not sufficiently observed")
        design = np.column_stack([pred[valid], np.ones(int(valid.sum()))])
        scale, offset = map(float, np.linalg.lstsq(design, expected[valid], rcond=None)[0])
        print("affine calibration", scale, offset, flush=True)
        path = args.output / "frozen_scale_calibration.json"
        save_json(
            path,
            {
                "scale": scale,
                "offset_m": offset,
                "pixels": int(valid.sum()),
                "known_target_top_z_m": 0.002,
                "expected_depth_source": (
                    "registered plane and camera intrinsics/extrinsics; "
                    "not test depth buffer"
                ),
                "test_oracle_used": False,
                "calibration_model_call_ids": response["model_call_ids"],
                "frozen_before_test": True,
            },
        )
        save_json(cal / "model_exchange.json", client.last_exchange)
    finally:
        p.close()
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    records = []
    for i, delta in enumerate(([0.06, 0.03, 0.01], [-0.05, 0.02, 0.06])):
        directory = args.output / f"new_view_{i}"
        directory.mkdir()
        p = BulletManipulationPlant(object_between_fingers=True)
        try:
            env = MetricDepthEnvironment(
                client,
                DepthSceneIO(p, directory, eye_delta=delta),
                scale_calibration=path,
            )
            inputs = {
                "rgb_ref": env.rgb_ref,
                "camera_info_ref": env.camera_info_ref,
                "depth_range_m": [0.1, 3],
                "min_valid_ratio": 0.6,
                "max_age_ms": 5000,
                "verification_profile_ref": env.profile_ref,
            }
            save_json(
                directory / "protocol.json",
                {
                    "inputs": inputs,
                    "seed": 32,
                    "eye_delta_m": delta,
                    "scale_calibration_ref": str(path),
                    "scale": scale,
                "offset_m": offset,
                    "test_reference_depth_not_used_by_predictor": True,
                    "rmse_limit_m": 0.2,
                    "absrel_limit": 0.25,
                },
            )
            rt = SkillRuntime(
                registry, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
            )
            rt.register_guard("default", AtomicSemanticGuard())
            c = registry.resolve("P04")
            rt.register_backend(c.executor.adapter_key, MetricDepthBackend())
            rt.register_environment("depth", env)
            rt.register_verifier(c.verifier.adapter_key, MetricDepthVerifier(env))
            call = reserve_skill_call(args.budget)
            result = rt.execute(
                "P04",
                inputs,
                context=ExecutionContext(
                    episode_id=args.output.name + ":" + str(i),
                    capabilities=frozenset(c.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="depth",
            )
            row = {
                "skill": "P04",
                "call_id": call,
                "status": result.status.value,
                "result": result.to_dict(),
            }
            records.append(row)
            save_json(directory / "result.json", row)
            save_json(directory / "model_exchange.json", client.last_exchange)
            print(
                json.dumps(
                    {
                        "skill": "P04",
                        "view": i,
                        "scale": scale,
                "offset_m": offset,
                        "status": row["status"],
                        "verification": row["result"].get("verification"),
                    }
                ),
                flush=True,
            )
        finally:
            p.close()
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "scope": (
                "fixed scale from a separate known target; "
                "novel views of the same scene family"
            ),
        },
    )


if __name__ == "__main__":
    main()
