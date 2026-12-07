"""Run an explicitly selected, bounded experiment with machine configuration."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("simulation", "api"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads(args.config.read_text())
    values = config[args.kind]
    destination = args.output or Path(config["output_root"]) / (
        args.kind
        + "_"
        + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ_")
        + uuid4().hex[:8]
    )
    if destination.exists():
        raise ValueError("Output must be a new directory")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if args.kind == "simulation":
        command = [
            values["python"],
            str(root / "scripts/run_real_atomic_probes.py"),
            "--project",
            str(root),
            "--output",
            str(destination),
            "--seeds",
            *map(str, values["seeds"]),
            "--max-steps",
            str(values["max_steps"]),
        ]
        env.update(
            CUDA_VISIBLE_DEVICES=str(values["gpu"]),
            MUJOCO_GL="egl",
            MUJOCO_EGL_DEVICE_ID=str(values["gpu"]),
        )
    else:
        command = [
            str(root / ".venv/bin/python"),
            str(root / "scripts/run_api_program_probe.py"),
            "--project",
            str(root),
            "--output",
            str(destination),
            "--base-url",
            values["base_url"],
            "--model",
            values["model"],
        ]
        if not args.dry_run and not env.get("ATOMIC_API_KEY"):
            key_file = Path(values["key_file"]).expanduser()
            if key_file.exists():
                info = key_file.stat()
                if (
                    info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or key_file.is_symlink()
                ):
                    raise ValueError("API key must be an owned, regular 0600 file")
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("API key must be a regular file")
                env["ATOMIC_API_KEY"] = key_file.read_text().strip()
            else:
                env["ATOMIC_API_KEY"] = getpass.getpass("API key: ").strip()
            if not env["ATOMIC_API_KEY"]:
                raise ValueError("API key is empty")
    print(
        json.dumps(
            {
                "kind": args.kind,
                "command": command,
                "timeout_seconds": values["timeout_seconds"],
                "dry_run": args.dry_run,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.dry_run:
        return 0
    return subprocess.run(
        command, cwd=root, env=env, timeout=values["timeout_seconds"], check=False
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
