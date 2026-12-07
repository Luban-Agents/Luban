"""Install only this workbench as a systemd service for the current account."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18766)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        raise ValueError("port must be in [1, 65535]")
    project = Path(__file__).resolve().parents[1]
    executable = project / ".venv/bin/atomic-skill-software"
    if not executable.exists():
        raise ValueError("Install the independent environment first")
    output = args.output_root.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = "atomic-skill-workbench.service"
    unit = Path.home() / ".config/systemd/user" / name

    def quoted(value: Path) -> str:
        return (
            '"'
            + str(value).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
            + '"'
        )

    identity = "WorkingDirectory=" + str(project).replace("%", "%%")
    launch = (
        f"ExecStart={quoted(executable)} --project {quoted(project)} serve "
        f"--port {args.port} --output-root {quoted(output)}"
    )
    marker = "# Managed by AtomicSkillSoftware"
    if unit.exists() and (
        marker not in unit.read_text() or identity not in unit.read_text()
    ):
        raise ValueError("Existing unit belongs to a different installation")
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(f"""{marker}
[Unit]
Description=Atomic Skill Software Workbench

[Service]
Type=simple
{identity}
Environment=PYTHONDONTWRITEBYTECODE=1
{launch}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", name], check=True)
    print(f"Installed {unit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
