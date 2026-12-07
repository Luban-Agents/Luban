from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from omni_atomic_skills.contracts import SkillContract
from omni_atomic_skills.evolution import (
    CandidateArtifact,
    CandidateState,
    CandidateVersion,
    EvaluationRecord,
    EvolutionController,
    EvolutionStore,
    ExecutionEvent,
    ExperienceCapsule,
    PromotionPolicy,
    aggregate_paired_evaluations,
)


def _bootstrap_candidate(
    store: EvolutionStore, *, skill_id: str = "B04", min_distinct_rounds: int = 1
) -> tuple[EvolutionController, CandidateVersion]:
    event = ExecutionEvent(
        episode_id="episode-0",
        identity="task-0/seed-0",
        skill_id=skill_id,
        version_id="1.0.0",
        outcome="failure",
        evidence=("object slipped",),
        verifier_confirmed=True,
        payload={"trace": {"step": 3}},
    )
    store.append_execution(event)
    capsule = ExperienceCapsule(
        skill_id=skill_id,
        summary="Repeated slip after closure",
        source_event_ids=(event.event_id,),
        diagnosis={"root_cause": "closure speed"},
        proposed_change={"gripper_close_speed": 0.5},
    )
    store.append_capsule(capsule)
    controller = EvolutionController(
        store,
        PromotionPolicy(
            min_paired_samples=3,
            min_distinct_rounds=min_distinct_rounds,
            min_candidate_success_rate=0.5,
            min_success_rate_delta=0.0,
            max_regression_rate=0.34,
        ),
    )
    candidate = controller.propose_candidate(
        skill_id=skill_id,
        parent_version_id="1.0.0",
        proposal={"config_delta": {"gripper_close_speed": 0.5}},
        source_capsule_ids=(capsule.capsule_id,),
        generation_split_ids=("generation",),
        artifact_ref=f"fixture://{skill_id}/candidate",
        artifact_builder_id="fixture-importer-1",
    )
    return controller, candidate


def _evaluation(
    candidate_id: str,
    identity: str,
    arm: str,
    succeeded: bool,
    *,
    skill_id: str = "B04",
    version_id: str | None = None,
    **kwargs,
) -> EvaluationRecord:
    return EvaluationRecord(
        candidate_id=candidate_id,
        identity=identity,
        arm=arm,
        outcome="success" if succeeded else "failure",
        episode_id=f"{identity}-{arm}",
        skill_id=skill_id,
        version_id=version_id or (candidate_id if arm == "candidate" else "1.0.0"),
        code_version=kwargs.pop("code_version", "code-1"),
        config_version=kwargs.pop(
            "config_version",
            "config-candidate" if arm == "candidate" else "config-baseline",
        ),
        environment_version=kwargs.pop("environment_version", "robocasa-1.0.1"),
        verifier_version=kwargs.pop("verifier_version", "verifier-1"),
        protocol_id=kwargs.pop("protocol_id", "protocol-1"),
        metrics={"score": 1.0 if succeeded else 0.0},
        **kwargs,
    )


def test_evidence_records_are_deeply_immutable() -> None:
    source_payload = {"trace": {"steps": [1, 2]}}
    event = ExecutionEvent(
        episode_id="episode",
        identity="identity",
        skill_id="A01",
        version_id="1.0.0",
        outcome="unverified",
        payload=source_payload,
    )
    source_payload["trace"]["steps"].append(3)

    assert event.payload["trace"]["steps"] == (1, 2)
    with pytest.raises(TypeError):
        event.payload["new"] = True
    with pytest.raises(FrozenInstanceError):
        event.outcome = "success"


def test_state_machine_rejects_skipping_shadow() -> None:
    candidate = CandidateVersion(
        skill_id="B04",
        parent_version_id="1.0.0",
        proposal={"config_delta": {}},
        source_capsule_ids=("capsule-1",),
    )
    with pytest.raises(ValueError, match="candidate -> promoted"):
        candidate.transition(CandidateState.PROMOTED)


def test_shadow_requires_a_builder_attested_candidate_artifact(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, first = _bootstrap_candidate(store)
    capsule_id = store.capsules()[0].capsule_id
    candidate = controller.propose_candidate(
        skill_id=first.skill_id,
        parent_version_id=first.parent_version_id,
        proposal={"config_delta": {"gripper_close_speed": 0.4}},
        source_capsule_ids=(capsule_id,),
    )

    with pytest.raises(ValueError, match="materialized artifact"):
        controller.start_shadow(candidate.candidate_id)

    class Builder:
        def build(self, item):
            return CandidateArtifact(
                candidate_id=item.candidate_id,
                skill_id=item.skill_id,
                parent_version_id=item.parent_version_id,
                artifact_ref=f"artifact://{item.candidate_id}/config.json",
                builder_id="fixture-builder-1",
                metadata={"format": "config_delta"},
            )

    materialized = controller.materialize_candidate(candidate.candidate_id, Builder())

    assert materialized.revision == candidate.revision + 1
    assert (
        materialized.artifact_ref == f"artifact://{candidate.candidate_id}/config.json"
    )
    assert store.get_candidate(candidate.candidate_id) == materialized
    assert (
        controller.start_shadow(candidate.candidate_id).state is CandidateState.SHADOW
    )


def test_contract_policy_rejects_unlisted_candidate_parameters(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    _, first = _bootstrap_candidate(store)
    contract = SkillContract.from_dict(
        {
            "id": "B04",
            "name": "test_skill",
            "name_zh": "测试技能",
            "version": "1.0.0",
            "kind": "atomic_execution",
            "category": "test",
            "subcategory": "test",
            "description": "用于验证候选参数边界。",
            "inputs": {"type": "object"},
            "outputs": {"type": "object"},
            "evolution_policy": {
                "mode": "offline_candidate_only",
                "online_mutation_allowed": False,
                "adaptable_parameters": ["gripper_close_speed"],
            },
        }
    )
    controller = EvolutionController(store, contract_resolver=lambda _: contract)
    capsule_id = store.capsules()[0].capsule_id

    with pytest.raises(ValueError, match="not allowed"):
        controller.propose_candidate(
            skill_id=first.skill_id,
            parent_version_id=first.parent_version_id,
            proposal={"config_delta": {"verifier_threshold": 0.1}},
            source_capsule_ids=(capsule_id,),
        )

    with pytest.raises(ValueError, match="unsupported candidate proposal fields"):
        controller.propose_candidate(
            skill_id=first.skill_id,
            parent_version_id=first.parent_version_id,
            proposal={"input_schema": {"type": "object"}},
            source_capsule_ids=(capsule_id,),
        )


def test_exact_identity_pairing_excludes_deferred_and_reports_regression() -> None:
    candidate_id = "candidate-1"
    records = [
        _evaluation(candidate_id, "id-1", "baseline", True),
        _evaluation(candidate_id, "id-1", "candidate", False),
        _evaluation(candidate_id, "id-2", "baseline", False),
        _evaluation(candidate_id, "id-2", "candidate", True),
        EvaluationRecord(
            candidate_id=candidate_id,
            identity="id-3",
            arm="baseline",
            outcome="success",
            episode_id="base-3",
            skill_id="B04",
            version_id="1.0.0",
            code_version="code-1",
            config_version="config-baseline",
            environment_version="robocasa-1.0.1",
            verifier_version="verifier-1",
            protocol_id="protocol-1",
        ),
        EvaluationRecord(
            candidate_id=candidate_id,
            identity="id-3",
            arm="candidate",
            outcome="deferred",
            episode_id="candidate-3",
            skill_id="B04",
            version_id=candidate_id,
            code_version="code-1",
            config_version="config-candidate",
            environment_version="robocasa-1.0.1",
            verifier_version="verifier-1",
            protocol_id="protocol-1",
        ),
        EvaluationRecord(
            candidate_id=candidate_id,
            identity="id-4",
            arm="baseline",
            outcome="success",
            episode_id="base-4",
            skill_id="B04",
            version_id="1.0.0",
            code_version="code-1",
            config_version="config-baseline",
            environment_version="robocasa-1.0.1",
            verifier_version="verifier-1",
            protocol_id="protocol-1",
        ),
        EvaluationRecord(
            candidate_id=candidate_id,
            identity="id-4",
            arm="candidate",
            outcome="invalid",
            episode_id="candidate-4",
            skill_id="B04",
            version_id=candidate_id,
            code_version="code-1",
            config_version="config-candidate",
            environment_version="robocasa-1.0.1",
            verifier_version="verifier-1",
            protocol_id="protocol-1",
        ),
    ]

    summary = aggregate_paired_evaluations(candidate_id, records)

    assert summary.paired_count == 2
    assert summary.improvements == 1
    assert summary.regressions == 1
    assert summary.unpaired_identities == ("id-3", "id-4")


def test_proposal_only_promotion_then_manual_promotion_and_rollback(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store)
    shadow = controller.start_shadow(candidate.candidate_id)
    assert shadow.state is CandidateState.SHADOW

    outcomes = [(False, True), (True, True), (True, True)]
    for index, (baseline, proposed) in enumerate(outcomes):
        identity = f"task-{index}/seed-7"
        controller.record_evaluation(
            _evaluation(candidate.candidate_id, identity, "baseline", baseline)
        )
        controller.record_evaluation(
            _evaluation(candidate.candidate_id, identity, "candidate", proposed)
        )

    decision = controller.assess(candidate.candidate_id)
    assert decision.action == "promotion_proposed"
    assert decision.eligible is True
    assert store.get_candidate(candidate.candidate_id).state is CandidateState.VALIDATED
    assert store.active_version("B04") is None

    manual = controller.promote(candidate.candidate_id, approved_by="experiment-owner")
    assert manual.automated is False
    assert store.get_candidate(candidate.candidate_id).state is CandidateState.PROMOTED
    assert store.active_version("B04") == candidate.candidate_id

    retired = controller.rollback(candidate.candidate_id, reason="held-out regression")
    assert retired.state is CandidateState.RETIRED
    assert store.active_version("B04") == "1.0.0"

    reloaded = EvolutionStore(store.path)
    assert (
        reloaded.get_candidate(candidate.candidate_id).state is CandidateState.RETIRED
    )
    assert len(reloaded.candidate_artifacts(candidate.candidate_id)) == 1
    assert len(reloaded.decisions(candidate.candidate_id)) == 2


def test_safety_gate_quarantines_candidate_before_sample_threshold(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store, skill_id="C01")
    controller.start_shadow(candidate.candidate_id)
    controller.record_evaluation(
        _evaluation(
            candidate.candidate_id, "identity", "baseline", True, skill_id="C01"
        )
    )
    controller.record_evaluation(
        _evaluation(
            candidate.candidate_id,
            "identity",
            "candidate",
            True,
            skill_id="C01",
            safety_violations=("force_limit_exceeded",),
        )
    )

    decision = controller.assess(candidate.candidate_id)

    assert decision.action == "quarantine"
    assert "safety_violation_limit_exceeded" in decision.reason_codes
    assert (
        store.get_candidate(candidate.candidate_id).state is CandidateState.QUARANTINED
    )


def test_duplicate_identity_arm_is_rejected(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store)
    controller.start_shadow(candidate.candidate_id)
    record = _evaluation(candidate.candidate_id, "same", "baseline", True)
    controller.record_evaluation(record)
    with pytest.raises(ValueError, match="duplicate evaluation arm"):
        controller.record_evaluation(
            _evaluation(candidate.candidate_id, "same", "baseline", False)
        )


def test_candidate_arm_must_record_the_actual_candidate_version(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store)
    controller.start_shadow(candidate.candidate_id)

    with pytest.raises(ValueError, match="candidate evaluation must execute version"):
        controller.record_evaluation(
            _evaluation(
                candidate.candidate_id,
                "identity",
                "candidate",
                True,
                version_id="1.0.0",
            )
        )


def test_paired_arms_must_share_environment_verifier_and_protocol(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store)
    controller.start_shadow(candidate.candidate_id)
    controller.record_evaluation(
        _evaluation(candidate.candidate_id, "same", "baseline", True)
    )

    with pytest.raises(ValueError, match="environment_version"):
        controller.record_evaluation(
            _evaluation(
                candidate.candidate_id,
                "same",
                "candidate",
                True,
                environment_version="different-environment",
            )
        )


def test_two_mutually_exclusive_held_out_rounds_are_required(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store, min_distinct_rounds=2)
    controller.policy = PromotionPolicy(
        min_paired_samples=2,
        min_distinct_rounds=2,
        min_candidate_success_rate=0.5,
        min_success_rate_delta=0.0,
        max_regression_rate=0.0,
    )
    controller.start_shadow(candidate.candidate_id)
    for round_number in (1, 2):
        identity = f"held-out-{round_number}"
        for arm in ("baseline", "candidate"):
            controller.record_evaluation(
                _evaluation(
                    candidate.candidate_id,
                    identity,
                    arm,
                    True,
                    split_id=f"held-out-round-{round_number}",
                    evaluation_round=round_number,
                )
            )

    decision = controller.assess(candidate.candidate_id)

    assert decision.eligible is True
    assert decision.summary.distinct_round_count == 2
    assert decision.action == "promotion_proposed"


def test_generation_split_and_cross_round_identity_reuse_are_rejected(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, candidate = _bootstrap_candidate(store)
    controller.start_shadow(candidate.candidate_id)
    with pytest.raises(ValueError, match="used to generate"):
        controller.record_evaluation(
            _evaluation(
                candidate.candidate_id,
                "generated-example",
                "baseline",
                True,
                split_id="generation",
            )
        )

    controller.record_evaluation(
        _evaluation(
            candidate.candidate_id,
            "identity-reused",
            "baseline",
            True,
            split_id="held-out-round-1",
            evaluation_round=1,
        )
    )
    with pytest.raises(ValueError, match="cannot be reused across rounds"):
        controller.record_evaluation(
            _evaluation(
                candidate.candidate_id,
                "identity-reused",
                "candidate",
                True,
                split_id="held-out-round-2",
                evaluation_round=2,
            )
        )


def test_capsule_rejects_infrastructure_only_or_wrong_skill_evidence(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller = EvolutionController(store)
    deferred = ExecutionEvent(
        episode_id="episode-deferred",
        identity="task/seed-1",
        skill_id="P01",
        version_id="1.0.0",
        outcome="deferred",
        failure_code="api_deferred",
    )
    store.append_execution(deferred)

    with pytest.raises(ValueError, match="independently verified"):
        controller.create_capsule(
            skill_id="P01",
            summary="upstream service was unavailable",
            source_event_ids=(deferred.event_id,),
        )
    with pytest.raises(ValueError, match="different skill"):
        controller.create_capsule(
            skill_id="M01",
            summary="incorrectly attributed event",
            source_event_ids=(deferred.event_id,),
        )


def test_stale_candidate_cannot_overwrite_newer_active_version(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "evolution.jsonl")
    controller, first = _bootstrap_candidate(store, min_distinct_rounds=1)
    capsule_id = store.capsules()[0].capsule_id
    second = controller.propose_candidate(
        skill_id=first.skill_id,
        parent_version_id=first.parent_version_id,
        proposal={"config_delta": {"gripper_close_speed": 0.4}},
        source_capsule_ids=(capsule_id,),
        artifact_ref="fixture://B04/second-candidate",
        artifact_builder_id="fixture-importer-1",
    )
    for candidate in (first, second):
        controller.start_shadow(candidate.candidate_id)
        for index, baseline_success in enumerate((False, True, True)):
            identity = f"{candidate.candidate_id}/task-{index}"
            controller.record_evaluation(
                _evaluation(
                    candidate.candidate_id, identity, "baseline", baseline_success
                )
            )
            controller.record_evaluation(
                _evaluation(candidate.candidate_id, identity, "candidate", True)
            )
        controller.assess(candidate.candidate_id)

    controller.promote(first.candidate_id, approved_by="experiment-owner")
    with pytest.raises(ValueError, match="stale candidate parent"):
        controller.promote(second.candidate_id, approved_by="experiment-owner")
