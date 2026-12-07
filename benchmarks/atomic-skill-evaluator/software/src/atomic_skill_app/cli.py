"""CLI entry point for the independent atomic skill software."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from omni_atomic_skills import convert_runtime_events_file

from .catalog import catalog_report, report_csv, validate_program


def _output(payload: dict[str, Any], destination: Path | None) -> None:
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if destination is None:
        print(content)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        print(f"Saved {destination}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="原子技能独立管理与验证软件")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "report"):
        command = commands.add_parser(name)
        command.add_argument("--out", type=Path)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=18766)
    serve.add_argument("--output-root", type=Path)
    compile_parser = commands.add_parser("compile-program")
    compile_parser.add_argument("program", type=Path)
    compile_parser.add_argument("--out", type=Path)
    replay = commands.add_parser("replay-program")
    replay.add_argument("program", type=Path)
    replay.add_argument("trace", type=Path)
    replay.add_argument("--out", type=Path)
    convert = commands.add_parser("convert-trace")
    convert.add_argument("source", type=Path)
    convert.add_argument("destination", type=Path)
    demo = commands.add_parser("demo-state")
    demo.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    project = args.project.expanduser().resolve()
    try:
        if args.command in ("validate", "report"):
            report = catalog_report(project)
            _output(report, args.out)
            if args.command == "report" and args.out is not None:
                args.out.with_suffix(".csv").write_text(
                    report_csv(report), encoding="utf-8-sig"
                )
            return 0 if report["valid"] else 2
        if args.command == "compile-program":
            payload = json.loads(args.program.read_text(encoding="utf-8"))
            _output(validate_program(project, payload), args.out)
        elif args.command == "replay-program":
            from .replay import replay_program

            _output(replay_program(project, args.program, args.trace), args.out)
        elif args.command == "convert-trace":
            count = convert_runtime_events_file(args.source, args.destination)
            print(f"Converted {count} finalized invocations")
        elif args.command == "demo-state":
            from .demo import run_state_demo

            _output(run_state_demo(project, args.out), None)
        elif args.command == "serve":
            from .server import serve

            if not 1 <= args.port <= 65535:
                raise ValueError("port must be in [1, 65535]")
            serve(project, args.port, args.output_root or project / "runs")
    except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0
