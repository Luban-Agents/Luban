"""Freeze real SDK RGB, segmentation ground truth and controlled door inputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from followup_support import ProbeSession, save_json
from PIL import Image


def geom_mask(simulator, segmentation, root_body):
    model = simulator.sim.model
    root = model.body_name2id(root_body)
    bodies = {root}
    for body in range(model.nbody):
        parent = body
        while parent and parent not in bodies:
            parent = int(model.body_parentid[parent])
        if parent in bodies:
            bodies.add(body)
    geoms = [
        index for index in range(model.ngeom) if int(model.geom_bodyid[index]) in bodies
    ]
    return np.isin(segmentation[:, :, 1], geoms) & (segmentation[:, :, 0] == 5), geoms


def rgb_segmentation(session, camera):
    simulator = session.simulator
    raw = simulator.sim.render(width=256, height=256, camera_name=camera)
    rgb = np.asarray(session.observation["video." + camera])
    if rgb.ndim == 4:
        rgb = rgb[-1]
    errors = [
        float(np.mean(np.abs(raw.astype(float) - rgb))),
        float(np.mean(np.abs(raw[::-1].astype(float) - rgb))),
    ]
    flipped = errors[1] < errors[0]
    if min(errors) > 1:
        raise ValueError("Raw RGB cannot be aligned to the SDK observation")
    segmentation = simulator.sim.render(
        width=256, height=256, camera_name=camera, segmentation=True
    )
    if flipped:
        segmentation = segmentation[::-1]
    return (
        rgb,
        segmentation,
        {"raw_render_flipped": flipped, "rgb_alignment_mae": min(errors)},
    )


def bounding_box(mask):
    y, x = np.nonzero(mask)
    if not len(x):
        raise ValueError("Ground-truth object is not visible in this view")
    return [int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[3, 4, 5, 10])
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for seed in args.seeds:
        session = None
        try:
            session = ProbeSession(
                args.project, args.output / f"seed-{seed}", args.budget, seed=seed
            )
            simulator = session.simulator
            camera = "robot0_agentview_left"
            rgb, segmentation, alignment = rgb_segmentation(session, camera)
            Image.fromarray(rgb).save(session.output / "scene.png")
            objects = []
            for label, name in [
                ("cutting board", "cutting_board"),
                ("sponge", "sponge"),
            ]:
                mask, geoms = geom_mask(
                    simulator, segmentation, simulator.objects[name].root_body
                )
                box = bounding_box(mask)
                Image.fromarray(mask.astype(np.uint8) * 255).save(
                    session.output / f"{name}-gt.png"
                )
                Image.fromarray(rgb[box[1] : box[3], box[0] : box[2]]).save(
                    session.output / f"{name}-crop.png"
                )
                objects.append(
                    {
                        "label": label,
                        "object_name": name,
                        "bbox_xyxy": box,
                        "mask_ref": str(session.output / f"{name}-gt.png"),
                        "crop_ref": str(session.output / f"{name}-crop.png"),
                        "visible_pixels": int(mask.sum()),
                        "geom_ids": geoms,
                    }
                )
            record = {
                "seed": seed,
                "image_ref": str(session.output / "scene.png"),
                "camera": camera,
                "capture": session.metadata,
                "alignment": alignment,
                "objects": objects,
                "doors": [],
            }
            candidates = []
            for name, fixture in simulator.fixtures.items():
                if not callable(getattr(fixture, "get_door_state", None)):
                    continue
                try:
                    mask, geoms = geom_mask(simulator, segmentation, fixture.root_body)
                    if mask.sum() > 200:
                        candidates.append((int(mask.sum()), name, fixture))
                except (KeyError, ValueError, AttributeError):
                    continue
            if candidates:
                _, name, fixture = max(candidates, key=lambda item: item[0])
                for value, label in [(0, "closed"), (1, "open")]:
                    fixture.set_door_state(value, value, simulator)
                    simulator.sim.forward()
                    session.step(session.zero_action)
                    frame, seg, calibration = rgb_segmentation(session, camera)
                    mask, geoms = geom_mask(simulator, seg, fixture.root_body)
                    box = bounding_box(mask)
                    crop = session.output / f"{name}-{label}.png"
                    Image.fromarray(frame[box[1] : box[3], box[0] : box[2]]).save(crop)
                    door = {
                        "fixture": name,
                        "state": label,
                        "crop_ref": str(crop),
                        "joint_truth": {
                            k: float(v)
                            for k, v in fixture.get_door_state(simulator).items()
                        },
                        "bbox_xyxy": box,
                        "visible_pixels": int(mask.sum()),
                        "capture": session.metadata,
                        "alignment": calibration,
                        "fixture_state_injected": True,
                        "scope": (
                            "controlled simulator input; no door-opening skill executed"
                        ),
                    }
                    record["doors"].append(door)
            records.append(record)
            save_json(session.output / "rgb_ground_truth.json", record)
            save_json(args.output / "partial_manifest.json", {"records": records})
            print(
                json.dumps(
                    {
                        "seed": seed,
                        "object_pixels": [o["visible_pixels"] for o in objects],
                        "door_inputs": len(record["doors"]),
                        "alignment": alignment,
                    }
                ),
                flush=True,
            )
        finally:
            if session is not None:
                session.close()
    save_json(
        args.output / "manifest.json",
        {
            "records": records,
            "seeds": args.seeds,
            "evidence_scope": (
                "real rendered SDK input and privileged segmentation labels"
            ),
            "ground_truth_never_sent_to_models": True,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
