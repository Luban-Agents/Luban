"""Acquire a live RGB-D window while a native gantry excites a passive slider."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json

from atomic_skill_backends.articulation_rgbd_backend import (
    ArticulationEnvironment,
    ArticulationVerifier,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.mechanism_backend import MechanismBackend
from atomic_skill_backends.mujoco_mechanism_plant import MechanismPlant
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
    import mujoco
    from PIL import Image

    p = MechanismPlant("slider", args.output)
    p.establish_contact()
    camera_id = p.model.camera("observation").id
    # Registered fixed overhead camera calibration, installed before acquisition.
    from scipy.spatial.transform import Rotation

    x = np.array([0.6, 0.8, 0])
    z = np.array([0.2, -0.15, 0.45])
    z /= np.linalg.norm(z)
    y = np.cross(z, x)
    y /= np.linalg.norm(y)
    q = Rotation.from_matrix(np.column_stack([x, y, z])).as_quat()
    p.model.cam_pos[camera_id] = [0.2, -0.15, 0.75]
    p.model.cam_quat[camera_id] = [q[3], *q[:3]]
    mujoco.mj_forward(p.model, p.data)
    renderer = mujoco.Renderer(p.model, height=256, width=256)
    render_options = mujoco.MjvOption()
    render_options.sitegroup[:] = 0
    renderer.update_scene(p.data, camera="observation", scene_option=render_options)
    renderer.render()  # One recorded setup exposure warms the renderer.
    frames, oracle = [], []
    start = time.monotonic()
    try:
        for frame_index in range(16):
            deadline = start + frame_index * 0.1
            if deadline > time.monotonic():
                time.sleep(deadline - time.monotonic())
            renderer.update_scene(
                p.data, camera="observation", scene_option=render_options
            )
            rgb = renderer.render()
            renderer.enable_depth_rendering()
            depth = renderer.render()
            renderer.disable_depth_rendering()
            captured = time.time()
            rgb_path = args.output / f"rgb_{frame_index:02d}.png"
            depth_path = args.output / f"depth_{frame_index:02d}.npy"
            Image.fromarray(rgb).save(rgb_path)
            np.save(depth_path, depth)
            frames.append(
                {
                    "rgb_path": str(rgb_path),
                    "depth_path": str(depth_path),
                    "captured_at_s": captured,
                    "fovy_deg": float(p.model.cam_fovy[camera_id]),
                    "camera_position_m": p.data.cam_xpos[camera_id].tolist(),
                    "camera_rotation_world": p.data.cam_xmat[camera_id]
                    .reshape(3, 3)
                    .tolist(),
                    "depth_type": "metric_m",
                }
            )
            oracle.append(p.capture())
            if frame_index < 15:
                for step in range(10):
                    p.step(
                        p.handle_position(
                            0.003 + 0.045 * (frame_index + (step + 1) / 10) / 15
                        )
                    )
                mujoco.mj_forward(p.model, p.data)
        window = args.output / "rgbd_window.json"
        truth = args.output / "window_oracle.json"
        save_json(window, {"frames": frames})
        save_json(truth, {"frames": oracle})
        cad = {
            "marker_radius_m": 0.015,
            "positive_axis": [1, 0, 0],
            "joint_origin_m": [0, 0, 0.3],
            "limits_m": [0, 0.08],
            "frame_id": "catalog64_fixture",
            "source": "registered mechanism.xml; limits require this prior",
        }
        env = ArticulationEnvironment(window, truth, cad)
        inputs = {
            "rgbd_ref": str(window),
            "object_id": env.object_id,
            "observation_window_s": 1.5,
            "verification_profile_ref": env.profile,
        }
        save_json(
            args.output / "protocol.json",
            {
                "inputs": inputs,
                "seed": 32,
                "cad_prior": cad,
                "position_error_limit_m": 0.004,
                "axis_error_limit_rad": 0.05,
                "line_residual_limit_m": 0.002,
                "setup_rgb_exposures": 1,
                "window_rgbd_frames": 16,
                "debug_sites_rendered": False,
                "acquisition_excitation": (
                    "physical gantry contact; no direct mechanism position writes"
                ),
            },
        )
        registry = SkillRegistry.load_json_files(
            [args.project / "catalogs/v2.2/atomic_skills.json"]
        )
        runtime = SkillRuntime(
            registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
        )
        runtime.register_guard("default", AtomicSemanticGuard())
        c = registry.resolve("P08")
        runtime.register_backend(c.executor.adapter_key, MechanismBackend())
        runtime.register_environment("rgbd", env)
        runtime.register_verifier(c.verifier.adapter_key, ArticulationVerifier(env))
        call = reserve_skill_call(args.budget)
        result = runtime.execute(
            "P08",
            inputs,
            context=ExecutionContext(
                episode_id=args.output.name,
                capabilities=frozenset(c.requires_capabilities),
            ),
            version_constraint="==2.2.0",
            environment_key="rgbd",
        )
        row = {
            "skill": "P08",
            "call_id": call,
            "status": result.status.value,
            "result": result.to_dict(),
        }
        save_json(args.output / "result.json", row)
        print(
            json.dumps(
                {
                    "skill": "P08",
                    "status": row["status"],
                    "verification": row["result"].get("verification"),
                }
            ),
            flush=True,
        )
    finally:
        save_json(
            args.output / "physics_trajectory.json",
            {"states": p.trace, "commands": p.commands},
        )
        renderer.close()
        p.close()


if __name__ == "__main__":
    main()
