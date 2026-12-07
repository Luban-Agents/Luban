"""A small, typed code-as-policy layer for atomic skills.

The first version deliberately uses a data-only program representation.  A
program can call registered atomic skills in a bounded sequence and retry a
failed call a bounded number of times, but it cannot execute arbitrary Python,
change a contract, or declare success without the existing runtime verifier.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .contracts import (
    JsonValue,
    SemanticVersion,
    SkillContract,
    SkillKind,
    VersionConstraint,
)
from .registry import SkillRegistry
from .runtime import ExecutionContext, SkillExecutionResult, SkillRuntime


class ProgramValidationError(ValueError):
    """A program is not safe or valid for the selected atomic catalog."""


@runtime_checkable
class ProgramRunResult(Protocol):
    @property
    def success(self) -> bool: ...

    @property
    def error_message(self) -> str | None: ...

    def to_dict(self) -> dict[str, Any]: ...


_FORBIDDEN_PROGRAM_KEYS = frozenset(
    {"python", "source", "code", "eval", "exec", "import", "shell", "network"}
)


def _json_copy(value: Any, path: str) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ProgramValidationError(f"{path} must be JSON-serializable") from exc


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProgramValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _reject_executable_fields(value: Any, path: str = "program") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key).lower()
            if key_text in _FORBIDDEN_PROGRAM_KEYS:
                raise ProgramValidationError(f"{path}.{key} is not allowed")
            _reject_executable_fields(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_executable_fields(item, f"{path}[{index}]")


def _contains_input_ref(value: Any) -> bool:
    if isinstance(value, Mapping):
        if set(value) in ({"$ref"}, {"$artifact"}, {"$step"}):
            return True
        return any(_contains_input_ref(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_input_ref(item) for item in value)
    return False


def _resolve_input_refs(
    value: Any,
    context: ExecutionContext,
    path: str,
    step_outputs: Mapping[str, Mapping[str, Any]] | None = None,
) -> Any:
    """Resolve declared metadata, artifact, and prior-step references."""

    if isinstance(value, Mapping):
        if "$artifact" in value:
            if set(value) != {"$artifact"}:
                raise ProgramValidationError(
                    f"{path} artifact objects may only contain $artifact"
                )
            reference = _require_text(value["$artifact"], f"{path}.$artifact")
            if not reference.startswith("episode://"):
                raise ProgramValidationError(
                    f"{path} artifact reference must start with 'episode://'"
                )
            artifacts = context.metadata.get("artifacts")
            if not isinstance(artifacts, Mapping) or reference not in artifacts:
                raise ProgramValidationError(
                    f"{path} references missing episode artifact {reference!r}"
                )
            return _json_copy(artifacts[reference], path)
        if "$step" in value:
            if set(value) != {"$step"}:
                raise ProgramValidationError(
                    f"{path} step objects may only contain $step"
                )
            reference = _require_text(value["$step"], f"{path}.$step")
            step_id, marker, suffix = reference.partition(".outputs")
            if not marker or not step_id or (suffix and not suffix.startswith(".")):
                raise ProgramValidationError(
                    f"{path} step reference must use '<step_id>.outputs[.<key>]'"
                )
            if not isinstance(step_outputs, Mapping) or step_id not in step_outputs:
                raise ProgramValidationError(
                    f"{path} references unavailable step {step_id!r}"
                )
            current: Any = step_outputs[step_id]
            for key in suffix[1:].split(".") if suffix else ():
                if not key or key.startswith("_") or not isinstance(current, Mapping):
                    raise ProgramValidationError(
                        f"{path} has an invalid step output reference"
                    )
                if key not in current:
                    raise ProgramValidationError(
                        f"{path} references missing output key {key!r} "
                        f"from step {step_id!r}"
                    )
                current = current[key]
            return _json_copy(current, path)
        if "$ref" in value:
            if set(value) != {"$ref"}:
                raise ProgramValidationError(
                    f"{path} reference objects may only contain $ref"
                )
            reference = _require_text(value["$ref"], f"{path}.$ref")
            prefix = "context.metadata."
            if not reference.startswith(prefix):
                raise ProgramValidationError(
                    f"{path} reference must start with {prefix!r}"
                )
            current: Any = context.metadata
            for key in reference[len(prefix) :].split("."):
                if not key or key.startswith("_") or not isinstance(current, Mapping):
                    raise ProgramValidationError(
                        f"{path} has an invalid metadata reference"
                    )
                if key not in current:
                    raise ProgramValidationError(
                        f"{path} references missing metadata key {key!r}"
                    )
                current = current[key]
            return _json_copy(current, path)
        return {
            str(key): _resolve_input_refs(item, context, f"{path}.{key}", step_outputs)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _resolve_input_refs(item, context, f"{path}[{index}]", step_outputs)
            for index, item in enumerate(value)
        ]
    return value


def _validate_condition(value: Any, path: str) -> dict[str, Any] | None:
    """Validate the only supported branch predicate: metadata equality."""

    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {"ref", "equals"}:
        raise ProgramValidationError(
            f"{path} must contain exactly ref and equals; expressions are not allowed"
        )
    reference = _require_text(value["ref"], f"{path}.ref")
    if not reference.startswith("context.metadata."):
        raise ProgramValidationError(f"{path}.ref must start with 'context.metadata.'")
    copied = _json_copy(dict(value), path)
    _reject_executable_fields(copied, path)
    return copied


def _validate_step_refs(value: Any, available_steps: set[str], path: str) -> None:
    """Reject forward references before a program can run."""

    if isinstance(value, Mapping):
        if "$step" in value:
            if set(value) != {"$step"}:
                raise ProgramValidationError(
                    f"{path} step objects may only contain $step"
                )
            reference = _require_text(value["$step"], f"{path}.$step")
            step_id, marker, suffix = reference.partition(".outputs")
            if not marker or not step_id or (suffix and not suffix.startswith(".")):
                raise ProgramValidationError(
                    f"{path} step reference must use '<step_id>.outputs[.<key>]'"
                )
            if step_id not in available_steps:
                raise ProgramValidationError(
                    f"{path} references a step that is not earlier "
                    f"in the program: {step_id!r}"
                )
            if suffix and any(
                not key or key.startswith("_") for key in suffix[1:].split(".")
            ):
                raise ProgramValidationError(
                    f"{path} has an invalid step output reference"
                )
            return
        for key, item in value.items():
            _validate_step_refs(item, available_steps, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_step_refs(item, available_steps, f"{path}[{index}]")


def _condition_matches(
    condition: Mapping[str, Any] | None, context: ExecutionContext, path: str
) -> bool:
    if condition is None:
        return True
    actual = _resolve_input_refs({"$ref": condition["ref"]}, context, f"{path}.ref")
    return actual == condition["equals"]


def _retryable_failure(contract: SkillContract, result: ProgramRunResult) -> bool:
    """Use catalog retry metadata for real runtime results.

    Test and custom runners that do not expose a runtime error code retain the
    original bounded-retry behavior.  A real ``SkillExecutionResult`` fails
    closed when its error code is absent from the contract.
    """

    if result.success:
        return False
    if not isinstance(result, SkillExecutionResult):
        return True
    if not result.error_code:
        return False
    for item in contract.failure_codes:
        if isinstance(item, Mapping) and item.get("code") == result.error_code:
            return bool(item.get("retryable", False))
    return False


@dataclass(frozen=True, slots=True)
class ProgramStep:
    """One bounded call to one catalog-defined atomic skill."""

    step_id: str
    skill: str
    inputs: Mapping[str, JsonValue]
    version_constraint: str = "*"
    max_attempts: int = 1
    when: Mapping[str, JsonValue] | None = None

    def __post_init__(self) -> None:
        _require_text(self.step_id, "step_id")
        _require_text(self.skill, "skill")
        if not isinstance(self.inputs, Mapping):
            raise ProgramValidationError("inputs must be a mapping")
        if (
            not isinstance(self.version_constraint, str)
            or not self.version_constraint.strip()
        ):
            raise ProgramValidationError("version_constraint must be non-empty")
        if (
            not isinstance(self.max_attempts, int)
            or isinstance(self.max_attempts, bool)
            or not 1 <= self.max_attempts <= 3
        ):
            raise ProgramValidationError("max_attempts must be an integer in [1, 3]")
        copied = _json_copy(dict(self.inputs), f"step[{self.step_id}].inputs")
        _reject_executable_fields(copied, f"step[{self.step_id}].inputs")
        object.__setattr__(self, "inputs", copied)
        object.__setattr__(
            self,
            "when",
            _validate_condition(self.when, f"step[{self.step_id}].when"),
        )

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ProgramStep:
        if not isinstance(value, Mapping):
            raise ProgramValidationError("each program step must be a mapping")
        allowed = {
            "step_id",
            "skill",
            "inputs",
            "version_constraint",
            "max_attempts",
            "when",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ProgramValidationError(f"unknown step fields: {unknown}")
        return cls(**dict(value))

    def to_dict(self) -> dict[str, Any]:
        result = {
            "step_id": self.step_id,
            "skill": self.skill,
            "inputs": deepcopy(dict(self.inputs)),
            "version_constraint": self.version_constraint,
            "max_attempts": self.max_attempts,
        }
        if self.when is not None:
            result["when"] = deepcopy(dict(self.when))
        return result


@dataclass(frozen=True, slots=True)
class AtomicProgram:
    """A finite, deterministic sequence of atomic skill calls."""

    program_id: str
    steps: tuple[ProgramStep, ...]
    max_steps: int = 32
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_text(self.program_id, "program_id")
        if not isinstance(self.steps, tuple) or not self.steps:
            raise ProgramValidationError("steps must be a non-empty tuple")
        if len({step.step_id for step in self.steps}) != len(self.steps):
            raise ProgramValidationError("step_id values must be unique")
        if (
            not isinstance(self.max_steps, int)
            or isinstance(self.max_steps, bool)
            or not 1 <= self.max_steps <= 32
        ):
            raise ProgramValidationError("max_steps must be an integer in [1, 32]")
        if len(self.steps) > self.max_steps:
            raise ProgramValidationError("program contains more steps than max_steps")
        copied = _json_copy(dict(self.metadata), "program.metadata")
        _reject_executable_fields(copied, "program.metadata")
        object.__setattr__(self, "metadata", copied)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> AtomicProgram:
        if not isinstance(value, Mapping):
            raise ProgramValidationError("program must be a mapping")
        allowed = {"program_id", "steps", "max_steps", "metadata"}
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ProgramValidationError(f"unknown program fields: {unknown}")
        raw_steps = value.get("steps")
        if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, (str, bytes)):
            raise ProgramValidationError("steps must be a list")
        return cls(
            program_id=value.get("program_id"),
            steps=tuple(ProgramStep.from_dict(item) for item in raw_steps),
            max_steps=value.get("max_steps", 32),
            metadata=value.get("metadata", {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "program_id": self.program_id,
            "steps": [step.to_dict() for step in self.steps],
            "max_steps": self.max_steps,
            "metadata": deepcopy(dict(self.metadata)),
        }


@dataclass(frozen=True, slots=True)
class CompiledProgram:
    """A catalog-resolved program that is ready for a runner."""

    program: AtomicProgram
    contracts: tuple[SkillContract, ...]


@runtime_checkable
class ProgramRunner(Protocol):
    def run(
        self,
        skill: str,
        inputs: Mapping[str, JsonValue],
        *,
        version_constraint: str,
        context: ExecutionContext,
    ) -> ProgramRunResult: ...


class SkillRuntimeProgramRunner:
    """Bridge a typed program to the existing SkillRuntime."""

    def __init__(
        self,
        runtime: SkillRuntime,
        *,
        environment_by_skill: Mapping[str, str],
        verifier_by_skill: Mapping[str, str] | None = None,
        guard_by_skill: Mapping[str, str] | None = None,
    ) -> None:
        self.runtime = runtime
        self.environment_by_skill = dict(environment_by_skill)
        self.verifier_by_skill = dict(verifier_by_skill or {})
        self.guard_by_skill = dict(guard_by_skill or {})

    def run(
        self,
        skill: str,
        inputs: Mapping[str, JsonValue],
        *,
        version_constraint: str,
        context: ExecutionContext,
    ) -> SkillExecutionResult:
        try:
            environment_key = self.environment_by_skill[skill]
        except KeyError as exc:
            raise ProgramValidationError(
                f"no environment route configured for {skill!r}"
            ) from exc
        return self.runtime.execute(
            skill,
            inputs,
            environment_key=environment_key,
            context=context,
            version_constraint=version_constraint,
            verifier_key=self.verifier_by_skill.get(skill),
            guard_key=self.guard_by_skill.get(skill, "default"),
        )


@dataclass(frozen=True, slots=True)
class ReplayRunResult:
    """A deliberately lightweight result reconstructed from one JSONL record."""

    status: str
    record: Mapping[str, Any]
    error_message: str | None = None

    @property
    def success(self) -> bool:
        return self.status == "succeeded"

    def to_dict(self) -> dict[str, Any]:
        return {**deepcopy(dict(self.record)), "replayed": True}


class JsonlReplayProgramRunner:
    """Replay recorded skill outcomes without contacting an environment."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        if not self.path.is_file():
            raise FileNotFoundError(f"replay JSONL does not exist: {self.path}")
        self._records: list[dict[str, Any]] = []
        for line_number, line in enumerate(
            self.path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ProgramValidationError(
                    f"invalid replay JSON at line {line_number}: {exc}"
                ) from exc
            if not isinstance(value, Mapping):
                raise ProgramValidationError(
                    f"replay line {line_number} must be a mapping"
                )
            record = deepcopy(dict(value))
            skill_ref = record.get("skill_ref") or record.get("skill")
            status = record.get("status")
            if not isinstance(skill_ref, str) or not skill_ref.strip():
                raise ProgramValidationError(
                    f"replay line {line_number} has no skill_ref"
                )
            if not isinstance(status, str) or not status.strip():
                raise ProgramValidationError(f"replay line {line_number} has no status")
            record["skill_ref"] = skill_ref.strip()
            record["status"] = status.strip()
            self._records.append(record)
        self._cursor = 0

    @property
    def remaining(self) -> int:
        return len(self._records) - self._cursor

    def run(
        self,
        skill: str,
        inputs: Mapping[str, JsonValue],
        *,
        version_constraint: str,
        context: ExecutionContext,
    ) -> ProgramRunResult:
        del inputs, context
        if self._cursor >= len(self._records):
            raise ProgramValidationError(
                f"replay exhausted before skill {skill!r} was executed"
            )
        record = self._records[self._cursor]
        self._cursor += 1
        recorded_ref = str(record["skill_ref"])
        recorded_skill, separator, recorded_version = recorded_ref.rpartition("@")
        if not separator or not recorded_skill or not recorded_version:
            raise ProgramValidationError(
                f"replay skill_ref must include a semantic version: {recorded_ref!r}"
            )
        if recorded_skill != skill:
            raise ProgramValidationError(
                f"replay skill mismatch: expected {skill!r}, "
                f"got {record['skill_ref']!r}"
            )
        try:
            parsed_version = SemanticVersion.parse(recorded_version)
            constraint = VersionConstraint(version_constraint)
        except (TypeError, ValueError) as exc:
            raise ProgramValidationError(
                f"invalid replay version {recorded_ref!r}: {exc}"
            ) from exc
        if not constraint.matches(parsed_version):
            raise ProgramValidationError(
                f"replay version mismatch: {recorded_ref!r} does not satisfy "
                f"{version_constraint!r}"
            )
        return ReplayRunResult(
            status=str(record["status"]),
            record=record,
            error_message=(
                str(record["error_message"])
                if record.get("error_message") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class ProgramStepResult:
    step_id: str
    skill: str
    attempts: int
    result: ProgramRunResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "skill": self.skill,
            "attempts": self.attempts,
            "result": self.result.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ProgramExecutionResult:
    program_id: str
    status: str
    step_results: tuple[ProgramStepResult, ...]
    failed_step_id: str | None = None
    error_message: str | None = None
    skipped_step_ids: tuple[str, ...] = ()
    wall_duration_s: float | None = None
    simulation_duration_s: float | None = None

    @property
    def success(self) -> bool:
        return self.status == "succeeded"

    def to_dict(self) -> dict[str, Any]:
        return {
            "program_id": self.program_id,
            "status": self.status,
            "success": self.success,
            "steps": [item.to_dict() for item in self.step_results],
            "skipped_step_ids": list(self.skipped_step_ids),
            "failed_step_id": self.failed_step_id,
            "error_message": self.error_message,
            "wall_duration_s": self.wall_duration_s,
            "simulation_duration_s": self.simulation_duration_s,
            "simulation_time_scope": "sum_all_executed_atomic_attempts",
        }


class AtomicProgramExecutor:
    """Compile and execute finite atomic programs with no implicit planning."""

    def __init__(self, registry: SkillRegistry, runner: ProgramRunner):
        if not isinstance(runner, ProgramRunner):
            raise TypeError("runner must implement ProgramRunner.run")
        self.registry = registry
        self.runner = runner

    def compile(self, program: AtomicProgram) -> CompiledProgram:
        if not isinstance(program, AtomicProgram):
            raise TypeError("program must be an AtomicProgram")
        contracts: list[SkillContract] = []
        available_steps: set[str] = set()
        for step in program.steps:
            _validate_step_refs(
                step.inputs, available_steps, f"step[{step.step_id}].inputs"
            )
            try:
                contract = self.registry.resolve(step.skill, step.version_constraint)
            except (KeyError, ValueError) as exc:
                raise ProgramValidationError(
                    f"step {step.step_id!r} references unknown skill {step.skill!r}"
                ) from exc
            if (
                contract.kind is not SkillKind.ATOMIC_EXECUTION
                and contract.kind is not SkillKind.ATOMIC_PERCEPTION
            ):
                raise ProgramValidationError(
                    f"step {step.step_id!r} must reference an atomic skill, "
                    f"got {contract.kind.value}"
                )
            if not _contains_input_ref(step.inputs):
                try:
                    contract.validate_inputs(step.inputs)
                except (TypeError, ValueError) as exc:
                    raise ProgramValidationError(
                        f"step {step.step_id!r} has invalid inputs: {exc}"
                    ) from exc
            else:
                required = contract.input_schema.get("required", ())
                missing = sorted(set(required) - set(step.inputs))
                if missing:
                    raise ProgramValidationError(
                        f"step {step.step_id!r} is missing required "
                        f"input keys: {missing}"
                    )
            contracts.append(contract)
            available_steps.add(step.step_id)
        return CompiledProgram(program=program, contracts=tuple(contracts))

    def execute(
        self,
        program: AtomicProgram,
        *,
        context: ExecutionContext | None = None,
    ) -> ProgramExecutionResult:
        started = time.monotonic()
        compiled = self.compile(program)
        context = context or ExecutionContext()
        records: list[ProgramStepResult] = []
        skipped_step_ids: list[str] = []
        step_outputs: dict[str, Mapping[str, Any]] = {}
        simulation_total = 0.0
        simulation_complete = True
        for contract, step in zip(
            compiled.contracts, compiled.program.steps, strict=True
        ):
            if not _condition_matches(step.when, context, f"step[{step.step_id}].when"):
                skipped_step_ids.append(step.step_id)
                continue
            resolved_inputs = _resolve_input_refs(
                step.inputs, context, f"step[{step.step_id}].inputs", step_outputs
            )
            try:
                contract.validate_inputs(resolved_inputs)
            except (TypeError, ValueError) as exc:
                raise ProgramValidationError(
                    f"step {step.step_id!r} has invalid resolved inputs: {exc}"
                ) from exc
            last_result: ProgramRunResult | None = None
            attempts = 0
            while attempts < step.max_attempts:
                attempts += 1
                last_result = self.runner.run(
                    step.skill,
                    resolved_inputs,
                    version_constraint=step.version_constraint,
                    context=context,
                )
                simulation = getattr(last_result, "simulation_duration_s", None)
                if simulation is None:
                    simulation_complete = False
                else:
                    simulation_total += simulation
                if last_result.success or not _retryable_failure(contract, last_result):
                    break
            assert last_result is not None
            records.append(
                ProgramStepResult(step.step_id, step.skill, attempts, last_result)
            )
            if not last_result.success:
                return ProgramExecutionResult(
                    program_id=program.program_id,
                    status="failed",
                    step_results=tuple(records),
                    skipped_step_ids=tuple(skipped_step_ids),
                    failed_step_id=step.step_id,
                    error_message=last_result.error_message,
                    wall_duration_s=time.monotonic() - started,
                    simulation_duration_s=simulation_total
                    if simulation_complete
                    else None,
                )
            outputs = last_result.to_dict().get("outputs", {})
            if not isinstance(outputs, Mapping):
                raise ProgramValidationError(
                    f"step {step.step_id!r} result outputs must be a mapping"
                )
            step_outputs[step.step_id] = _json_copy(
                dict(outputs), f"step[{step.step_id}].outputs"
            )
        if skipped_step_ids and not records:
            return ProgramExecutionResult(
                program_id=program.program_id,
                status="skipped",
                step_results=(),
                skipped_step_ids=tuple(skipped_step_ids),
                error_message="all program steps were skipped by conditions",
                wall_duration_s=time.monotonic() - started,
            )
        return ProgramExecutionResult(
            program_id=program.program_id,
            status="succeeded",
            step_results=tuple(records),
            skipped_step_ids=tuple(skipped_step_ids),
            wall_duration_s=time.monotonic() - started,
            simulation_duration_s=simulation_total
            if simulation_complete and records
            else None,
        )


__all__ = [
    "AtomicProgram",
    "AtomicProgramExecutor",
    "CompiledProgram",
    "ProgramExecutionResult",
    "ProgramRunner",
    "ProgramRunResult",
    "ReplayRunResult",
    "ProgramStep",
    "ProgramStepResult",
    "ProgramValidationError",
    "SkillRuntimeProgramRunner",
    "JsonlReplayProgramRunner",
]
