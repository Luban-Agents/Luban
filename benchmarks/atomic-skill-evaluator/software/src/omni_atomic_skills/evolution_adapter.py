"""Bridge real Code-as-Policy executions into the evolution ledger.

Replay results deliberately stop at the program-control-plane boundary.  Only
``SkillExecutionResult`` objects produced by ``SkillRuntime`` may become
``ExecutionEvent`` evidence for candidate generation or paired evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from .code_policy import ProgramExecutionResult
from .evolution import ExecutionEvent
from .evolution_loop import AtomicSkillEvolutionEngine, EvolutionCycle
from .omni_adapter import evolution_event_from_runtime_result
from .runtime import SkillExecutionResult


class EvolutionAdapterError(ValueError):
    """The program result cannot be promoted to real evolution evidence."""


def program_execution_to_evolution_events(
    result: ProgramExecutionResult,
    *,
    episode_id: str,
    identity: str,
    version_id_by_step: Mapping[str, str] | None = None,
) -> tuple[ExecutionEvent, ...]:
    """Convert a real program execution into per-step evolution events.

    The adapter is intentionally strict: a program containing a replay result
    is rejected as a whole, so a mixed replay/live trace cannot leak into the
    evolution ledger.  Verifier independence and terminal status remain under
    ``evolution_event_from_runtime_result`` and are never inferred here.
    """

    if not isinstance(result, ProgramExecutionResult):
        raise TypeError("result must be a ProgramExecutionResult")
    if not isinstance(episode_id, str) or not episode_id.strip():
        raise EvolutionAdapterError("episode_id must be a non-empty string")
    if not isinstance(identity, str) or not identity.strip():
        raise EvolutionAdapterError("identity must be a non-empty string")
    versions = dict(version_id_by_step or {})
    events = []
    for step in result.step_results:
        runtime_result = step.result
        if not isinstance(runtime_result, SkillExecutionResult):
            raise EvolutionAdapterError(
                "program result contains replay-only or non-runtime output; "
                "replay cannot become evolution evidence"
            )
        event = evolution_event_from_runtime_result(
            runtime_result,
            identity=identity,
            episode_id=episode_id,
            version_id=versions.get(step.step_id),
        )
        events.append(
            replace(
                event,
                payload={
                    **dict(event.payload),
                    "program_id": result.program_id,
                    "program_step_id": step.step_id,
                    "program_attempts": step.attempts,
                },
            )
        )
    return tuple(events)


def learn_from_program_failure(
    engine: AtomicSkillEvolutionEngine,
    result: ProgramExecutionResult,
    *,
    episode_id: str,
    identity: str,
    summary: str,
    proposed_change: Mapping[str, object],
    version_id_by_step: Mapping[str, str] | None = None,
    **failure_kwargs: object,
) -> EvolutionCycle:
    """Create one proposal-first cycle from a verified program failure."""

    if not isinstance(engine, AtomicSkillEvolutionEngine):
        raise TypeError("engine must be an AtomicSkillEvolutionEngine")
    if result.status != "failed":
        raise EvolutionAdapterError(
            "only a failed program can produce an evolution proposal"
        )
    events = program_execution_to_evolution_events(
        result,
        episode_id=episode_id,
        identity=identity,
        version_id_by_step=version_id_by_step,
    )
    for event in events:
        engine.ingest(event)
    failures = [event for event in events if event.outcome.value == "failure"]
    if len(failures) != 1:
        raise EvolutionAdapterError(
            "program failure has no single independently verified failure event"
        )
    return engine.learn_from_failure(
        failures[0],
        summary=summary,
        proposed_change=proposed_change,
        **failure_kwargs,
    )


__all__ = [
    "EvolutionAdapterError",
    "learn_from_program_failure",
    "program_execution_to_evolution_events",
]
