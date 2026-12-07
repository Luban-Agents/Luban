"""Known-marker RGB-D pose/tracking/affordance with separate physical checks."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json
from PIL import Image

from atomic_skill_backends.bullet_manipulation_backend import (
    BulletManipulationBackend,
    BulletManipulationEnvironment,
    BulletManipulationVerifier,
)
from atomic_skill_backends.bullet_manipulation_plant import BulletManipulationPlant
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.marked_rgbd_backend import (
    MarkedRGBDBackend,
    MarkedRGBDEnvironment,
    MarkedRGBDVerifier,
)
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


class SceneRGBDIO:
    box_width_m = 0.024
    jaw_travel_m = 0.08

    def __init__(self, plant, output):
        self.plant, self.output = plant, output
        self.marker_geometry = plant.marker_geometry
        self.object_id = plant.object_id
        center = np.array(plant.current["object"]["pose"][:3])
        self.eye = center + [0.18, -0.03, 0.03]
        self.view = plant.sim.computeViewMatrix(
            self.eye.tolist(), center.tolist(), [0, 0, 1]
        )
        self.projection = plant.sim.computeProjectionMatrixFOV(40, 1, 0.02, 3)
        self.capture_index = 0
        self.initial_ee = np.array(plant.ee_pose("right"))
        self.tracking_elapsed_s = 0.0
        self.grasp_crosscheck_success = False
        self.last_frame_path = None

    def capture(self):
        captured = time.time()
        image = self.plant.sim.getCameraImage(
            512,
            512,
            viewMatrix=self.view,
            projectionMatrix=self.projection,
            renderer=self.plant.sim.ER_TINY_RENDERER,
            lightAmbientCoeff=0.7,
            lightDiffuseCoeff=0.3,
            lightSpecularCoeff=0,
        )
        rgb = np.asarray(image[2], dtype=np.uint8).reshape(512, 512, 4)[:, :, :3]
        from atomic_skill_backends.robustness import perturb_rgb

        rgb = perturb_rgb(rgb)
        depth = np.asarray(image[3]).reshape(512, 512)
        self.capture_index += 1
        name = f"frame-{self.capture_index:04d}"
        Image.fromarray(rgb).save(self.output / f"{name}.png")
        np.save(self.output / f"{name}-depth-buffer.npy", depth)
        frame = {
            "rgb": rgb,
            "depth_buffer": depth,
            "view_matrix": self.view,
            "projection_matrix": self.projection,
            "camera_eye_m": self.eye,
            "captured_at_s": captured,
        }
        reference = {
            "captured_at_s": captured,
            "simulation_time_s": self.plant.current["time_s"],
            "object_pose": self.plant.current["object"]["pose"],
            "frame_ref": str(self.output / f"{name}.png"),
        }
        save_json(self.output / f"{name}-reference.json", reference)
        self.last_frame_path = str(self.output / f"{name}.png")
        return frame, reference

    def advance_tracking(self, seconds):
        for _ in range(int(round(seconds / self.plant.step_period))):
            self.tracking_elapsed_s += self.plant.step_period
            pose = self.initial_ee.copy()
            pose[:3] += [0.015 * self.tracking_elapsed_s, 0, 0.01]
            self.plant.set_ee_target("right", pose.tolist())
            self.plant.step()

    def save_region(self, mask):
        path = self.output / f"region-{self.capture_index:04d}.png"
        Image.fromarray(mask.astype(np.uint8) * 255).save(path)
        return str(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    p = BulletManipulationPlant(object_between_fingers=True, markers=True)
    io = SceneRGBDIO(p, args.output)
    env, holder = MarkedRGBDEnvironment(io), BulletManipulationEnvironment(p)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    runtime = SkillRuntime(
        registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
    )
    runtime.register_guard("default", AtomicSemanticGuard())
    runtime.register_environment("rgbd", env)
    runtime.register_environment("grasp", holder)
    records = []
    try:
        for number, skill in enumerate(["P03", "G03", "P07", "P05"]):
            contract = registry.resolve(skill)
            if skill == "G03":
                inputs = {
                    "object_id": p.object_id,
                    "target_force_n": 6,
                    "force_tolerance_n": 1,
                    "max_width_travel_m": 0.06,
                    "speed_mps": 0.01,
                    "verification_profile_ref": holder.profile_ref,
                }
                runtime.register_backend(
                    contract.executor.adapter_key, BulletManipulationBackend()
                )
                runtime.register_verifier(
                    contract.verifier.adapter_key, BulletManipulationVerifier(holder)
                )
            else:
                inputs = {"verification_profile_ref": env.profile_ref}
                if skill == "P05":
                    inputs.update(
                        observation_stream_ref=env.stream_ref,
                        target_id=io.object_id,
                        horizon_s=2,
                        sample_rate_hz=10,
                        target_frame="bench_world",
                        min_valid_sample_ratio=0.9,
                        max_sample_age_ms=1000,
                    )
                else:
                    inputs.update(rgbd_ref=env.rgbd_ref, object_id=io.object_id)
                    if skill == "P03":
                        inputs["target_frame"] = "bench_world"
                    else:
                        inputs.update(
                            object_pose=p.current["object"]["pose"],
                            candidate_affordances=["grasp", "push"],
                            frame_id="bench_world",
                        )
                runtime.register_backend(
                    contract.executor.adapter_key,
                    MarkedRGBDBackend(),
                    replace_existing=True,
                )
                runtime.register_verifier(
                    contract.verifier.adapter_key,
                    MarkedRGBDVerifier(env),
                    replace_existing=True,
                )
            save_json(
                args.output / f"{number}_{skill}_protocol.json",
                {
                    "inputs": inputs,
                    "model": p.model_identity(),
                    "camera_eye_m": io.eye.tolist(),
                    "view_matrix": io.view,
                    "projection_matrix": io.projection,
                    "position_error_limit_m": 0.002,
                    "orientation_error_limit_rad": 0.07,
                    "registration_residual_limit_m": 0.0015,
                    "affordance_crosscheck_already_available": (
                        io.grasp_crosscheck_success
                    ),
                },
            )
            call_id = reserve_skill_call(args.budget)
            result = runtime.execute(
                skill,
                inputs,
                context=ExecutionContext(
                    episode_id=f"{args.output.name}:{number}:{skill}",
                    capabilities=frozenset(contract.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="grasp" if skill == "G03" else "rgbd",
            )
            row = {
                "skill": skill,
                "call_id": call_id,
                "status": result.status.value,
                "result": result.to_dict(),
                "step": number,
            }
            records.append(row)
            save_json(args.output / f"{number}_{skill}_result.json", row)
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
            if skill == "G03":
                io.grasp_crosscheck_success = result.success
            save_json(args.output / "partial_summary.json", {"records": records})
        save_json(
            args.output / "summary.json",
            {
                "records": records,
                "scope": (
                    "known instrumented object, "
                    "no markerless pose or general affordance claim"
                ),
            },
        )
    finally:
        save_json(
            args.output / "physics_trajectory.json",
            {
                "states": p.trace,
                "commands": p.command_trace,
                "model": p.model_identity(),
            },
        )
        p.close()


if __name__ == "__main__":
    main()
