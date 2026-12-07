"""Version-pinned offline replay commands for the standalone application."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from omni_atomic_skills import (
    AtomicProgram,
    AtomicProgramExecutor,
    ExecutionContext,
    JsonlReplayProgramRunner,
    runtime_events_to_replay,
)

from .catalog import load_catalog


def summarize_trace(path: Path) -> dict[str, Any]:
    events = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    records = runtime_events_to_replay(events)
    return {
        "evidence_scope": "offline_replay",
        "physical_execution": False,
        "event_count": len(events),
        "invocation_count": len(records),
        "records": records,
        "note": "这些终态来自历史日志；本次没有重新执行模型或机器人。",
    }


def replay_program(
    project: Path, program_path: Path, trace_path: Path
) -> dict[str, Any]:
    registry, _ = load_catalog(project)
    program = AtomicProgram.from_dict(
        json.loads(program_path.read_text(encoding="utf-8"))
    )
    runner = JsonlReplayProgramRunner(trace_path)
    executor = AtomicProgramExecutor(registry, runner)
    compiled = executor.compile(program)
    # Pin wildcards to the contracts resolved now, so an old trace cannot be
    # accepted merely because the user omitted a version in the program.
    program = replace(
        program,
        steps=tuple(
            replace(step, version_constraint=f"=={contract.version}")
            for step, contract in zip(program.steps, compiled.contracts, strict=True)
        ),
    )
    metadata = dict(program.metadata)
    result = executor.execute(program, context=ExecutionContext(metadata=metadata))
    return {
        "evidence_scope": "offline_replay",
        "physical_execution": False,
        "remaining_records": runner.remaining,
        "note": "回放状态只用于控制流检查，不能晋级为真实执行或进化证据。",
        "result": result.to_dict(),
    }
