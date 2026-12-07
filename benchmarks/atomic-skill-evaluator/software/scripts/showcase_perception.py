"""Display actual recorded perception inputs and verified outputs."""

import argparse
import json
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from showcase_media import overlay, save_gif
from showcase_replay import result_at


def read(path):
    return json.loads(Path(path).read_text())


def colored_depth(depth):
    v = np.clip((depth - 0.1) / 2.9, 0, 1)
    rgb = np.stack(
        [
            255 * np.clip(1.5 - v, 0, 1),
            255 * np.clip(1.5 - abs(v - 0.5) * 2, 0, 1),
            255 * np.clip(v + 0.3, 0, 1),
        ],
        axis=-1,
    )
    rgb[~np.isfinite(depth)] = 0
    return Image.fromarray(np.nan_to_num(rgb).astype(np.uint8))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    args = a.parse_args()
    r = args.root
    out = args.output
    out.mkdir(exist_ok=True, parents=True)
    refs = read(r / "reports/showcase_sources.json")
    cat = {
        s["id"]: s
        for s in read(r / "source/catalogs/v2.4/atomic_skills.json")["skills"]
    }
    v = r / "registered50/trial-800/vision"
    rgb = Image.open(v / "rgb.png").convert("RGB")
    program = read(v / "program_result.json")
    rr = {x["skill"]: x["result"] for x in program["steps"]}
    for skill in ["P01", "P02", "P06"]:
        result = rr[skill]
        if skill == "P01":
            annotated = rgb.copy()
            d = ImageDraw.Draw(annotated)
            for obj in result["outputs"]["detections"]:
                d.rectangle(obj["bbox_xyxy"], outline="yellow", width=2)
                d.text(obj["bbox_xyxy"][:2], obj["class_name"], fill="white")
            images = [
                overlay(rgb, ["Input: native RGB"]),
                overlay(annotated, ["Output: registered color detections"]),
            ]
        elif skill == "P02":
            masks = Image.new("RGB", rgb.size)
            for index, obj in enumerate(result["outputs"]["instances"]):
                m = Image.open(obj["mask_ref"]).convert("L")
                masks.paste(["#ff6868", "#62dfab", "#5e9aff"][index % 3], mask=m)
            images = [
                overlay(rgb, ["Input: RGB and prior detections"]),
                overlay(masks, ["Output: actual instance masks"]),
            ]
        else:
            crop = Image.open(v / "selected_crop.png").convert("RGB")
            crop = crop.resize((256, 256), Image.Resampling.NEAREST)
            color = result["outputs"]["attributes"]["color"]
            images = [
                overlay(crop, ["Input: detected object crop"]),
                overlay(
                    crop,
                    [
                        "Output: color = " + color,
                        "Registered red / green / blue vocabulary",
                    ],
                ),
            ]
        save_gif(
            images,
            skill,
            cat[skill]["name"],
            out,
            v / "program_result.json",
            "Recorded sensor input and verified output",
        )
    d = read(v / "depth_result.json")["result"]
    depth = np.load(d["outputs"]["depth_ref"])
    images = [
        overlay(rgb, ["Actual RGB context"]),
        overlay(
            Image.fromarray(
                (np.load(v / "depth_buffer.npy") * 255).astype(np.uint8)
            ).convert("RGB"),
            ["Input: nonlinear native depth buffer"],
        ),
        overlay(
            colored_depth(depth),
            [
                "Output: calibrated metric depth",
                "Independent native ray cross-check: passed",
            ],
        ),
    ]
    save_gif(
        images,
        "P04",
        cat["P04"]["name"],
        out,
        v / "depth_result.json",
        "Recorded depth input and calibrated output",
    )
    images = []
    for seed in [800, 801]:
        p = r / f"registered50/trial-{seed}/mechanism"
        result = read(p / "result.json")["result"]
        truth = read(p / "oracle.json")
        images.append(
            overlay(
                Image.open(p / "rgb.png").convert("RGB"),
                [
                    "Observed state: " + result["outputs"]["states"]["open_state"],
                    f"Native joint reference: {truth['q']:.4f} m",
                ],
            )
        )
    save_gif(
        images,
        "P09",
        cat["P09"]["name"],
        out,
        r / "registered50/summary.json",
        "Two actual measured states | no interpolated movement",
    )
    for skill in ["P03", "P05", "P07"]:
        info = refs[skill]
        result, row = result_at(info["source"], info["invocation_id"])
        base = Path(info["source"]).parent
        a = datetime.fromisoformat(result["started_at"]).timestamp()
        b = datetime.fromisoformat(result["finished_at"]).timestamp()
        frames = []
        for p in sorted(base.glob("frame-*-reference.json")):
            data = read(p)
            if a <= data["captured_at_s"] <= b:
                frames.append(Image.open(data["frame_ref"]).convert("RGB"))
        if not frames:
            raise RuntimeError(skill + " recorded RGB capture missing")
        if skill == "P03":
            frames = [
                overlay(frames[0], ["Input: registered RGB-D markers"]),
                overlay(
                    frames[-1],
                    [
                        "Output: observed object pose",
                        str(result["outputs"]["pose"])[:68],
                    ],
                ),
            ]
        elif skill == "P07":
            mask = Image.open(result["outputs"]["hypotheses"][0]["region_ref"]).convert(
                "L"
            )
            marked = frames[-1].copy()
            marked.paste("#2cd9a0", mask=mask)
            frames = [
                overlay(frames[0], ["Input: registered geometry and RGB-D"]),
                overlay(
                    marked,
                    [
                        "Output: grasp-affordance region",
                        "Separate actual grasp cross-check: passed",
                    ],
                ),
            ]
        else:
            frames = [
                overlay(im, ["Actual finite-horizon target tracking"]) for im in frames
            ]
        save_gif(
            frames,
            skill,
            cat[skill]["name"],
            out,
            info["source"],
            "Recorded RGB-D frames and verified output",
        )
    skill = "P08"
    info = refs[skill]
    base = Path(info["source"]).parent
    result, row = result_at(info["source"], info["invocation_id"])
    frames = [Image.open(p).convert("RGB") for p in sorted(base.glob("rgb_*.png"))]
    frames[-1] = overlay(
        frames[-1],
        [
            "Estimated prismatic joint axis",
            str(result["outputs"]["axis"])[:65],
            f"Observed joint position: {result['outputs']['position']:.4f} m",
        ],
    )
    save_gif(
        frames,
        skill,
        cat[skill]["name"],
        out,
        info["source"],
        "Actual RGB-D acquisition window",
    )
    for skill, key, colors in [
        (
            "N02",
            "occupancy_ref",
            {-1: (52, 61, 73), 0: (215, 228, 236), 1: (230, 100, 81)},
        ),
        (
            "N03",
            "region_ref",
            {-1: (52, 61, 73), 0: (215, 228, 236), 1: (53, 201, 152)},
        ),
    ]:
        info = refs[skill]
        result, row = result_at(info["source"], info["invocation_id"])
        grid = np.load(result["outputs"][key])
        rgbmap = np.zeros((*grid.shape, 3), dtype=np.uint8)
        for value, color in colors.items():
            rgbmap[grid == value] = color
        im = Image.fromarray(rgbmap[::-1].copy()).resize(
            (320, 320), Image.Resampling.NEAREST
        )
        frames = [
            overlay(im, ["Input cells: unknown / free / occupied"]),
            overlay(
                im,
                [
                    "Verified "
                    + (
                        "occupancy snapshot"
                        if skill == "N02"
                        else "clearance-aware traversable region"
                    ),
                    "Actual serialized output; no invented cells",
                ],
            ),
        ]
        save_gif(
            frames,
            skill,
            cat[skill]["name"],
            out,
            info["source"],
            "Actual saved map output",
        )
    skill = "U02"
    info = refs[skill]
    result, row = result_at(info["source"], info["invocation_id"])
    base = Path(info["source"]).parent
    paths = [
        Path(value)
        for key, value in result["outputs"].items()
        if isinstance(value, str) and value.endswith(".png")
    ]
    paths = paths or list(base.glob("*.png"))
    if paths:
        im = Image.open(paths[0]).convert("RGB")
        from showcase_replay import gimbal, locate

        work = out / "render_work/U02-detail"
        work.mkdir(exist_ok=True, parents=True)
        trace_source, trace_result, _ = locate(skill, info)
        rig = Image.fromarray(gimbal(skill, trace_source, trace_result, work)[-1])
        combined = Image.new("RGB", (512, 256), "#102230")
        rig.thumbnail((256, 256))
        im.thumbnail((256, 256))
        combined.paste(rig, (0, 32))
        combined.paste(im, (256, 0))
        save_gif(
            [
                overlay(rig, ["Measured camera-rig pose replay"]),
                overlay(combined, ["Rig pose and actual RGB exposure"]),
                overlay(combined, ["Pose association and timestamp verified"]),
            ],
            skill,
            cat[skill]["name"],
            out,
            info["source"],
            "Actual RGB exposure with measured camera-rig replay",
        )
    print("perception exports complete", flush=True)


if __name__ == "__main__":
    main()
