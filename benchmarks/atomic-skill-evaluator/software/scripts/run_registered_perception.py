"""Fifty seeded native rendered scenes, separate geometry oracles, no replay."""

import argparse
import json
import time
import traceback
from pathlib import Path

import numpy as np
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.registered_perception_backend import (
    COLORS,
    PROFILE,
    RegisteredPerceptionBackend,
    RegisteredPerceptionEnvironment,
)
from followup_support import save_json
from PIL import Image

from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
    VerificationResult,
    VerificationVerdict,
)
from omni_atomic_skills.code_policy import (
    AtomicProgram,
    AtomicProgramExecutor,
    ProgramStep,
    SkillRuntimeProgramRunner,
)


class Oracle:
    def __init__(self, truth):
        self.truth = truth

    def verify(self, contract, invocation, observation, context):
        i = invocation.inputs
        o = observation.outputs
        s = contract.skill_id
        t = self.truth
        metrics = {}
        problems = []
        if s in {"P01", "P02"}:
            pred = o.get("detections", o.get("instances", []))
            if len(pred) != len(t["objects"]):
                problems.append("instance_count")
            for color, obj in t["objects"].items():
                candidates = (
                    [x for x in pred if x.get("class_name") == color]
                    if s == "P01"
                    else [x for x in pred if x["object_id"].startswith(color + "-")]
                )
                if len(candidates) != 1:
                    problems.append("missing_or_duplicate_" + color)
                    continue
                x = candidates[0]
                if s == "P01":
                    b = np.asarray(x["bbox_xyxy"])
                    a = np.asarray(obj["bbox"])
                    inter = np.maximum(
                        0, np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2])
                    ).prod()
                    iou = float(
                        inter
                        / ((a[2:] - a[:2]).prod() + (b[2:] - b[:2]).prod() - inter)
                    )
                else:
                    m = np.asarray(Image.open(x["mask_ref"])) > 0
                    gt = obj["mask"]
                    iou = float((m & gt).sum() / (m | gt).sum())
                metrics[color + "_iou"] = iou
                if iou < (0.8 if s == "P01" else 0.9):
                    problems.append("geometry_iou_" + color)
        elif s == "P06":
            expected = t["selected_color"]
            actual = o["attributes"].get("color")
            metrics = {"expected_color": expected, "actual_color": actual}
            if actual != expected or actual == "unknown":
                problems.append("color_mismatch")
        elif s == "P04":
            depth = np.load(o["depth_ref"])
            points = t["ray_reference"]
            errors = [
                abs(float(depth[v, u]) - z)
                for v, u, z in points
                if np.isfinite(depth[v, u])
            ]
            metrics = {
                "ray_comparison_pixels": len(errors),
                "max_error_m": max(errors, default=1e9),
                "mean_error_m": float(np.mean(errors)) if errors else 1e9,
                "valid_ratio": o["valid_ratio"],
            }
            if (
                len(errors) < 100
                or metrics["max_error_m"] > 0.02
                or o["valid_ratio"] < i["min_valid_ratio"]
            ):
                problems.append("independent_ray_depth")
        elif s == "P09":
            actual = o["states"]["open_state"]
            expected = t["state"]
            metrics = {
                "expected_state": expected,
                "actual_state": actual,
                "raw_joint_position_m": t["q"],
            }
            if actual != expected:
                problems.append("state_mismatch")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason=", ".join(problems)
            or "Rendered observation agrees with separate native geometry reference",
            verifier_key="registered_native_oracle_" + s,
            independent=True,
            metrics=metrics,
            criteria={
                "box_iou_min": 0.8,
                "mask_iou_min": 0.9,
                "depth_max_error_m": 0.02,
                "reference_scope": "native segmentation/body shader, independent ray casting or raw mechanism joint, shared simulator",
                "physical_robot": False,
            },
        )


def runtime(project, directory, env, truth):
    reg = SkillRegistry.load_json_files([project / "catalogs/v2.4/atomic_skills.json"])
    rt = SkillRuntime(
        reg, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
    )
    rt.register_guard("default", AtomicSemanticGuard())
    rt.register_environment("registered", env)
    for skill in ["P01", "P02", "P04", "P06", "P09"]:
        c = reg.resolve(skill)
        rt.register_backend(c.executor.adapter_key, RegisteredPerceptionBackend())
        rt.register_verifier(c.verifier.adapter_key, Oracle(truth))
    caps = frozenset({"registered_rgb_depth_sensor"})
    return reg, rt, ExecutionContext(episode_id=directory.name, capabilities=caps)


def vision(project, directory, seed):
    import pybullet as bullet
    from pybullet_utils.bullet_client import BulletClient

    p = BulletClient(connection_mode=bullet.DIRECT)
    try:
        rng = np.random.default_rng(seed)
        p.setGravity(0, 0, -9.81)
        p.setTimeStep(1 / 240)
        floor = p.createCollisionShape(p.GEOM_BOX, halfExtents=[1, 1, 0.01])
        p.createMultiBody(
            baseMass=0, baseCollisionShapeIndex=floor, basePosition=[0, 0, -0.01]
        )
        bodies = {}
        for j, color in enumerate(COLORS):
            rgb = np.full(3, 0.06)
            rgb[j] = rng.uniform(0.7, 0.95)
            half = [0.035, 0.04, 0.03]
            shape = p.createCollisionShape(p.GEOM_BOX, halfExtents=half)
            v = p.createVisualShape(p.GEOM_BOX, halfExtents=half, rgbaColor=[*rgb, 1])
            body = p.createMultiBody(
                baseMass=0.04,
                baseCollisionShapeIndex=shape,
                baseVisualShapeIndex=v,
                basePosition=[-0.18 + j * 0.18, rng.uniform(-0.06, 0.06), 0.06],
                baseOrientation=p.getQuaternionFromEuler(
                    [0, 0, rng.uniform(-0.3, 0.3)]
                ),
            )
            bodies[color] = body
        for _ in range(180):
            p.stepSimulation()
        h = w = 256
        near = 0.05
        far = 3.0
        view = p.computeViewMatrix(
            [rng.uniform(-0.03, 0.03), -0.45, 0.65], [0, 0, 0], [0, 0, 1]
        )
        projection = p.computeProjectionMatrixFOV(55, 1, near, far)
        captured = time.time()
        image = p.getCameraImage(
            w,
            h,
            viewMatrix=view,
            projectionMatrix=projection,
            renderer=p.ER_TINY_RENDERER,
            lightAmbientCoeff=0.8,
            lightDiffuseCoeff=0.2,
            lightSpecularCoeff=0,
            flags=p.ER_SEGMENTATION_MASK_OBJECT_AND_LINKINDEX,
        )
        rgb = np.asarray(image[2], dtype=np.uint8).reshape(h, w, 4)[:, :, :3]
        buffer = np.asarray(image[3]).reshape(h, w)
        seg = np.asarray(image[4]).reshape(h, w) & ((1 << 24) - 1)
        rgbpath = directory / "rgb.png"
        Image.fromarray(rgb).save(rgbpath)
        np.save(directory / "depth_buffer.npy", buffer)
        camera = {
            "near_m": near,
            "far_m": far,
            "view_matrix": view,
            "projection_matrix": projection,
            "captured_at_s": captured,
        }
        save_json(directory / "camera.json", camera)
        objects = {}
        for color, body in bodies.items():
            mask = seg == body
            y, x = np.where(mask)
            objects[color] = {
                "mask": mask,
                "bbox": [
                    int(x.min()),
                    int(y.min()),
                    int(x.max() + 1),
                    int(y.max() + 1),
                ],
            }
            Image.fromarray(mask.astype(np.uint8) * 255).save(
                directory / ("oracle-mask-" + color + ".png")
            )
        inverse = np.linalg.inv(
            np.asarray(projection).reshape(4, 4, order="F")
            @ np.asarray(view).reshape(4, 4, order="F")
        )
        coords = [(v, u) for v in range(8, h - 8, 12) for u in range(8, w - 8, 12)]
        starts = []
        ends = []
        for v, u in coords:
            two = []
            for z in [-1, 1]:
                q = inverse @ np.array(
                    [2 * (u + 0.5) / w - 1, 1 - 2 * (v + 0.5) / h, z, 1]
                )
                two.append((q[:3] / q[3]).tolist())
            starts.append(two[0])
            ends.append(two[1])
        hits = p.rayTestBatch(starts, ends)
        view_m = np.asarray(view).reshape(4, 4, order="F")
        rays = []
        for (v, u), hit in zip(coords, hits):
            if hit[0] < 0 or int(seg[v, u]) != hit[0]:
                continue
            # Exclude rasterization boundaries using a purely oracle-side mask.
            same = seg[max(0, v - 2) : v + 3, max(0, u - 2) : u + 3]
            if not np.all(same == hit[0]):
                continue
            z = -float((view_m @ np.array([*hit[3], 1]))[2])
            rays.append([v, u, z])
        selected = COLORS[seed % 3]
        truth = {"objects": objects, "ray_reference": rays, "selected_color": selected}
        save_json(
            directory / "oracle.json",
            {
                "body_ids": bodies,
                "selected_color": selected,
                "ray_reference": rays,
                "camera": camera,
            },
        )
        env = RegisteredPerceptionEnvironment(directory)
        reg, rt, context = runtime(project, directory, env, truth)
        crop = directory / "selected_crop.png"

        class Runner(SkillRuntimeProgramRunner):
            def run(self, skill, inputs, **kwargs):
                result = super().run(skill, inputs, **kwargs)
                if skill == "P01" and result.success:
                    d = next(
                        x
                        for x in result.outputs["detections"]
                        if x["class_name"] == selected
                    )
                    x1, y1, x2, y2 = d["bbox_xyxy"]
                    Image.fromarray(rgb[y1:y2, x1:x2]).save(crop)
                return result

        program = AtomicProgram(
            "registered-detect-segment-color",
            steps=(
                ProgramStep(
                    "detect",
                    "P01",
                    {
                        "image_ref": str(rgbpath),
                        "class_filter": list(COLORS),
                        "score_threshold": 0.9,
                        "frame_id": "camera_pixels",
                        "verification_profile_ref": PROFILE,
                    },
                ),
                ProgramStep(
                    "segment",
                    "P02",
                    {
                        "image_ref": str(rgbpath),
                        "detections": {"$step": "detect.outputs.detections"},
                        "mask_format": "png",
                        "score_threshold": 0.9,
                        "verification_profile_ref": PROFILE,
                    },
                ),
                ProgramStep(
                    "color",
                    "P06",
                    {
                        "crop_ref": str(crop),
                        "object_id": selected + "-1",
                        "attribute_keys": ["color"],
                        "candidate_values": {"color": list(COLORS)},
                        "verification_profile_ref": PROFILE,
                    },
                ),
            ),
        )
        save_json(directory / "program.json", program.to_dict())
        result = AtomicProgramExecutor(
            reg,
            Runner(
                rt,
                environment_by_skill={x: "registered" for x in ["P01", "P02", "P06"]},
            ),
        ).execute(program, context=context)
        save_json(directory / "program_result.json", result.to_dict())
        rows = [
            {"skill": x.skill, "result": x.result.to_dict()}
            for x in result.step_results
        ]
        inputs = {
            "depth_buffer_ref": str(directory / "depth_buffer.npy"),
            "camera_info_ref": str(directory / "camera.json"),
            "depth_range_m": [0.1, 3],
            "min_valid_ratio": 0.9,
            "max_age_ms": 5000,
            "verification_profile_ref": PROFILE,
        }
        depth = rt.execute("P04", inputs, environment_key="registered", context=context)
        rows.append({"skill": "P04", "result": depth.to_dict()})
        save_json(directory / "depth_result.json", rows[-1])
        return rows, {
            "group": "registered-detect-segment-color",
            "passed": result.success,
            "program": str(directory / "program_result.json"),
        }
    finally:
        p.disconnect()


def state(project, directory, seed):
    import mujoco
    from atomic_skill_backends.mujoco_mechanism_plant import MechanismPlant
    from scipy.spatial.transform import Rotation

    p = MechanismPlant("slider", directory)
    renderer = None
    try:
        p.establish_contact()
        target = 0.006 if seed % 2 == 0 else 0.05
        for _ in range(250):
            p.step(p.handle_position(target))
        cam = p.model.camera("observation").id
        x = np.array([0.6, 0.8, 0])
        z = np.array([0.2, -0.15, 0.45])
        z /= np.linalg.norm(z)
        y = np.cross(z, x)
        y /= np.linalg.norm(y)
        q = Rotation.from_matrix(np.column_stack([x, y, z])).as_quat()
        p.model.cam_pos[cam] = [0.2, -0.15, 0.75]
        p.model.cam_quat[cam] = [q[3], *q[:3]]
        mujoco.mj_forward(p.model, p.data)
        renderer = mujoco.Renderer(p.model, height=256, width=256)
        opt = mujoco.MjvOption()
        opt.sitegroup[:] = 0
        renderer.update_scene(p.data, camera="observation", scene_option=opt)
        rgb = renderer.render()
        renderer.enable_depth_rendering()
        depth = renderer.render()
        Image.fromarray(rgb).save(directory / "rgb.png")
        np.save(directory / "depth.npy", depth)
        frame = {
            "rgb_path": str(directory / "rgb.png"),
            "depth_path": str(directory / "depth.npy"),
            "captured_at_s": time.time(),
            "fovy_deg": float(p.model.cam_fovy[cam]),
            "camera_position_m": p.data.cam_xpos[cam].tolist(),
            "camera_rotation_world": p.data.cam_xmat[cam].reshape(3, 3).tolist(),
        }
        save_json(directory / "frame.json", frame)
        q = float(p.data.qpos[p.model.joint("mechanism_joint").qposadr[0]])
        truth = {"q": q, "state": "closed" if q <= 0.025 else "open"}
        save_json(directory / "oracle.json", truth)
        env = RegisteredPerceptionEnvironment(directory)
        reg, rt, context = runtime(project, directory, env, truth)
        i = {
            "observation_ref": str(directory / "frame.json"),
            "object_id": "slider-32",
            "state_keys": ["open_state"],
            "allowed_values": {"open_state": ["open", "closed"]},
            "verification_profile_ref": PROFILE,
        }
        result = rt.execute("P09", i, environment_key="registered", context=context)
        row = {"skill": "P09", "result": result.to_dict()}
        save_json(directory / "result.json", row)
        save_json(
            directory / "physics_trajectory.json",
            {"states": p.trace, "commands": p.commands},
        )
        return row
    finally:
        if renderer is not None:
            renderer.close()
        p.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--trials", type=int, default=50)
    p.add_argument("--seed-start", type=int, default=700)
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=False)
    rows = []
    combos = []
    for seed in range(a.seed_start, a.seed_start + a.trials):
        d = a.output / f"trial-{seed}"
        d.mkdir()
        v = d / "vision"
        v.mkdir()
        m = d / "mechanism"
        m.mkdir()
        try:
            found, combo = vision(a.project, v, seed)
            rows.extend(found)
            combos.append(combo)
            rows.append(state(a.project, m, seed))
        except Exception as e:
            save_json(
                d / "error.json", {"error": str(e), "traceback": traceback.format_exc()}
            )
            print(traceback.format_exc(), flush=True)
        save_json(
            a.output / "summary.json",
            {
                "records": rows,
                "combinations": combos,
                "completed_trials": seed - a.seed_start + 1,
            },
        )
        print(
            json.dumps(
                {
                    "seed": seed,
                    "results": [
                        (
                            x["skill"],
                            x["result"]["status"],
                            x["result"]["verification"]["reason"],
                        )
                        for x in rows[-5:]
                    ],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
