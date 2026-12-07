"""Render saved native poses with explicit measured-trajectory replay labels."""

import argparse
import json
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image
from showcase_media import overlay, save_gif


def read(path):
    return json.loads(Path(path).read_text())


def result_at(path, iid):
    d = read(path)
    candidates = d.get("records", [d])
    for row in candidates:
        r = row.get("result", row)
        if r.get("invocation_id") == iid:
            return r, row
    raise ValueError("Invocation is not present in its registered evidence source")


def interval(states, result):
    a = datetime.fromisoformat(result["started_at"].replace("Z", "+00:00")).timestamp()
    b = datetime.fromisoformat(result["finished_at"].replace("Z", "+00:00")).timestamp()
    kept = [n for n, x in enumerate(states) if a <= x.get("captured_at_s", a) <= b]
    if kept:
        lo = max(0, kept[0] - 1)
        hi = kept[-1] + 1
        states = states[lo:hi]
    if not states:
        raise ValueError("Recorded trace is empty")
    return [
        states[k]
        for k in np.linspace(0, len(states) - 1, min(36, len(states)), dtype=int)
    ]


def camera(sim, target, distance=1, yaw=45, pitch=-25):
    view = sim.computeViewMatrixFromYawPitchRoll(target, distance, yaw, pitch, 0, 2)
    proj = sim.computeProjectionMatrixFOV(45, 512 / 320, 0.02, 8)
    im = sim.getCameraImage(
        512,
        320,
        viewMatrix=view,
        projectionMatrix=proj,
        renderer=sim.ER_TINY_RENDERER,
        lightAmbientCoeff=0.7,
        lightDiffuseCoeff=0.3,
        lightSpecularCoeff=0,
    )
    return np.asarray(im[2], dtype=np.uint8).reshape(320, 512, 4)[:, :, :3]


def panda(skill, source, result, work):
    from atomic_skill_backends.bullet_manipulation_plant import BulletManipulationPlant

    trace = read(source)["states"]
    states = interval(trace, result)
    sample = states[0]
    text = str(source)
    p = BulletManipulationPlant(
        bimanual="left" in sample["arms"],
        object_between_fingers="object" in sample,
        push_setup=skill == "I01",
        receiver="insert-extract" in text,
        markers=skill == "I01",
        coupled_fingers="lift-align-place" in text or skill == "I01",
    )
    frames = []
    try:
        centers = [x["arms"]["right"]["ee_pose"][:3] for x in states]
        target = np.mean(centers, axis=0).tolist()
        dist = 0.42 if skill.startswith(("G", "I")) else 1.05
        if skill == "M11":
            target = [0.4, 0, 0.4]
            dist = 2.0
        for x in states:
            for arm, values in x["arms"].items():
                for j, q in enumerate(values["joints_rad"]):
                    p.sim.resetJointState(p.bodies[arm], j, q)
                for j, q in zip([9, 10], values["finger_positions_m"]):
                    p.sim.resetJointState(p.bodies[arm], j, q)
            if "object" in x and p.object_body is not None:
                pose = x["object"]["pose"]
                p.sim.resetBasePositionAndOrientation(p.object_body, pose[:3], pose[3:])
            if p.push_tool_body is not None:
                c = p.sim.getConstraintInfo(
                    p.sim.getConstraintUniqueId(p.sim.getNumConstraints() - 1)
                )
                pose = p.ee_pose("right")
                pos, quat = p.sim.multiplyTransforms(pose[:3], pose[3:], c[6], c[8])
                p.sim.resetBasePositionAndOrientation(p.push_tool_body, pos, quat)
            frames.append(camera(p.sim, target, dist, yaw=40, pitch=-25))
        return frames
    finally:
        p.close()


def ground(skill, source, result, work):
    from atomic_skill_backends.bullet_ground_plant import BulletGroundPlant

    p = BulletGroundPlant(seed=32)
    states = interval(read(source)["states"], result)
    frames = []
    try:
        for x in states:
            pose = x["raw_pose"]
            p.sim.resetBasePositionAndOrientation(p.robot, pose[:3], pose[3:])
            for j, q in x["encoder_angles_rad"].items():
                p.sim.resetJointState(p.robot, int(j), q)
            im = camera(p.sim, [0.15, 0, 0.15], 2.3, yaw=45, pitch=-55)
            frames.append(im)
        return frames
    finally:
        p.close()


def flight(skill, source, result, work):
    from atomic_skill_backends.pyflyt_plant import PyFlytPlant

    p = PyFlytPlant(seed=32)
    states = interval(read(source)["states"], result)
    frames = []
    try:
        if skill in {"F07", "N04"}:
            p.add_ramp()
        if skill == "F02":
            p.prepare_soft_landing_surface()
        target = np.mean([x["raw_position_m"] for x in states], axis=0).tolist()
        if skill in {"F01", "F02"}:
            target[2] = 0.35
        for x in states:
            p.env.resetBasePositionAndOrientation(
                p.drone.Id, x["raw_position_m"], x["raw_quaternion_xyzw"]
            )
            im = camera(
                p.env,
                target,
                1.6 if skill in {"F01", "F02"} else 0.72,
                yaw=45,
                pitch=-20,
            )
            if skill in {"F01", "F02"}:
                detail = camera(p.env, x["raw_position_m"], 0.38, yaw=45, pitch=-20)
                detail = Image.fromarray(detail).resize(
                    (176, 110), Image.Resampling.LANCZOS
                )
                composed = Image.fromarray(im)
                composed.paste(detail, (330, 200))
                im = np.asarray(composed)
            im = overlay(
                Image.fromarray(im),
                [
                    f"Altitude: {x['raw_position_m'][2]:.3f} m    Speed: {np.linalg.norm(x['raw_velocity_mps']):.3f} m/s"
                ],
            )
            frames.append(im)
        return frames
    finally:
        p.close()


def mujoco(skill, source, result, work):
    import mujoco as mj

    if skill.startswith("A"):
        from atomic_skill_backends.mujoco_mechanism_plant import MechanismPlant

        kinds = {
            "A01": "slider",
            "A02": "hinge",
            "A03": "knob",
            "A04": "button",
            "A05": "switch",
            "A07": "latch",
        }
        p = MechanismPlant(kinds[skill], work)
    else:
        from atomic_skill_backends.mujoco_tool_backend import ToolPlant

        p = ToolPlant("wipe" if skill == "T04" else "dose", work)
    states = interval(read(source)["states"], result)
    frames = []
    renderer = mj.Renderer(p.model, height=320, width=512)
    cam = mj.MjvCamera()
    cam.lookat[:] = [0.115, 0, 0.12] if skill == "T04" else [0, 0, 0.2]
    cam.distance = 0.55
    cam.azimuth = 120
    cam.elevation = -25
    if skill.startswith("A"):
        cam.lookat[:] = [0, 0, 0.3]
        cam.distance = 0.25
        cam.elevation = -50
        p.model.vis.headlight.ambient[:] = [0.55, 0.55, 0.55]
        p.model.vis.headlight.diffuse[:] = [0.6, 0.6, 0.6]
    try:
        for x in states:
            if skill.startswith("A"):
                p.data.joint("mechanism_joint").qpos[0] = x["encoder_position"]
                for j, q in zip(
                    ["gantry_x", "gantry_y", "gantry_z"], x["gantry_joint_positions_m"]
                ):
                    p.data.joint(j).qpos[0] = q
            else:
                for name, pos in x["particles"].items():
                    j = int(p.model.body(name).jntadr[0])
                    adr = int(p.model.jnt_qposadr[j])
                    p.data.qpos[adr : adr + 3] = pos
                if skill == "T04":
                    p.data.joint("tool_x").qpos[0] = x["tool_position_m"][0] - 0.02
                    p.data.joint("tool_z").qpos[0] = x["tool_position_m"][2] - 0.118
                else:
                    for j, k in [
                        ("gate_x", "gate_position_m"),
                        ("upper_gate_x", "upper_gate_position_m"),
                        ("scale_z", "scale_displacement_m"),
                    ]:
                        p.data.joint(j).qpos[0] = x[k]
            mj.mj_forward(p.model, p.data)
            opt = mj.MjvOption()
            opt.sitegroup[:] = 0
            renderer.update_scene(
                p.data,
                camera="observer" if skill == "T04" else cam,
                scene_option=opt,
            )
            frames.append(renderer.render())
        return frames
    finally:
        renderer.close()
        p.close()


def hand(skill, source, result, work):
    import gymnasium as gym
    import gymnasium_robotics
    import mujoco as mj

    gym.register_envs(gymnasium_robotics)
    env = gym.make(
        "HandManipulateBlock_ContinuousTouchSensors-v1",
        relative_control=False,
        render_mode="rgb_array",
    )
    env.reset(seed=32)
    d = read(source)
    states = interval(d.get("states", d.get("raw", [])), result)
    native = env.unwrapped
    renderer = mj.Renderer(native.model, height=320, width=480)
    cam = mj.MjvCamera()
    cam.lookat[:] = native.data.xpos[native.model.body("robot0:palm").id]
    cam.distance = 0.52
    cam.azimuth = 155
    cam.elevation = -25
    frames = []
    try:
        for x in states:
            for name, q in x["joint_positions_rad"].items():
                native.data.joint(name).qpos[0] = q
            if "object_pose" in x:
                pose = x["object_pose"]
                native.data.joint("object:joint").qpos[:] = pose
            mj.mj_forward(native.model, native.data)
            renderer.update_scene(native.data, camera=cam)
            frames.append(renderer.render())
        return frames
    finally:
        renderer.close()
        env.close()


def gimbal(skill, source, result, work):
    from atomic_skill_backends.bullet_gimbal_backend import GimbalPlant

    p = GimbalPlant(work)
    states = interval(read(source)["states"], result)
    frames = []
    try:
        for x in states:
            for j, q in enumerate(x["joint_positions_rad"]):
                p.sim.resetJointState(p.robot, j, q)
            frames.append(camera(p.sim, [0.2, 0.1, 1.03], 0.5, yaw=45, pitch=-20))
        return frames
    finally:
        p.close()


def locate(skill, info):
    result, row = result_at(info["source"], info["invocation_id"])
    base = Path(info["source"]).parent
    if skill.startswith("A") or skill.startswith("F") or skill in {"N04", "T04", "T08"}:
        folder = base / skill
    elif skill.startswith("I"):
        folder = base / row["group"]
    elif skill in {"G04", "G05"}:
        folder = base
    elif skill.startswith("G") or skill in {"M05", "M11"}:
        folder = base / ("G03-G09" if skill == "G09" else skill)
    elif skill in {"M08", "M10", "N05", "N06"}:
        folder = base / skill
    elif skill in {"N01", "N02", "N03"}:
        folder = base / "N01-N02-N03"
    elif skill in {"U01", "U02"}:
        folder = base
    else:
        return None, result, row
    path = folder / (
        "native_trajectory.json" if skill == "G04" else "physics_trajectory.json"
    )
    return path, result, row


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--skill", action="append")
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    refs = read(args.root / "reports/showcase_sources.json")
    catalog = {
        x["id"]: x
        for x in read(args.root / "source/catalogs/v2.4/atomic_skills.json")["skills"]
    }
    done = []
    for skill in args.skill or refs:
        if skill.startswith("P") or skill in {
            "M01",
            "M02",
            "M03",
            "M04",
            "M06",
            "M09",
            "M12",
        }:
            continue
        work = args.output / "render_work" / skill
        work.mkdir(parents=True, exist_ok=True)
        try:
            source, result, row = locate(skill, refs[skill])
            if source is None:
                continue
            if skill.startswith(("G", "I")) or skill in {"M05", "M11"}:
                func = hand if skill in {"G04", "G05"} else panda
            elif skill.startswith("A") or skill.startswith("T"):
                func = mujoco
            elif skill.startswith("F") or skill == "N04":
                func = flight
            elif skill.startswith("U"):
                func = gimbal
            else:
                func = ground
            images = func(skill, source, result, work)
            path = save_gif(
                images,
                skill,
                catalog[skill]["name"],
                args.output,
                source,
                "Measured trace replay | no interpolation",
            )
            done.append(
                {
                    "skill": skill,
                    "file": str(path),
                    "source": str(source),
                    "invocation_id": result["invocation_id"],
                }
            )
            print(json.dumps(done[-1]), flush=True)
        except Exception as e:
            error = {
                "skill": skill,
                "error": str(e),
                "traceback": traceback.format_exc(),
            }
            (args.output / (skill + "_error.json")).write_text(
                json.dumps(error, indent=2)
            )
            print(json.dumps(error), flush=True)
    (args.output / "replay_export.json").write_text(json.dumps(done, indent=2))


if __name__ == "__main__":
    main()
