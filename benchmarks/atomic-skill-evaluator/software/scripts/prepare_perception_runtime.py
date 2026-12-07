"""Prepare isolated model dependencies from a read-only Python 3.11 SDK snapshot."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-site", type=Path, required=True)
    parser.add_argument("--sam3-site", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--uv", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--transformers-version")
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Runtime output exists; keep it and choose a new directory")
    env = os.environ.copy()
    env.update(
        UV_CACHE_DIR=str(args.cache),
        PYTHONDONTWRITEBYTECODE="1",
        CUDA_VISIBLE_DEVICES="",
    )
    subprocess.run(
        [str(args.uv), "venv", "--python", str(args.python), str(args.output)],
        env=env,
        check=True,
    )
    site = args.output / "lib/python3.11/site-packages"
    for item in sorted(args.source_site.iterdir()):
        if item.name.startswith("__editable__") or item.name.startswith(
            "luban"
        ):
            continue
        if item.suffix == ".pth" and "editable" in item.read_text():
            continue
        subprocess.run(["cp", "--reflink=auto", "-a", str(item), str(site)], check=True)
    shutil.copytree(args.sam3_site / "sam3", site / "sam3")
    shutil.copytree(
        args.sam3_site / "sam3-0.1.0.dist-info", site / "sam3-0.1.0.dist-info"
    )
    requirements = [
        "numpy==1.26.4",
        "timm>=1.0.17",
        "ftfy==6.1.1",
        "iopath==0.1.10",
        "pycocotools",
        "einops",
    ]
    if args.transformers_version:
        requirements.append(f"transformers=={args.transformers_version}")
    subprocess.run(
        [
            str(args.uv),
            "pip",
            "install",
            "--python",
            str(args.output / "bin/python"),
            *requirements,
        ],
        env=env,
        check=True,
    )
    freeze = subprocess.check_output(
        [str(args.uv), "pip", "freeze", "--python", str(args.output / "bin/python")],
        env=env,
        text=True,
    )
    (args.output / "sdk-freeze.txt").write_text(freeze)
    (args.output / "sdk-origin.json").write_text(
        json.dumps(
            {
                "source_site": str(args.source_site),
                "sam3_source_site": str(args.sam3_site),
                "python": str(args.python),
                "source_read_only": True,
                "unified_package_copied": False,
                "transformers_version_override": args.transformers_version,
                "freeze_note": "Dependency snapshot; not a complete migration command.",
            },
            indent=2,
        )
        + "\n"
    )
    print(f"Prepared isolated runtime: {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
