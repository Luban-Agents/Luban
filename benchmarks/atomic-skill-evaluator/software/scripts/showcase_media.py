"""Recorded-image and measured-trace GIF export, without invented motion."""

import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def frame(image, skill, title, note, progress):
    out = Image.new("RGB", (512, 384), "#101923")
    im = (
        Image.fromarray(np.asarray(image, dtype=np.uint8)).convert("RGB")
        if not isinstance(image, Image.Image)
        else image.convert("RGB")
    )
    scale = min(512 / im.width, 320 / im.height)
    im = im.resize(
        (round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS
    )
    out.paste(im, ((512 - im.width) // 2, 40 + (320 - im.height) // 2))
    d = ImageDraw.Draw(out)
    font = ImageFont.truetype(FONT, 17)
    small = ImageFont.truetype(FONT, 11)
    d.text((12, 10), f"{skill}  {title[:46]}", font=font, fill="white")
    d.rectangle((0, 357, int(512 * progress), 360), fill="#30c9a5")
    d.text((10, 367), note[:78], font=small, fill="#c2d1e2")
    return out


def save_gif(images, skill, title, output, source, mode, labels=None):
    images = list(images)
    if not images:
        raise ValueError("No real image/trace samples")
    if len(images) == 1:
        images = images * 3
    indices = np.linspace(0, len(images) - 1, min(36, len(images)), dtype=int)
    frames = [
        frame(
            images[k],
            skill,
            title,
            (labels[k] if labels else mode),
            j / max(1, len(indices) - 1),
        )
        for j, k in enumerate(indices)
    ]
    durations = [max(90, min(800, int(3800 / len(frames))))] * len(frames)
    durations[-1] += 700
    path = Path(output) / f"{skill}.gif"
    frames[0].save(
        path,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=False,
        disposal=2,
    )
    meta = {
        "skill_id": skill,
        "file": path.name,
        "source": str(Path(source).resolve()),
        "display_mode": mode,
        "source_samples": len(images),
        "gif_frames": len(frames),
        "invented_or_interpolated_motion": False,
    }
    (Path(output) / f"{skill}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    )
    return path


def overlay(image, lines):
    im = image.copy().convert("RGB")
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 12)
    d.rectangle((0, 0, im.width, min(im.height, 20 * len(lines) + 10)), fill="#102230")
    for n, line in enumerate(lines):
        d.text((8, 6 + n * 20), str(line)[:85], font=f, fill="white")
    return im
