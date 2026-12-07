"""Independent geometric/color labels for unmarked rendered objects."""

import argparse
from pathlib import Path

import numpy as np
import pybullet as b
from followup_support import save_json
from PIL import Image
from pybullet_utils.bullet_client import BulletClient


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--seed-start", type=int, default=2000)
    a.add_argument("--trials", type=int, default=50)
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    colors = {
        "red": [0.85, 0.04, 0.04, 1],
        "green": [0.04, 0.65, 0.04, 1],
        "blue": [0.04, 0.07, 0.85, 1],
        "yellow": [0.9, 0.85, 0.03, 1],
        "orange": [0.95, 0.35, 0.02, 1],
        "purple": [0.6, 0.03, 0.75, 1],
    }
    rows = []
    for i in range(args.trials):
        rng = np.random.default_rng(args.seed_start + i)
        d = args.output / f"trial-{i:03d}"
        d.mkdir()
        p = BulletClient(connection_mode=b.DIRECT)
        try:
            floor = p.createVisualShape(
                b.GEOM_BOX, halfExtents=[1, 1, 0.01], rgbaColor=[0.6, 0.6, 0.6, 1]
            )
            p.createMultiBody(baseVisualShapeIndex=floor, basePosition=[0, 0, -0.01])
            shape = ["rectangular", "spherical", "cylindrical"][i % 3]
            color = list(colors)[(i // 3) % 6]
            scale = rng.uniform(0.85, 1.15)
            kw = (
                {"halfExtents": [0.11 * scale, 0.075 * scale, 0.08 * scale]}
                if shape == "rectangular"
                else {"radius": 0.09 * scale}
                if shape == "spherical"
                else {"radius": 0.07 * scale, "length": 0.22 * scale}
            )
            kind = {
                "rectangular": b.GEOM_BOX,
                "spherical": b.GEOM_SPHERE,
                "cylindrical": b.GEOM_CYLINDER,
            }[shape]
            v = p.createVisualShape(kind, rgbaColor=colors[color], **kw)
            body = p.createMultiBody(
                baseVisualShapeIndex=v,
                basePosition=[0, 0, 0.12 * scale],
                baseOrientation=p.getQuaternionFromEuler(
                    [0, 0, float(rng.uniform(-0.3, 0.3))]
                ),
            )
            view = p.computeViewMatrix(
                [
                    0.35 + rng.uniform(-0.04, 0.04),
                    -0.55,
                    0.38 + rng.uniform(-0.03, 0.03),
                ],
                [0, 0, 0.12],
                [0, 0, 1],
            )
            proj = p.computeProjectionMatrixFOV(42, 1, 0.03, 3)
            image = p.getCameraImage(
                384,
                384,
                viewMatrix=view,
                projectionMatrix=proj,
                renderer=b.ER_TINY_RENDERER,
                lightDirection=[-2, -3, 5],
                shadow=1,
            )
            rgb = np.asarray(image[2], np.uint8).reshape(384, 384, 4)[:, :, :3]
            seg = np.asarray(image[4]).reshape(384, 384)
            mask = (seg & ((1 << 24) - 1)) == body
            y, x = np.where(mask)
            x1, x2 = max(0, int(x.min()) - 12), min(384, int(x.max()) + 13)
            y1, y2 = max(0, int(y.min()) - 12), min(384, int(y.max()) + 13)
            path = d / "crop.png"
            Image.fromarray(rgb[y1:y2, x1:x2]).save(path)
            Image.fromarray(rgb).save(d / "scene.png")
            row = {
                "trial": i,
                "seed": args.seed_start + i,
                "crop_ref": str(path),
                "object_id": f"shape-{i}",
                "attributes": {"color": color, "shape": shape},
                "oracle_source": (
                    "body geometry type and visual material configuration, "
                    "not model output"
                ),
                "unmarked": True,
            }
            save_json(d / "record.json", row)
            rows.append(row)
        finally:
            p.disconnect()
    save_json(args.output / "manifest.json", {"records": rows})


if __name__ == "__main__":
    main()
