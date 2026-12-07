from pathlib import Path
import argparse, json
import numpy as np
from PIL import Image
from followup_support import ProbeSession, save_json
from capture_followup_rgb import geom_mask, bounding_box
from atomic_skill_backends.simulator_reference import matrix_quaternion


def aim(session, target, eye, camera="robot0_agentview_left"):
    m, d = session.simulator.sim.model, session.simulator.sim.data
    ci = m.camera_name2id(camera)
    parent = int(m.cam_bodyid[ci])
    R = np.asarray(d.xmat[parent]).reshape(3, 3)
    back = np.asarray(eye) - target
    back /= np.linalg.norm(back)
    right = np.cross([0, 0, 1], back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    local = R.T @ np.column_stack([right, up, back])
    q = matrix_quaternion(local)
    m.cam_pos[ci] = R.T @ (np.asarray(eye) - d.xpos[parent])
    m.cam_quat[ci] = [q[3], *q[:3]]
    m.cam_fovy[ci] = 45
    session.simulator.sim.forward()


def capture(session):
    sim = session.simulator.sim
    return sim.render(width=512, height=512, camera_name="robot0_agentview_left")[
        ::-1
    ], sim.render(
        width=512, height=512, camera_name="robot0_agentview_left", segmentation=True
    )[::-1]


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--budget", type=Path, required=True)
    a.add_argument("--seed", type=int, default=3)
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    s = ProbeSession(
        args.project,
        args.output / "episode",
        args.budget,
        seed=args.seed,
        deterministic_initialization=True,
    )
    try:
        sim = s.simulator
        positions = []
        for name in ["cutting_board", "sponge"]:
            positions.append(
                np.array(
                    sim.sim.data.xpos[
                        sim.sim.model.body_name2id(sim.objects[name].root_body)
                    ]
                )
            )
        target = np.mean(positions, axis=0)
        aim(s, target, target + [0, -0.4, 0.65])
        rgb, seg = capture(s)
        Image.fromarray(rgb).save(args.output / "objects.png")
        objects = []
        for label, name in [("cutting board", "cutting_board"), ("sponge", "sponge")]:
            mask, geoms = geom_mask(sim, seg, sim.objects[name].root_body)
            Image.fromarray(mask.astype(np.uint8) * 255).save(
                args.output / (name + "-mask.png")
            )
            objects.append(
                {"label": label, "bbox": bounding_box(mask), "pixels": int(mask.sum())}
            )
        print("objects", objects, flush=True)
        fixtures = []
        for name, f in sim.fixtures.items():
            if not callable(getattr(f, "get_door_state", None)):
                continue
            try:
                state = f.get_door_state(sim)
                if not state:
                    continue
                fixtures.append(
                    (
                        name,
                        f,
                        {
                            "name": name,
                            "class": type(f).__name__,
                            "pos": np.asarray(f.pos).tolist(),
                            "size": np.asarray(f.size).tolist(),
                            "state": state,
                        },
                    )
                )
            except Exception:
                continue
        save_json(args.output / "fixtures.json", [x[2] for x in fixtures])
        eligible = [
            x
            for x in fixtures
            if "cabinet" in x[2]["class"].lower() and max(x[2]["size"]) < 2
        ]
        name, f, meta = eligible[0] if eligible else fixtures[0]
        target = np.asarray(f.pos) + [0, 0, 0]
        print("fixture", meta, flush=True)
        for vi, offset in enumerate(
            [[0, -1.8, 0.2], [0, 1.8, 0.2], [-1.8, 0, 0.2], [1.8, 0, 0.2]]
        ):
            aim(s, target, target + np.asarray(offset))
            for value, label in [(0, "closed"), (1, "open")]:
                f.set_door_state(value, value, sim)
                sim.sim.forward()
                rgb, seg = capture(s)
                Image.fromarray(rgb).save(args.output / f"door-{vi}-{label}.png")
        save_json(args.output / "objects.json", objects)
    finally:
        s.close()


if __name__ == "__main__":
    main()
