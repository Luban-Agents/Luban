import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--root", type=Path, required=True)
    args = a.parse_args()
    r = args.root
    folder = r / "showcase/gifs"
    out = r / "showcase/qa"
    out.mkdir(exist_ok=True)
    skills = json.loads((r / "source/catalogs/v2.4/atomic_skills.json").read_text())[
        "skills"
    ]
    rows = []
    sheets = [Image.new("RGB", (1280, 1088), "#e9edf3") for _ in range(3)]
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 14)
    for index, s in enumerate(skills):
        id = s["id"]
        p = folder / (id + ".gif")
        meta = json.loads((folder / (id + ".json")).read_text())
        with Image.open(p) as im:
            frames = im.n_frames
            duration = 0
            std = []
            for i in range(frames):
                im.seek(i)
                duration += im.info.get("duration", 0)
                std.append(float(np.asarray(im.convert("RGB"))[40:357].std()))
                if im.size != (512, 384):
                    raise RuntimeError(id + " bad dimensions")
            if frames < 2 or duration < 1000 or min(std) < 5:
                raise RuntimeError(id + " empty or static container")
            for sheet, at in zip(sheets, [0, frames // 2, frames - 1]):
                im.seek(at)
                tile = im.convert("RGB").resize((160, 120), Image.Resampling.LANCZOS)
                x = (index % 8) * 160
                y = (index // 8) * 136
                sheet.paste(tile, (x, y))
                ImageDraw.Draw(sheet).text(
                    (x + 4, y + 120), id, font=font, fill="#172334"
                )
            rows.append(
                {
                    "id": id,
                    "file": p.name,
                    "frames": frames,
                    "duration_ms": duration,
                    "bytes": p.stat().st_size,
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                    "source_exists": Path(meta["source"]).exists(),
                    "display_mode": meta["display_mode"],
                }
            )
    if len(rows) != 64 or not all(x["source_exists"] for x in rows):
        raise RuntimeError("Incomplete evidence coverage")
    for name, sheet in zip(["first", "middle", "last"], sheets):
        sheet.save(out / (name + ".png"))
    report = {
        "count": len(rows),
        "total_bytes": sum(x["bytes"] for x in rows),
        "all_64_readable": True,
        "visual_contact_sheets": ["first.png", "middle.png", "last.png"],
        "gifs": rows,
    }
    (out / "gif_validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2)
    )
    print(json.dumps({k: v for k, v in report.items() if k != "gifs"}))


if __name__ == "__main__":
    main()
