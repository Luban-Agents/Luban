from __future__ import annotations

import json

import pytest

from omni_atomic_skills import (
    CallableBackendAdapter,
    CallableEnvironmentAdapter,
    CallablePreflightGuard,
    CallableVerifierAdapter,
    ExecutionObservation,
    ExecutionStatus,
    InvocationState,
    JsonlEventSink,
    RuntimeEvent,
    RuntimeExecutionError,
    SkillRegistry,
    SkillRuntime,
    VerificationResult,
    VerificationVerdict,
)


@pytest.mark.parametrize("advance", [0.0, 2.5])
def test_wall_time_and_physics_time_have_distinct_clocks(advance):
    runtime = _runtime(verifier=True)

    class PhysicsEnvironment:
        time_s = 20.0

        def simulation_time_s(self):
            return self.time_s

        def execute(self, invocation, context):
            self.time_s += advance
            return ExecutionObservation(
                environment_executed=True, outputs={"reached": True}
            )

    runtime.register_environment("physics", PhysicsEnvironment())
    runtime.register_verifier(
        "task_verifier",
        CallableVerifierAdapter(
            lambda *args: VerificationResult(
                VerificationVerdict.PASSED, "reached", "independent", True
            )
        ),
    )
    result = runtime.execute(
        "T01", {"target": 0.5}, environment_key="physics"
    ).to_dict()
    assert result["success"]
    assert result["wall_duration_s"] == result["duration_s"]
    assert result["simulation_duration_s"] == advance
    assert result["timing"]["simulation_time_status"] == "measured_physics_clock"
    assert result["timing"]["simulation_start_s"] == 20.0
    assert result["timing"]["simulation_end_s"] == 20.0 + advance


def test_missing_simulation_clock_is_not_replaced_by_wall_time():
    runtime = _runtime(verifier=True)
    runtime.register_environment(
        "image",
        CallableEnvironmentAdapter(
            lambda *args: ExecutionObservation(
                environment_executed=True, outputs={"reached": True}
            )
        ),
    )
    runtime.register_verifier(
        "task_verifier",
        CallableVerifierAdapter(
            lambda *args: VerificationResult(
                VerificationVerdict.PASSED, "reached", "independent", True
            )
        ),
    )
    result = runtime.execute("T01", {"target": 0.5}, environment_key="image").to_dict()
    assert result["success"]
    assert result["simulation_duration_s"] is None
    assert result["wall_duration_s"] >= 0


def test_reset_simulation_clock_is_recorded_as_unmeasured():
    runtime = _runtime(verifier=True)

    class ResetEnvironment:
        value = 10.0

        def simulation_time_s(self):
            return self.value

        def execute(self, invocation, context):
            self.value = 0.0
            return ExecutionObservation(
                environment_executed=True, outputs={"reached": True}
            )

    runtime.register_environment("physics", ResetEnvironment())
    runtime.register_verifier(
        "task_verifier",
        CallableVerifierAdapter(
            lambda *args: VerificationResult(
                VerificationVerdict.PASSED, "reached", "independent", True
            )
        ),
    )
    result = runtime.execute(
        "T01", {"target": 0.5}, environment_key="physics"
    ).to_dict()
    assert result["success"]
    assert result["simulation_duration_s"] is None
    assert result["timing"]["simulation_time_status"] == "clock_reset"


def _registry(*, verifier: bool = False) -> SkillRegistry:
    skill = {
        "id": "T01",
        "name": "move_test_target",
        "name_zh": "测试目标移动",
        "version": "1.0.0",
        "kind": "atomic_execution",
        "category": "motion_control",
        "subcategory": "test",
        "description": "用于验证两阶段运行时语义。",
        "inputs": {
            "type": "object",
            "properties": {"target": {"type": "number"}},
            "required": ["target"],
            "additionalProperties": False,
        },
        "outputs": {
            "type": "object",
            "properties": {"reached": {"type": "boolean"}},
            "required": ["reached"],
            "additionalProperties": False,
        },
        "dependencies": [],
        "state_preconditions": ["robot is ready"],
        "invariants": ["arm remains inside workspace"],
        "resources": {"exclusive": ["arm"]},
        "executor": {"adapter_key": "policy"},
    }
    if verifier:
        skill["verifier"] = {"adapter_key": "task_verifier"}
    return SkillRegistry.from_dict(
        {
            "schema_version": "1.0.0",
            "catalog_version": "1.0.0",
            "generated_at": "2026-09-03T00:00:00Z",
            "skills": [skill],
        }
    )


def _runtime(*, verifier: bool = False) -> SkillRuntime:
    runtime = SkillRuntime(_registry(verifier=verifier))
    runtime.register_backend(
        "policy",
        CallableBackendAdapter(
            lambda contract, inputs, context: {"command": {"move_to": inputs["target"]}}
        ),
    )
    runtime.register_guard(
        "default",
        CallablePreflightGuard(
            lambda contract, inputs, context: {
                "passed": True,
                "reason": "preconditions and resources are available",
                "checks": {"workspace": True, "arm_lock": True},
            }
        ),
    )
    return runtime


def test_prepare_only_creates_pending_command_not_success() -> None:
    runtime = _runtime()

    invocation = runtime.prepare("T01", {"target": 0.5})

    assert invocation.state is InvocationState.PREPARED
    assert (
        runtime.invocation_state(invocation.invocation_id) is InvocationState.PREPARED
    )
    assert invocation.prepared_command.command == {"move_to": 0.5}
    prepared_event = next(
        event for event in invocation.events if event.event_type == "command_prepared"
    )
    assert prepared_event.data["success_claimed"] is False


def test_jsonl_event_sink_appends_worker_local_runtime_events(tmp_path) -> None:
    event_path = tmp_path / "worker-0.jsonl"
    sink = JsonlEventSink(event_path)
    first = RuntimeEvent("e-1", "i-1", "2026-09-03T00:00:00Z", "prepared", "T01@1.0.0")
    second = RuntimeEvent(
        "e-2",
        "i-1",
        "2026-09-03T00:00:01Z",
        "finalized",
        "T01@1.0.0",
        {"status": "unverified"},
    )

    sink.emit(first)
    sink.emit(second)

    records = [
        json.loads(line) for line in event_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [record["event_id"] for record in records] == ["e-1", "e-2"]
    assert records[1]["data"]["status"] == "unverified"


def test_only_explicit_independent_verifier_can_mark_success() -> None:
    runtime = _runtime(verifier=True)
    runtime.register_environment(
        "sim",
        CallableEnvironmentAdapter(
            lambda invocation, context: {
                "environment_executed": True,
                "outputs": {"reached": True},
                "post_state": {"position": 0.5},
            }
        ),
    )
    runtime.register_verifier(
        "task_verifier",
        CallableVerifierAdapter(
            lambda contract, invocation, observation, context: {
                "verdict": "passed",
                "reason": "post-state independently confirms the target",
                "independent": True,
                "criteria": {"target_reached": True},
            }
        ),
    )

    result = runtime.execute("T01", {"target": 0.5}, environment_key="sim")

    assert result.status is ExecutionStatus.SUCCEEDED
    assert result.success is True
    assert result.verification.independent is True


def test_schema_only_and_boolean_verdict_cannot_mark_success() -> None:
    runtime = _runtime()
    runtime.register_environment(
        "sim",
        CallableEnvironmentAdapter(
            lambda invocation, context: {
                "environment_executed": True,
                "outputs": {"reached": True},
            }
        ),
    )

    schema_result = runtime.execute("T01", {"target": 0.5}, environment_key="sim")
    assert schema_result.status is ExecutionStatus.UNVERIFIED
    assert schema_result.success is False

    second = runtime.prepare("T01", {"target": 0.5})
    runtime.register_verifier(
        "boolean_verifier", CallableVerifierAdapter(lambda *arguments: True)
    )
    boolean_result = runtime.finalize(
        second,
        ExecutionObservation(environment_executed=True, outputs={"reached": True}),
        verifier_key="boolean_verifier",
    )
    assert boolean_result.status is ExecutionStatus.UNVERIFIED
    assert boolean_result.verification.independent is False


def test_duplicate_finalize_is_rejected() -> None:
    runtime = _runtime()
    invocation = runtime.prepare("T01", {"target": 0.5})
    observation = ExecutionObservation(
        environment_executed=True, outputs={"reached": True}
    )
    verdict = VerificationResult(
        VerificationVerdict.PASSED,
        "independent post-state match",
        "external_task_verifier",
        True,
    )

    first = runtime.record_verification(invocation, observation, verdict)
    assert first.status is ExecutionStatus.SUCCEEDED
    with pytest.raises(RuntimeExecutionError) as captured:
        runtime.record_verification(invocation, observation, verdict)
    assert captured.value.code == "invalid_invocation_state"


def test_api_deferred_is_not_counted_as_skill_failure() -> None:
    runtime = _runtime()
    runtime.register_environment(
        "remote",
        CallableEnvironmentAdapter(
            lambda invocation, context: {
                "api_deferred": True,
                "error_message": "rate-limited upstream",
            }
        ),
    )

    result = runtime.execute("T01", {"target": 0.5}, environment_key="remote")

    assert result.status is ExecutionStatus.DEFERRED
    assert result.status is not ExecutionStatus.FAILED
    assert result.verification.verdict is VerificationVerdict.NOT_RUN


def test_malformed_observation_finishes_as_runtime_error() -> None:
    runtime = _runtime()
    invocation = runtime.prepare("T01", {"target": 0.5})

    result = runtime.finalize(invocation, {"environment_executed": True, "outputs": []})

    assert result.status is ExecutionStatus.RUNTIME_ERROR
    assert (
        runtime.invocation_state(invocation.invocation_id) is InvocationState.FINALIZED
    )


def test_semantic_constraints_fail_closed_without_guard() -> None:
    runtime = SkillRuntime(_registry())
    runtime.register_backend(
        "policy", CallableBackendAdapter(lambda contract, inputs, context: {"move": 1})
    )

    with pytest.raises(RuntimeExecutionError) as captured:
        runtime.prepare("T01", {"target": 0.5})

    assert captured.value.code == "preflight_guard_missing"


def test_catalog_fragments_are_validated_as_one_graph(tmp_path) -> None:
    object_schema = {"type": "object", "properties": {}, "additionalProperties": False}
    atomic = {
        "schema_version": "1.0.0",
        "catalog_version": "1.0.0",
        "generated_at": "2026-09-03T00:00:00Z",
        "skills": [
            {
                "id": "T01",
                "name": "test_leaf",
                "name_zh": "测试叶技能",
                "version": "1.0.0",
                "kind": "atomic_execution",
                "countable": True,
                "category": "test",
                "subcategory": "test",
                "description": "一个可计数叶技能。",
                "inputs": object_schema,
                "outputs": object_schema,
                "dependencies": [],
            }
        ],
    }
    composite = {
        "schema_version": "1.0.0",
        "catalog_version": "1.0.0",
        "generated_at": "2026-09-03T00:00:00Z",
        "skills": [
            {
                "id": "C01",
                "name": "test_composite",
                "name_zh": "测试复合技能",
                "version": "1.0.0",
                "kind": "composite",
                "countable": False,
                "category": "test",
                "subcategory": "test",
                "description": "由叶技能构成。",
                "inputs": object_schema,
                "outputs": object_schema,
                "dependencies": [],
                "steps": [
                    {
                        "step_id": "leaf",
                        "skill_id": "T01",
                        "depends_on": [],
                        "bindings": {},
                    }
                ],
            }
        ],
    }
    atomic_path = tmp_path / "atomic.json"
    composite_path = tmp_path / "composite.json"
    atomic_path.write_text(json.dumps(atomic), encoding="utf-8")
    composite_path.write_text(json.dumps(composite), encoding="utf-8")

    registry = SkillRegistry.load_json_files([atomic_path, composite_path])

    assert registry.summary()["atomic_skill_ids"] == 1
    assert registry.summary()["contract_versions"] == 2
    assert len(registry.graph.edges) == 1
