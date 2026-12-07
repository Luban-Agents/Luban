from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from atomic_skill_backends import (
    STUB_ENVIRONMENT_KEY,
    build_stub_atomic_skill_runtime,
)
from omni_atomic_skills import (
    AtomicProgram,
    AtomicProgramExecutor,
    AtomicSkillEvolutionEngine,
    EvolutionController,
    EvolutionStore,
    JsonlReplayProgramRunner,
    ProgramValidationError,
    ReplayConversionError,
    SkillRegistry,
    SkillRuntimeProgramRunner,
    program_execution_to_evolution_events,
    runtime_events_to_replay,
)
from omni_atomic_skills.contracts import SemanticVersion, SkillRef
from omni_atomic_skills.runtime import (
    ExecutionContext,
    ExecutionStatus,
    SkillExecutionResult,
    VerificationResult,
    VerificationVerdict,
)

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "catalogs" / "v2.2" / "atomic_skills.json"
P01_INPUTS = {
    "image_ref": "file:///tmp/frame.png",
    "score_threshold": 0.2,
    "frame_id": "map",
    "verification_profile_ref": "profile://p01/v1",
}


@dataclass
class _Result:
    success: bool
    error_message: str | None = None
    outputs: dict | None = None

    def to_dict(self):
        return {
            "success": self.success,
            "error_message": self.error_message,
            "outputs": self.outputs or {},
        }


class _Runner:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def run(self, skill, inputs, *, version_constraint, context):
        self.calls.append((skill, dict(inputs), version_constraint))
        return self.results.pop(0)


def _runtime_result(status, error_code=None):
    return SkillExecutionResult(
        invocation_id="invocation",
        skill_ref=SkillRef("P01", SemanticVersion.parse("2.2.0")),
        status=status,
        started_at="2026-09-17T00:00:00Z",
        finished_at="2026-09-17T00:00:01Z",
        duration_s=1.0,
        outputs={},
        observation=None,
        verification=VerificationResult(
            verdict=(
                VerificationVerdict.PASSED
                if status is ExecutionStatus.SUCCEEDED
                else VerificationVerdict.INCONCLUSIVE
            ),
            reason="test",
            verifier_key="test-verifier",
            independent=status is ExecutionStatus.SUCCEEDED,
        ),
        events=(),
        error_code=error_code,
    )


def _program(**step_overrides):
    step = {
        "step_id": "detect",
        "skill": "P01",
        "version_constraint": "==2.2.0",
        "inputs": P01_INPUTS,
    }
    step.update(step_overrides)
    return AtomicProgram.from_dict({"program_id": "p01-program", "steps": [step]})


def test_compile_resolves_atomic_contract():
    registry = SkillRegistry.load_json_files([CATALOG])
    compiled = AtomicProgramExecutor(registry, _Runner([_Result(True)])).compile(
        _program()
    )
    assert str(compiled.contracts[0].ref) == "P01@2.2.0"


def test_program_rejects_arbitrary_code_fields():
    with pytest.raises(ProgramValidationError, match="unknown step fields"):
        AtomicProgram.from_dict(
            {
                "program_id": "unsafe",
                "steps": [
                    {
                        "step_id": "detect",
                        "skill": "P01",
                        "inputs": P01_INPUTS,
                        "python": "open('/tmp/x', 'w')",
                    }
                ],
            }
        )


def test_execution_retries_once_then_succeeds():
    runner = _Runner([_Result(False, "transient"), _Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(_program(max_attempts=2))
    assert result.success is True
    assert result.step_results[0].attempts == 2
    assert len(runner.calls) == 2


def test_execution_stops_after_failed_step():
    runner = _Runner([_Result(False, "failed")])
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(_program())
    assert result.status == "failed"
    assert result.failed_step_id == "detect"


def test_metadata_condition_skips_step_without_calling_runner():
    runner = _Runner([_Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(
        _program(when={"ref": "context.metadata.enabled", "equals": False}),
        context=ExecutionContext(metadata={"enabled": True}),
    )
    assert result.success is False
    assert result.status == "skipped"
    assert result.skipped_step_ids == ("detect",)
    assert runner.calls == []


def test_metadata_condition_runs_matching_step():
    runner = _Runner([_Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(
        _program(when={"ref": "context.metadata.enabled", "equals": True}),
        context=ExecutionContext(metadata={"enabled": True}),
    )
    assert result.success is True
    assert result.skipped_step_ids == ()
    assert len(runner.calls) == 1


def test_condition_rejects_expression_fields():
    with pytest.raises(ProgramValidationError, match="exactly ref and equals"):
        _program(when={"expression": "context.metadata.enabled"})


def test_runtime_retry_uses_catalog_failure_code():
    registry = SkillRegistry.load_json_files([CATALOG])
    retryable = _runtime_result(ExecutionStatus.FAILED, "TIMEOUT")
    succeeded = _runtime_result(ExecutionStatus.SUCCEEDED)
    runner = _Runner([retryable, succeeded])
    result = AtomicProgramExecutor(registry, runner).execute(_program(max_attempts=2))
    assert result.success is True
    assert result.step_results[0].attempts == 2


def test_runtime_retry_stops_on_non_retryable_failure_code():
    registry = SkillRegistry.load_json_files([CATALOG])
    runner = _Runner([_runtime_result(ExecutionStatus.FAILED, "CANCELLED")])
    result = AtomicProgramExecutor(registry, runner).execute(_program(max_attempts=2))
    assert result.success is False
    assert result.step_results[0].attempts == 1


def test_execution_resolves_context_metadata_reference():
    runner = _Runner([_Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    program = _program(
        inputs={
            "image_ref": {"$ref": "context.metadata.image_ref"},
            "score_threshold": 0.2,
            "frame_id": {"$ref": "context.metadata.frame_id"},
            "verification_profile_ref": "profile://p01/v1",
        }
    )
    result = AtomicProgramExecutor(registry, runner).execute(
        program,
        context=ExecutionContext(
            metadata={"image_ref": "file:///tmp/episode.png", "frame_id": "frame-7"}
        ),
    )
    assert result.success is True
    assert runner.calls[0][1]["image_ref"] == "file:///tmp/episode.png"
    assert runner.calls[0][1]["frame_id"] == "frame-7"


def _perception_chain(**first_overrides):
    first = {"step_id": "detect", "skill": "P01", "inputs": P01_INPUTS}
    first.update(first_overrides)
    return AtomicProgram.from_dict(
        {
            "program_id": "detect-and-segment",
            "steps": [
                first,
                {
                    "step_id": "segment",
                    "skill": "P02",
                    "inputs": {
                        "image_ref": P01_INPUTS["image_ref"],
                        "detections": {"$step": "detect.outputs.detections"},
                        "mask_format": "png_rle",
                        "score_threshold": 0.2,
                        "verification_profile_ref": "profile://p02/v1",
                    },
                },
            ],
        }
    )


def test_execution_passes_p01_detections_to_p02_without_aliasing():
    detections = [
        {
            "object_id": "mug-1",
            "class_name": "mug",
            "bbox_xyxy": [1, 2, 30, 40],
            "score": 0.8,
        }
    ]
    runner = _Runner([_Result(True, outputs={"detections": detections}), _Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(_perception_chain())
    assert result.success is True
    assert [call[0] for call in runner.calls] == ["P01", "P02"]
    assert runner.calls[1][1]["detections"] == detections
    runner.calls[1][1]["detections"][0]["score"] = 0.0
    assert detections[0]["score"] == 0.8
    assert (
        result.step_results[0].result.to_dict()["outputs"]["detections"][0]["score"]
        == 0.8
    )


@pytest.mark.parametrize(
    "outputs, error",
    [
        ({}, "missing output key"),
        ({"detections": "wrong type"}, "invalid resolved inputs"),
    ],
)
def test_invalid_producer_output_prevents_downstream_call(outputs, error):
    runner = _Runner([_Result(True, outputs=outputs)])
    registry = SkillRegistry.load_json_files([CATALOG])
    with pytest.raises(ProgramValidationError, match=error):
        AtomicProgramExecutor(registry, runner).execute(_perception_chain())
    assert len(runner.calls) == 1


def test_step_outputs_do_not_leak_between_executions():
    runner = _Runner([_Result(True, outputs={"detections": []}), _Result(True)])
    executor = AtomicProgramExecutor(SkillRegistry.load_json_files([CATALOG]), runner)
    program = _perception_chain(
        when={"ref": "context.metadata.enabled", "equals": True}
    )
    assert executor.execute(
        program, context=ExecutionContext(metadata={"enabled": True})
    ).success
    with pytest.raises(ProgramValidationError, match="unavailable step"):
        executor.execute(program, context=ExecutionContext(metadata={"enabled": False}))
    assert len(runner.calls) == 2


def test_step_reference_cannot_point_forward():
    program = AtomicProgram.from_dict(
        {
            "program_id": "forward-ref",
            "steps": [
                {
                    "step_id": "first",
                    "skill": "P01",
                    "inputs": {
                        **P01_INPUTS,
                        "image_ref": {"$step": "second.outputs.model_version"},
                    },
                },
                {"step_id": "second", "skill": "P01", "inputs": P01_INPUTS},
            ],
        }
    )
    registry = SkillRegistry.load_json_files([CATALOG])
    with pytest.raises(ProgramValidationError, match="not earlier"):
        AtomicProgramExecutor(registry, _Runner([])).execute(program)


def test_execution_resolves_episode_artifact_reference():
    runner = _Runner([_Result(True)])
    registry = SkillRegistry.load_json_files([CATALOG])
    program = _program(
        inputs={
            "image_ref": {"$artifact": "episode://frames/0"},
            "score_threshold": 0.2,
            "frame_id": "frame-7",
            "verification_profile_ref": "profile://p01/v1",
        }
    )
    result = AtomicProgramExecutor(registry, runner).execute(
        program,
        context=ExecutionContext(
            metadata={"artifacts": {"episode://frames/0": "file:///tmp/episode.png"}}
        ),
    )
    assert result.success is True
    assert runner.calls[0][1]["image_ref"] == "file:///tmp/episode.png"


def test_artifact_reference_requires_episode_scheme():
    program = _program(
        inputs={
            "image_ref": {"$artifact": "file:///tmp/episode.png"},
            "score_threshold": 0.2,
            "frame_id": "frame-7",
            "verification_profile_ref": "profile://p01/v1",
        }
    )
    registry = SkillRegistry.load_json_files([CATALOG])
    with pytest.raises(ProgramValidationError, match="must start with 'episode://'"):
        AtomicProgramExecutor(registry, _Runner([])).execute(
            program,
            context=ExecutionContext(metadata={"artifacts": {}}),
        )


def test_code_policy_bridges_real_skill_runtime_stub(tmp_path):
    catalog = ROOT / "catalogs" / "v2.1" / "atomic_skills.json"
    runtime = build_stub_atomic_skill_runtime([catalog])
    registry = SkillRegistry.load_json_files([catalog])
    program = AtomicProgram.from_dict(
        {
            "program_id": "p01-runtime-smoke",
            "steps": [
                {
                    "step_id": "detect",
                    "skill": "P01",
                    "inputs": P01_INPUTS,
                    "version_constraint": "*",
                }
            ],
        }
    )
    runner = SkillRuntimeProgramRunner(
        runtime,
        environment_by_skill={"P01": STUB_ENVIRONMENT_KEY},
        verifier_by_skill={"P01": "verify_detect_objects"},
    )
    result = AtomicProgramExecutor(registry, runner).execute(
        program,
        context=ExecutionContext(
            episode_id="stub-episode",
            capabilities=frozenset({"rgb_camera", "object_detector"}),
        ),
    )
    assert result.status == "failed"
    assert result.step_results[0].result.status is ExecutionStatus.UNVERIFIED
    events = program_execution_to_evolution_events(
        result, episode_id="stub-episode", identity="stub:0"
    )
    assert events[0].outcome.value == "unverified"
    engine = AtomicSkillEvolutionEngine(
        EvolutionController(
            EvolutionStore(tmp_path / "evolution.jsonl"), proposal_only=True
        )
    )
    engine.ingest(events[0])
    assert len(engine.store.executions()) == 1


def test_reference_cannot_escape_context_metadata():
    registry = SkillRegistry.load_json_files([CATALOG])
    program = _program(
        inputs={
            "image_ref": {"$ref": "observation.image_ref"},
            "score_threshold": 0.2,
            "frame_id": "frame-7",
            "verification_profile_ref": "profile://p01/v1",
        }
    )
    with pytest.raises(ProgramValidationError, match="must start with"):
        AtomicProgramExecutor(registry, _Runner([])).execute(program)


def test_jsonl_replay_consumes_matching_skill(tmp_path):
    replay_path = tmp_path / "episode.jsonl"
    replay_path.write_text(
        '{"skill_ref":"P01@2.2.0","status":"succeeded"}\n',
        encoding="utf-8",
    )
    runner = JsonlReplayProgramRunner(replay_path)
    registry = SkillRegistry.load_json_files([CATALOG])
    result = AtomicProgramExecutor(registry, runner).execute(_program())
    assert result.success is True
    assert runner.remaining == 0


def test_jsonl_replay_rejects_skill_order_mismatch(tmp_path):
    replay_path = tmp_path / "episode.jsonl"
    replay_path.write_text(
        '{"skill_ref":"P02@2.2.0","status":"succeeded"}\n',
        encoding="utf-8",
    )
    runner = JsonlReplayProgramRunner(replay_path)
    registry = SkillRegistry.load_json_files([CATALOG])
    with pytest.raises(ProgramValidationError, match="skill mismatch"):
        AtomicProgramExecutor(registry, runner).execute(_program())


def test_jsonl_replay_rejects_contract_version_mismatch(tmp_path):
    replay_path = tmp_path / "episode.jsonl"
    replay_path.write_text(
        '{"skill_ref":"P01@2.1.0-draft.1","status":"succeeded"}\n',
        encoding="utf-8",
    )
    runner = JsonlReplayProgramRunner(replay_path)
    registry = SkillRegistry.load_json_files([CATALOG])
    with pytest.raises(ProgramValidationError, match="version mismatch"):
        AtomicProgramExecutor(registry, runner).execute(_program())


def test_runtime_events_convert_only_finalized_outcome():
    records = runtime_events_to_replay(
        [
            {
                "event_type": "invocation_requested",
                "invocation_id": "i1",
                "skill_ref": "P01",
            },
            {
                "event_type": "environment_execution_finished",
                "invocation_id": "i1",
                "skill_ref": "P01@2.2.0",
                "data": {"environment_executed": True},
            },
            {
                "event_type": "invocation_finalized",
                "invocation_id": "i1",
                "skill_ref": "P01@2.2.0",
                "data": {"status": "unverified"},
            },
        ]
    )
    assert records == [
        {
            "skill_ref": "P01@2.2.0",
            "status": "unverified",
            "invocation_id": "i1",
            "timestamp": None,
            "source_event_type": "invocation_finalized",
        }
    ]


def test_runtime_events_require_finalization_in_strict_mode():
    with pytest.raises(ReplayConversionError, match="without finalization"):
        runtime_events_to_replay(
            [{"event_type": "invocation_requested", "invocation_id": "i1"}]
        )
