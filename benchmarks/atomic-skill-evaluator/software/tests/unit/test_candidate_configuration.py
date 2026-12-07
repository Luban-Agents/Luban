import json
from dataclasses import replace
from pathlib import Path

import pytest

from atomic_skill_backends.candidate_config import (
    ExecutorConfigurationBuilder,
    load_skill_configuration,
    validate_config,
)
from omni_atomic_skills import (
    AtomicSkillEvolutionEngine,
    EvolutionController,
    EvolutionStore,
    ExecutionEvent,
)


def success_event(**changes):
    value = ExecutionEvent(
        event_id="measured-success",
        episode_id="episode",
        identity="generation:1",
        skill_id="M03",
        version_id="baseline-v3",
        outcome="success",
        verifier_confirmed=True,
        metrics={"wall_duration_s": 1.2, "position_error_m": 0.003},
        evidence=("measured-result.json",),
    )
    return replace(value, **changes)


def test_success_can_create_real_loadable_nested_configuration(tmp_path, monkeypatch):
    controller = EvolutionController(EvolutionStore(tmp_path / "ledger.jsonl"))
    engine = AtomicSkillEvolutionEngine(controller)
    cycle = engine.learn_from_success(
        success_event(),
        summary="Improve measured position margin",
        objective="quality",
        proposed_change={
            "config_delta": {
                "controller_gains": {"position_feedback": 0.8, "rotation_feedback": 1.0}
            }
        },
    )
    candidate = engine.materialize_and_start_shadow(
        cycle.candidate_id, builder=ExecutorConfigurationBuilder(tmp_path / "artifacts")
    )
    assert Path(candidate.artifact_ref).is_file()
    monkeypatch.setenv("ATOMIC_CANDIDATE_CONFIG", candidate.artifact_ref)
    loaded = load_skill_configuration("M03")
    assert loaded["version_id"] == candidate.candidate_id
    assert loaded["config"]["controller_gains"]["position_feedback"] == 0.8
    assert loaded["sha256"]
    with pytest.raises(FileExistsError):
        ExecutorConfigurationBuilder(tmp_path / "artifacts").build(candidate)


@pytest.mark.parametrize(
    "change", [{"verifier_confirmed": False}, {"outcome": "failure"}, {"metrics": {}}]
)
def test_invalid_success_evidence_cannot_propose_candidate(tmp_path, change):
    engine = AtomicSkillEvolutionEngine(
        EvolutionController(EvolutionStore(tmp_path / "ledger.jsonl"))
    )
    with pytest.raises(ValueError):
        engine.learn_from_success(
            success_event(**change),
            summary="candidate",
            objective="quality",
            proposed_change={
                "config_delta": {
                    "controller_gains": {
                        "position_feedback": 0.8,
                        "rotation_feedback": 1.0,
                    }
                }
            },
        )


@pytest.mark.parametrize(
    "skill,config",
    [
        ("P01", {"score_threshold": 0.0}),
        ("P02", {"box_padding_fraction": 0.5}),
        ("I09", {"pose_controller_gains": {"step_fraction": 2.0}}),
    ],
)
def test_configuration_cannot_relax_requests_or_exceed_bounds(skill, config):
    with pytest.raises(ValueError):
        validate_config(skill, config)


def test_fresh_loader_reads_selected_version_and_keeps_other_skill_baseline(
    tmp_path, monkeypatch
):
    path = tmp_path / "candidate.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "skills": {
                    "I09": {
                        "version_id": "candidate-1",
                        "config": {"pose_controller_gains": {"step_fraction": 0.75}},
                    }
                },
            }
        )
    )
    monkeypatch.setenv("ATOMIC_CANDIDATE_CONFIG", str(path))
    assert (
        load_skill_configuration("I09")["config"]["pose_controller_gains"][
            "step_fraction"
        ]
        == 0.75
    )
    assert load_skill_configuration("P01")["version_id"] == "baseline-v3"
