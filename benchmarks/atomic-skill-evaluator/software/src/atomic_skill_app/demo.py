"""An explicitly synthetic P12 interface demonstration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def run_state_demo(project: Path, output: Path | None = None) -> dict[str, Any]:
    import numpy as np

    from atomic_skill_backends.guards import AtomicSemanticGuard
    from atomic_skill_backends.state_backend import (
        DEFAULT_FRAME_ID,
        RoboCasaStateBackend,
        RoboCasaStateEnvironment,
    )
    from atomic_skill_backends.verifiers import ReadRobotStateVerifier
    from omni_atomic_skills import ExecutionContext, MemoryEventSink, SkillRuntime

    from .catalog import load_catalog

    registry, _ = load_catalog(project)
    sink = MemoryEventSink()
    runtime = SkillRuntime(registry, event_sink=sink)
    observation = {
        "state.end_effector_position_relative": np.array([0.1, 0.2, 0.3]),
        "state.end_effector_rotation_relative": np.array([0.0, 0.0, 0.0, 1.0]),
        "state.gripper_qpos": np.array([0.02, -0.02]),
        "state.base_position": np.array([0.0, 0.0, 0.9]),
        "state.base_rotation": np.array([0.0, 0.0, 0.0, 1.0]),
    }
    runtime.register_backend("read_robot_state", RoboCasaStateBackend())
    runtime.register_environment(
        "demo_state",
        RoboCasaStateEnvironment(
            observation_provider=lambda invocation, context: observation,
        ),
    )
    runtime.register_verifier(
        "verify_read_robot_state",
        ReadRobotStateVerifier(independent=False),
    )
    runtime.register_guard("default", AtomicSemanticGuard())
    result = runtime.execute(
        "P12",
        {
            "robot_id": "demo-robot",
            "fields": ["ee_pose", "base_pose", "gripper_state"],
            "target_frame": DEFAULT_FRAME_ID,
            "max_age_ms": 500,
            "verification_profile_ref": "profile://demo/state/v1",
        },
        environment_key="demo_state",
        context=ExecutionContext(
            episode_id="synthetic-interface-demo",
            capabilities=frozenset({"robot_state_provider", "transform_tree"}),
        ),
    )
    payload = {
        "evidence_scope": "synthetic_interface_demo",
        "physical_execution": False,
        "note": "输入为内置示例状态；unverified 如实保留，不计入真实技能验证。",
        "result": result.to_dict(),
        "events": [
            {
                **event.to_dict(),
                "evidence_scope": "synthetic_interface_demo",
                "physical_execution": False,
            }
            for event in sink.events
        ],
    }
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        (output / "result.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (output / "runtime_events.jsonl").write_text(
            "".join(
                json.dumps(event, ensure_ascii=False) + "\n"
                for event in payload["events"]
            ),
            encoding="utf-8",
        )
    return payload
