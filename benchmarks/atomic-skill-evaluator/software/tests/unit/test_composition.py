from __future__ import annotations

from collections.abc import Mapping

import pytest

from omni_atomic_skills.composition import (
    CallableAtomicStepRunner,
    CompositeExecutionStatus,
    CompositeExecutor,
)
from omni_atomic_skills.contracts import JsonValue, SkillContract
from omni_atomic_skills.registry import SkillRegistry
from omni_atomic_skills.runtime import (
    ExecutionContext,
    ExecutionObservation,
    ExecutionStatus,
    SkillExecutionResult,
    VerificationResult,
    VerificationVerdict,
)


def _object_schema(
    properties: Mapping[str, Mapping[str, JsonValue]], required: list[str]
) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": required,
        "additionalProperties": False,
    }


def _atomic(
    skill_id: str,
    name: str,
    inputs: Mapping[str, Mapping[str, JsonValue]],
    outputs: Mapping[str, Mapping[str, JsonValue]],
) -> dict[str, JsonValue]:
    return {
        "id": skill_id,
        "name": name,
        "name_zh": f"测试{skill_id}",
        "version": "1.0.0",
        "kind": "atomic_execution",
        "category": "motion_control",
        "subcategory": "test",
        "description": f"{skill_id} test contract",
        "inputs": _object_schema(inputs, list(inputs)),
        "outputs": _object_schema(outputs, list(outputs)),
    }


def _registry(*, on_failure: str = "stop") -> SkillRegistry:
    skills: list[dict[str, JsonValue]] = [
        _atomic(
            "A01",
            "make_left_value",
            {"seed": {"type": "number"}},
            {"value": {"type": "number"}},
        ),
        _atomic(
            "A02",
            "make_right_value",
            {"offset": {"type": "number"}},
            {"value": {"type": "number"}},
        ),
        _atomic(
            "A03",
            "join_values",
            {"left": {"type": "number"}, "right": {"type": "number"}},
            {"total": {"type": "number"}},
        ),
        {
            "id": "C01",
            "name": "compose_values",
            "name_zh": "复合数值",
            "version": "1.0.0",
            "kind": "composite",
            "countable": False,
            "category": "composite_workflow",
            "subcategory": "test",
            "description": "Validate deterministic composite execution.",
            "inputs": _object_schema({"seed": {"type": "number"}}, ["seed"]),
            "outputs": _object_schema(
                {"achieved": {"type": "boolean"}, "total": {"type": "number"}},
                ["achieved", "total"],
            ),
            "steps": [
                {
                    "step_id": "left",
                    "skill_id": "A01",
                    "bindings": {"seed": "$.inputs.seed"},
                    "depends_on": [],
                    "on_failure": on_failure,
                },
                {
                    "step_id": "right",
                    "skill_id": "A02",
                    "bindings": {"offset": "$.defaults.A02.offset"},
                    "depends_on": [],
                },
                {
                    "step_id": "join",
                    "skill_id": "A03",
                    "bindings": {
                        "left": "$.steps.left.outputs.value",
                        "right": "$.steps.right.outputs.value",
                    },
                    "depends_on": ["left", "right"],
                },
            ],
        },
    ]
    return SkillRegistry.from_dict(
        {
            "schema_version": "1.0.0",
            "catalog_version": "1.0.0",
            "generated_at": "2026-09-03T00:00:00Z",
            "skills": skills,
        }
    )


def _step_result(
    contract: SkillContract,
    outputs: Mapping[str, JsonValue],
    *,
    status: ExecutionStatus = ExecutionStatus.SUCCEEDED,
    verdict: VerificationVerdict = VerificationVerdict.PASSED,
    independent: bool = True,
    error_code: str | None = None,
) -> SkillExecutionResult:
    verification = VerificationResult(
        verdict=verdict,
        reason="test verdict",
        verifier_key="independent_test" if independent else "generator_attestation",
        independent=independent,
    )
    return SkillExecutionResult(
        invocation_id=f"invocation-{contract.skill_id}",
        skill_ref=contract.ref,
        status=status,
        started_at="2026-09-03T00:00:00Z",
        finished_at="2026-09-03T00:00:01Z",
        duration_s=1.0,
        outputs=outputs,
        observation=ExecutionObservation(environment_executed=True, outputs=outputs),
        verification=verification,
        events=(),
        error_code=error_code,
        error_message=error_code,
    )


class SuccessfulRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, JsonValue]]] = []

    def run(
        self,
        contract: SkillContract,
        inputs: Mapping[str, JsonValue],
        context: ExecutionContext,
    ) -> SkillExecutionResult:
        copied = dict(inputs)
        self.calls.append((contract.skill_id, copied))
        if contract.skill_id == "A01":
            outputs = {"value": copied["seed"] + 1}
        elif contract.skill_id == "A02":
            outputs = {"value": copied["offset"]}
        else:
            outputs = {"total": copied["left"] + copied["right"]}
        return _step_result(contract, outputs)


def test_static_dag_resolves_all_binding_roots_in_stable_order() -> None:
    runner = SuccessfulRunner()
    executor = CompositeExecutor(_registry(), runner)

    result = executor.execute(
        "C01",
        {"seed": 2},
        defaults={"A02": {"offset": 4}},
    )

    assert result.status is CompositeExecutionStatus.STEPS_COMPLETED
    assert result.success is False
    assert [skill_id for skill_id, _ in runner.calls] == ["A01", "A02", "A03"]
    assert runner.calls == [
        ("A01", {"seed": 2}),
        ("A02", {"offset": 4}),
        ("A03", {"left": 3, "right": 4}),
    ]
    assert result.step_outputs["join"] == {"total": 7}
    assert result.verification.verdict is VerificationVerdict.NOT_RUN


def test_only_independent_composite_verification_can_succeed() -> None:
    executor = CompositeExecutor(_registry(), SuccessfulRunner())
    steps_completed = executor.execute(
        "C01", {"seed": 2}, defaults={"A02": {"offset": 4}}
    )

    self_attested = executor.finalize(
        steps_completed,
        {"achieved": True, "total": 7},
        VerificationResult(
            VerificationVerdict.PASSED,
            "the generator says it passed",
            "generator_attestation",
            False,
        ),
    )
    assert self_attested.status is CompositeExecutionStatus.UNVERIFIED
    assert self_attested.success is False

    verified = executor.finalize(
        steps_completed,
        {"achieved": True, "total": 7},
        VerificationResult(
            VerificationVerdict.PASSED,
            "independent post-state predicate passed",
            "task_verifier",
            True,
        ),
    )
    assert verified.status is CompositeExecutionStatus.SUCCEEDED
    assert verified.success is True


def test_missing_binding_path_fails_explicitly_before_running_that_step() -> None:
    runner = SuccessfulRunner()
    executor = CompositeExecutor(_registry(), runner)

    result = executor.execute("C01", {"seed": 2}, defaults={})

    assert result.status is CompositeExecutionStatus.RUNTIME_ERROR
    assert result.error_code == "BINDING_PATH_MISSING"
    assert result.failed_step_id == "right"
    assert "$.defaults.A02.offset" in result.error_message
    assert [skill_id for skill_id, _ in runner.calls] == ["A01"]


@pytest.mark.parametrize(
    ("atomic_status", "expected"),
    [
        (ExecutionStatus.FAILED, CompositeExecutionStatus.FAILED),
        (ExecutionStatus.DEFERRED, CompositeExecutionStatus.DEFERRED),
        (
            ExecutionStatus.INFRASTRUCTURE_ERROR,
            CompositeExecutionStatus.INFRASTRUCTURE_ERROR,
        ),
        (ExecutionStatus.RUNTIME_ERROR, CompositeExecutionStatus.RUNTIME_ERROR),
        (ExecutionStatus.UNVERIFIED, CompositeExecutionStatus.UNVERIFIED),
    ],
)
def test_atomic_terminal_classification_is_preserved(
    atomic_status: ExecutionStatus, expected: CompositeExecutionStatus
) -> None:
    calls = 0

    def run_once(contract, inputs, context):
        nonlocal calls
        calls += 1
        return _step_result(
            contract,
            {},
            status=atomic_status,
            verdict=VerificationVerdict.NOT_RUN,
            independent=False,
            error_code="atomic_error",
        )

    executor = CompositeExecutor(
        _registry(on_failure="recover"), CallableAtomicStepRunner(run_once)
    )
    result = executor.execute("C01", {"seed": 2}, defaults={"A02": {"offset": 4}})

    assert result.status is expected
    assert result.failed_step_id == "left"
    assert result.error_code == "atomic_error"
    assert (
        calls == 1
    )  # A declared recover policy never triggers hidden retry or recovery.


def test_untrusted_successful_atomic_result_blocks_remaining_steps() -> None:
    calls = 0

    def self_attested(contract, inputs, context):
        nonlocal calls
        calls += 1
        return _step_result(contract, {"value": 3}, independent=False)

    executor = CompositeExecutor(_registry(), CallableAtomicStepRunner(self_attested))
    result = executor.execute("C01", {"seed": 2}, defaults={"A02": {"offset": 4}})

    assert result.status is CompositeExecutionStatus.UNVERIFIED
    assert result.error_code == "STEP_SUCCESS_WITHOUT_INDEPENDENT_VERIFICATION"
    assert result.failed_step_id == "left"
    assert calls == 1


def test_invalid_composite_outputs_cannot_be_verified_into_success() -> None:
    executor = CompositeExecutor(_registry(), SuccessfulRunner())
    steps_completed = executor.execute(
        "C01", {"seed": 2}, defaults={"A02": {"offset": 4}}
    )

    result = executor.finalize(
        steps_completed,
        {"achieved": True},
        VerificationResult(
            VerificationVerdict.PASSED,
            "verifier passed",
            "task_verifier",
            True,
        ),
    )

    assert result.status is CompositeExecutionStatus.RUNTIME_ERROR
    assert result.success is False
    assert result.error_code == "INVALID_COMPOSITE_OUTPUTS"
