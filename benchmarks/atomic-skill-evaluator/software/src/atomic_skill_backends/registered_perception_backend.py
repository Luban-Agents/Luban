"""Explicit registered-color and calibrated-depth perception primitives."""

import json
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import label

from omni_atomic_skills import ExecutionObservation, PreparedCommand

from .articulation_rgbd_backend import fit_green_sphere

PROFILE = "profile://registered-perception/rgb-depth-v1"
COLORS = ("red", "green", "blue")


def color_masks(rgb):
    rgb = np.asarray(rgb, dtype=float)
    return {
        name: (rgb[:, :, i] > 60)
        & (rgb[:, :, i] > 1.5 * rgb[:, :, (i + 1) % 3])
        & (rgb[:, :, i] > 1.5 * rgb[:, :, (i + 2) % 3])
        for name, i in [("red", 0), ("green", 1), ("blue", 2)]
    }


def components(rgb, allowed=COLORS):
    found = []
    for name, mask in color_masks(rgb).items():
        if name not in allowed:
            continue
        regions, n = label(mask)
        for i in range(1, n + 1):
            m = regions == i
            y, x = np.where(m)
            if len(x) < 15:
                continue
            found.append(
                (
                    {
                        "object_id": f"{name}-{i}",
                        "class_name": name,
                        "bbox_xyxy": [
                            int(x.min()),
                            int(y.min()),
                            int(x.max() + 1),
                            int(y.max() + 1),
                        ],
                        "score": 1.0,
                    },
                    m,
                )
            )
    return found


def decode_depth(buffer, near, far, limits):
    if not 0 < near < far or not 0 < limits[0] < limits[1]:
        raise ValueError("Invalid metric camera/depth range")
    b = np.asarray(buffer, dtype=float)
    depth = near * far / (far - (far - near) * b)
    valid = (
        np.isfinite(b)
        & (b >= 0)
        & (b < 0.9999)
        & (depth >= limits[0])
        & (depth <= limits[1])
    )
    return np.where(valid, depth, np.nan), valid


class RegisteredPerceptionBackend:
    backend_kind = "registered_rgb_depth_v1"

    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command={"skill": contract.skill_id, "inputs": dict(inputs)},
            metadata={"backend_kind": self.backend_kind, "success_claimed": False},
        )


class RegisteredPerceptionEnvironment:
    simulation_time_applicability = "not_applicable"

    def __init__(self, output):
        self.output = Path(output)

    def execute(self, invocation, context):
        s = invocation.skill_ref.skill_id
        i = invocation.inputs
        if i["verification_profile_ref"] != PROFILE:
            raise ValueError("Unregistered perception profile")
        if s in {"P01", "P02"}:
            rgb = np.asarray(Image.open(i["image_ref"]).convert("RGB"))
            found = components(rgb, i.get("class_filter", COLORS))
            if s == "P01":
                outputs = {
                    "detections": [x[0] for x in found],
                    "captured_at_s": time.time(),
                    "model_version": self.__class__.__name__ + "-v1",
                }
            else:
                if i["mask_format"] != "png":
                    raise ValueError("Only registered PNG masks supported")
                instances = []
                for d in i["detections"]:
                    options = [
                        (x, m) for x, m in found if x["class_name"] == d["class_name"]
                    ]
                    if not options:
                        continue

                    def overlap(item, d=d):
                        b = np.asarray(item[0]["bbox_xyxy"])
                        a = np.asarray(d["bbox_xyxy"])
                        return np.maximum(
                            0, np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2])
                        ).prod()

                    _, mask = max(options, key=overlap)
                    path = self.output / ("mask-" + d["object_id"] + ".png")
                    Image.fromarray(mask.astype(np.uint8) * 255).save(path)
                    instances.append(
                        {
                            "object_id": d["object_id"],
                            "mask_ref": str(path),
                            "score": 1.0,
                        }
                    )
                outputs = {
                    "instances": instances,
                    "model_version": "registered-connected-components-v1",
                }
        elif s == "P06":
            if list(i["attribute_keys"]) != ["color"]:
                raise ValueError("This primitive estimates color only")
            rgb = np.asarray(Image.open(i["crop_ref"]).convert("RGB"))
            counts = {k: int(v.sum()) for k, v in color_masks(rgb).items()}
            color = (
                max(counts, key=counts.get) if max(counts.values()) >= 15 else "unknown"
            )
            allowed = i.get("candidate_values", {}).get("color", list(COLORS))
            if color not in allowed:
                color = "unknown"
            outputs = {
                "object_id": i["object_id"],
                "attributes": {"color": color},
                "confidence_by_attribute": {
                    "color": 1.0 if color != "unknown" else 0.0
                },
                "model_version": "registered-color-dominance-v1",
            }
        elif s == "P04":
            cam = json.loads(Path(i["camera_info_ref"]).read_text())
            depth, valid = decode_depth(
                np.load(i["depth_buffer_ref"]),
                cam["near_m"],
                cam["far_m"],
                i["depth_range_m"],
            )
            path = self.output / "decoded_depth_m.npy"
            confidence = self.output / "decoded_validity.npy"
            np.save(path, depth)
            np.save(confidence, valid.astype(float))
            outputs = {
                "depth_ref": str(path),
                "confidence_ref": str(confidence),
                "valid_ratio": float(valid.mean()),
                "captured_at_s": cam["captured_at_s"],
            }
        elif s == "P09":
            if list(i["state_keys"]) != ["open_state"]:
                raise ValueError("Only registered prismatic open_state supported")
            frame = json.loads(Path(i["observation_ref"]).read_text())
            fit = fit_green_sphere(frame, 0.015)
            self.last_marker_fit = fit
            q = float(fit["center_m"][0])
            state = "closed" if q <= 0.025 else "open"
            outputs = {
                "object_id": i["object_id"],
                "states": {"open_state": state},
                "confidence_by_state": {
                    "open_state": float(np.exp(-200 * fit["residual_m"]))
                },
                "captured_at_s": frame["captured_at_s"],
            }
        else:
            raise ValueError("Unsupported registered perception primitive")
        return ExecutionObservation(
            environment_executed=True,
            outputs=outputs,
            signals={
                "done": True,
                "profile": PROFILE,
                "confidence_kind": (
                    "registered rule support, not calibrated probability"
                ),
            },
        )
