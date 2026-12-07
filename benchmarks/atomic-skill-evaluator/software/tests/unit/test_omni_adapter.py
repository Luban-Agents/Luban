from __future__ import annotations

import pytest

from omni_atomic_skills.contracts import SkillContract
from omni_atomic_skills.evolution import EvolutionStore, ExecutionOutcome
from omni_atomic_skills.omni_adapter import (
    OmniPredictBackendAdapter,
    OmniSkillBackendAdapter,
    OmniVerifierAdapter,
    evolution_event_from_runtime_result,
)
from omni_atomic_skills.runtime import (
    ExecutionContext,
    ExecutionObservation,
    ExecutionStatus,
    SkillExecutionResult,
    VerificationResult,
    VerificationVerdict,
)


class FakeBackend:
    def __init__(self) -> None:
        self.calls = []
        self.closed = False

    def predict(self, inputs):
        self.calls.append(inputs)
        return {"action": [0.1, 0.2], "success": True}

    def healthcheck(self):
        return {"healthy": True, "name": "fake"}

    def close(self):
        self.closed = True


class AttestingBackend(FakeBackend):
    def predict(self, inputs):
        action = super().predict(inputs)
        return {
            **action,
            "applied_skill_version": inputs.get(
                "candidate_version_id", inputs.get("skill_version")
            ),
        }


class FakePlanner:
    def plan(self, inputs):
        return {"skill": inputs["available_skills"][0]}


class FakeVerifier:
    def verify(self, inputs):
        return {
            "execution_status": inputs.get("execution_status", "completed"),
            "evidence": ["post-state predicate passed"],
        }


class FakeMemory:
    def __init__(self) -> None:
        self.events = []
        self.session_id = None

    def reset(self, session_id):
        self.session_id = session_id

    def update(self, state, event):
        self.events.append((state, event))

    def recall(self, query):
        return {"recent_events": list(self.events), "query": query}


def test_sidecar_predict_requires_caller_owned_execution_id(tmp_path) -> None:
    adapter = OmniSkillBackendAdapter(
        FakeBackend(), store=EvolutionStore(tmp_path / "events.jsonl")
    )

    with pytest.raises(ValueError, match="execution_id is required"):
        adapter.predict({"skill_id": "G03"})


def test_predict_is_pending_and_does_not_claim_backend_success(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "events.jsonl")
    backend = FakeBackend()
    adapter = OmniSkillBackendAdapter(backend, store=store)

    action = adapter.predict(
        {
            "execution_id": "execution-1",
            "session_id": "episode-1",
            "canonical_identity": "task-1/seed-9",
            "skill_id": "B04",
            "skill_version": "1.0.0",
            "observation": {"object": "cup"},
        }
    )

    assert action["success"] is True  # passed through, never trusted as evidence
    assert adapter.pending_prediction("execution-1").status == "pending_unverified"
    assert store.executions() == ()


def test_automatic_version_selection_requires_backend_application_attestation(
    tmp_path,
) -> None:
    backend = FakeBackend()
    adapter = OmniSkillBackendAdapter(
        backend,
        store=EvolutionStore(tmp_path / "events.jsonl"),
        version_resolver=lambda skill_id: "candidate-123",
    )

    with pytest.raises(RuntimeError, match="attest"):
        adapter.predict({"execution_id": "execution-versioned", "skill_id": "G03"})

    assert backend.calls[0]["candidate_version_id"] == "candidate-123"
    assert adapter.pending_execution_ids() == ()


def test_explicit_shadow_candidate_also_requires_application_attestation(
    tmp_path,
) -> None:
    adapter = OmniSkillBackendAdapter(
        FakeBackend(), store=EvolutionStore(tmp_path / "events.jsonl")
    )

    with pytest.raises(RuntimeError, match="attest"):
        adapter.predict(
            {
                "execution_id": "execution-explicit-candidate",
                "skill_id": "G03",
                "candidate_version_id": "candidate-456",
            }
        )

    assert adapter.pending_execution_ids() == ()


def test_candidate_version_can_be_attested_from_audited_backend_telemetry(
    tmp_path,
) -> None:
    backend = FakeBackend()

    def attest(request, action, expected_version):
        assert action["action"] == [0.1, 0.2]
        return {
            "applied_skill_version": expected_version,
            "artifact_ref": f"artifact://{request['skill_id']}/{expected_version}",
            "source": "last_policy_info",
        }

    adapter = OmniSkillBackendAdapter(
        backend,
        store=EvolutionStore(tmp_path / "events.jsonl"),
        version_attestor=attest,
    )

    action = adapter.predict(
        {
            "execution_id": "execution-telemetry-candidate",
            "skill_id": "G03",
            "candidate_version_id": "candidate-789",
        }
    )

    assert "applied_skill_version" not in action
    receipt = adapter.pending_prediction("execution-telemetry-candidate")
    assert receipt.version_attestation["applied_skill_version"] == "candidate-789"
    assert receipt.version_attestation["source"] == "last_policy_info"


def test_attested_automatic_version_is_the_version_recorded_for_evaluation(
    tmp_path,
) -> None:
    backend = AttestingBackend()
    adapter = OmniSkillBackendAdapter(
        backend,
        store=EvolutionStore(tmp_path / "events.jsonl"),
        version_resolver=lambda skill_id: "candidate-123",
        capture_prediction_payloads=True,
    )

    adapter.predict({"execution_id": "execution-attested", "skill_id": "G03"})

    pending = adapter.pending_prediction("execution-attested")
    assert pending.version_id == "candidate-123"
    assert pending.request["skill_version"] == "candidate-123"
    assert pending.action["applied_skill_version"] == "candidate-123"


def test_post_state_and_verifier_result_create_execution_event(tmp_path) -> None:
    store = EvolutionStore(tmp_path / "events.jsonl")
    adapter = OmniSkillBackendAdapter(
        AttestingBackend(), store=store, verifier_independent=True
    )
    adapter.predict(
        {
            "execution_id": "execution-2",
            "episode_id": "episode-2",
            "identity": "task-2/seed-1",
            "skill": "grasp_top",
            "candidate_version_id": "candidate-7",
        }
    )

    event = adapter.record_verification(
        "execution-2",
        post_state={"holding": "cup"},
        environment_result={"last_action_success": True},
        verification={
            "execution_status": "completed",
            "independent": True,
            "evidence": ["cup is inside gripper"],
            "metrics": {"grasp_quality": 0.91},
        },
    )

    assert event.outcome is ExecutionOutcome.SUCCESS
    assert event.verifier_confirmed is True
    assert event.payload["post_state"]["holding"] == "cup"
    assert event.payload["verification"]["execution_status"] == "completed"
    assert (
        event.payload["version_attestation"]["applied_skill_version"] == "candidate-7"
    )
    assert adapter.pending_execution_ids() == ()
    assert store.executions()[0].event_id == event.event_id


def test_unattested_legacy_verifier_cannot_close_execution_as_success(tmp_path) -> None:
    adapter = OmniSkillBackendAdapter(
        FakeBackend(), store=EvolutionStore(tmp_path / "events.jsonl")
    )
    adapter.predict({"execution_id": "execution-unattested", "skill_id": "G03"})

    event = adapter.record_verification(
        "execution-unattested",
        post_state={"holding": "cup"},
        verification={"execution_status": "completed", "independent": True},
    )

    assert event.outcome is ExecutionOutcome.UNVERIFIED
    assert event.verifier_confirmed is False
    assert adapter.pending_execution_ids() == ("execution-unattested",)


def test_action_success_without_terminal_verifier_status_stays_unverified(
    tmp_path,
) -> None:
    store = EvolutionStore(tmp_path / "events.jsonl")
    adapter = OmniSkillBackendAdapter(FakeBackend(), store=store)
    adapter.predict({"execution_id": "execution-3", "skill_id": "A01"})

    event = adapter.record_verification(
        "execution-3",
        post_state={"step": 1},
        verification={"last_action_success": True, "task_progress": 0.5},
    )

    assert event.outcome is ExecutionOutcome.UNVERIFIED
    assert event.verifier_confirmed is False
    assert adapter.pending_execution_ids() == ("execution-3",)
    with pytest.raises(ValueError, match="unverified execution"):
        adapter.evaluation_from_event(
            event,
            candidate_id="candidate",
            arm="candidate",
            split_id="held-out-1",
            evaluation_round=1,
            code_version="code-1",
            config_version="config-1",
            environment_version="environment-1",
            verifier_version="verifier-1",
            protocol_id="protocol-1",
        )


def test_pipeline_environment_deferred_overrides_verifier_failure(tmp_path) -> None:
    adapter = OmniSkillBackendAdapter(
        AttestingBackend(),
        store=EvolutionStore(tmp_path / "events.jsonl"),
        verifier_independent=True,
    )
    adapter.predict({"execution_id": "execution-deferred", "skill_id": "G03"})

    event = adapter.record_pipeline_result(
        "execution-deferred",
        state={},
        pipeline_output={
            "environment_result": {"api_deferred": True, "error_code": "api_deferred"},
            "verification": {"execution_status": "failed", "independent": True},
        },
    )

    assert event.outcome is ExecutionOutcome.DEFERRED
    assert event.verifier_confirmed is False


def test_evaluation_bridge_preserves_version_and_round_metadata(tmp_path) -> None:
    adapter = OmniSkillBackendAdapter(
        AttestingBackend(),
        store=EvolutionStore(tmp_path / "events.jsonl"),
        verifier_independent=True,
    )
    adapter.predict(
        {
            "execution_id": "execution-eval",
            "skill_id": "G03",
            "candidate_version_id": "candidate-7",
        }
    )
    event = adapter.record_verification(
        "execution-eval",
        post_state={"holding": "cup"},
        verification={"execution_status": "completed", "independent": True},
    )

    evaluation = adapter.evaluation_from_event(
        event,
        candidate_id="candidate-7",
        arm="candidate",
        split_id="held-out-round-2",
        evaluation_round=2,
        code_version="code-1",
        config_version="config-candidate-7",
        environment_version="robocasa-1.0.1",
        verifier_version="verifier-2",
        protocol_id="protocol-20260903",
    )

    assert evaluation.skill_id == "G03"
    assert evaluation.version_id == "candidate-7"
    assert evaluation.evaluation_round == 2
    assert evaluation.environment_version == "robocasa-1.0.1"


def test_planner_verifier_and_memory_dictionary_interfaces_are_delegated() -> None:
    memory = FakeMemory()
    adapter = OmniSkillBackendAdapter(
        FakeBackend(), planner=FakePlanner(), verifier=FakeVerifier(), memory=memory
    )

    assert adapter.plan({"available_skills": ["B04"]}) == {"skill": "B04"}
    assert (
        adapter.verify({"execution_status": "completed"})["execution_status"]
        == "completed"
    )
    adapter.reset("session-1")
    adapter.update({"step": 1}, {"event_type": "transition"})
    assert memory.session_id == "session-1"
    assert adapter.recall({"phase": "verify"})["recent_events"]
    assert adapter.healthcheck()["healthy"] is True

    adapter.close()
    assert adapter.skill_backend.closed is True


def _contract() -> SkillContract:
    return SkillContract.from_dict(
        {
            "id": "M01",
            "name": "move_ee_linear",
            "name_zh": "末端直线移动",
            "version": "1.0.0",
            "kind": "atomic_execution",
            "category": "motion_control",
            "subcategory": "cartesian",
            "description": "测试现有Omni接口桥接。",
            "inputs": {"type": "object"},
            "outputs": {"type": "object"},
        }
    )


def test_runtime_backend_and_verifier_bridges_preserve_evidence_boundary() -> None:
    backend = FakeBackend()
    command = OmniPredictBackendAdapter(backend).prepare(
        _contract(), {"target": [0.1, 0.2, 0.3]}, ExecutionContext(episode_id="ep-1")
    )
    assert command.metadata["success_claimed"] is False
    assert backend.calls[0]["skill_id"] == "M01"

    verifier = OmniVerifierAdapter(FakeVerifier(), independent=False)
    verdict = verifier.verify(
        _contract(),
        type("Invocation", (), {"inputs": {"target": [0.1, 0.2, 0.3]}})(),
        ExecutionObservation(environment_executed=True, outputs={}, post_state={}),
        ExecutionContext(episode_id="ep-1"),
    )
    assert verdict.verdict is VerificationVerdict.PASSED
    assert verdict.independent is False


def test_runtime_backend_request_builder_adds_legacy_observation_context() -> None:
    backend = FakeBackend()

    def build_request(contract, inputs, context, payload):
        return {
            **payload,
            "observation": context.metadata["observation"],
            "subtask": context.metadata["subtask"],
        }

    command = OmniPredictBackendAdapter(backend, request_builder=build_request).prepare(
        _contract(),
        {"target": [0.1, 0.2, 0.3]},
        ExecutionContext(
            episode_id="ep-legacy",
            metadata={
                "observation": {"rgb_ref": "frame://17"},
                "subtask": "move to the target",
            },
        ),
    )

    assert command.metadata["success_claimed"] is False
    assert backend.calls[0]["observation"]["rgb_ref"] == "frame://17"
    assert backend.calls[0]["subtask"] == "move to the target"
    assert backend.calls[0]["skill_id"] == "M01"
    assert backend.calls[0]["skill_version"] == "1.0.0"


def test_runtime_verifier_request_builder_adds_legacy_task_context() -> None:
    class RecordingVerifier(FakeVerifier):
        def __init__(self):
            self.calls = []

        def verify(self, inputs):
            self.calls.append(inputs)
            return super().verify(inputs)

    verifier = RecordingVerifier()

    def build_request(contract, invocation, observation, context, payload):
        return {
            **payload,
            "task": context.metadata["task"],
            "pre_action_observation": context.metadata["pre_action_observation"],
            "active_execution": {"invocation_id": context.metadata["invocation_id"]},
        }

    verdict = OmniVerifierAdapter(
        verifier,
        independent=True,
        request_builder=build_request,
    ).verify(
        _contract(),
        type("Invocation", (), {"inputs": {"target": [0.1, 0.2, 0.3]}})(),
        ExecutionObservation(
            environment_executed=True,
            outputs={},
            post_state={"ee_pose": [0.1, 0.2, 0.3]},
        ),
        ExecutionContext(
            episode_id="ep-verify",
            metadata={
                "task": "move to the target",
                "pre_action_observation": {"ee_pose": [0.0, 0.0, 0.0]},
                "invocation_id": "invocation-legacy",
            },
        ),
    )

    assert verdict.verdict is VerificationVerdict.PASSED
    assert verdict.independent is True
    assert verifier.calls[0]["task"] == "move to the target"
    assert verifier.calls[0]["active_execution"]["invocation_id"] == "invocation-legacy"
    assert verifier.calls[0]["skill_id"] == "M01"
    assert verifier.calls[0]["skill_version"] == "1.0.0"


def test_runtime_result_bridge_keeps_deferred_out_of_skill_failures() -> None:
    result = SkillExecutionResult(
        invocation_id="invocation-1",
        skill_ref=_contract().ref,
        status=ExecutionStatus.DEFERRED,
        started_at="2026-09-03T00:00:00Z",
        finished_at="2026-09-03T00:00:01Z",
        duration_s=1.0,
        outputs={},
        observation=ExecutionObservation(
            environment_executed=False,
            error_code="api_deferred",
            deferred=True,
        ),
        verification=VerificationResult(
            VerificationVerdict.NOT_RUN, "upstream deferred", "none", False
        ),
        events=(),
        error_code="api_deferred",
        error_message="upstream deferred",
    )

    event = evolution_event_from_runtime_result(
        result, identity="task/episode-1/seed-7", episode_id="episode-1"
    )

    assert event.outcome is ExecutionOutcome.DEFERRED
    assert event.verifier_confirmed is False


def test_untrusted_runtime_failure_does_not_become_evolution_evidence() -> None:
    result = SkillExecutionResult(
        invocation_id="invocation-untrusted-failure",
        skill_ref=_contract().ref,
        status=ExecutionStatus.FAILED,
        started_at="2026-09-03T00:00:00Z",
        finished_at="2026-09-03T00:00:01Z",
        duration_s=1.0,
        outputs={},
        observation=ExecutionObservation(environment_executed=True, outputs={}),
        verification=VerificationResult(
            VerificationVerdict.FAILED,
            "generator-local predicate failed",
            "generator_attestation",
            False,
        ),
        events=(),
        error_code="verification_failed",
        error_message="generator-local predicate failed",
    )

    event = evolution_event_from_runtime_result(
        result, identity="task/episode-untrusted/seed-7", episode_id="episode-untrusted"
    )

    assert event.outcome is ExecutionOutcome.UNVERIFIED
    assert event.verifier_confirmed is False


def test_runtime_result_bridge_preserves_infrastructure_classification() -> None:
    result = SkillExecutionResult(
        invocation_id="invocation-infra",
        skill_ref=_contract().ref,
        status=ExecutionStatus.INFRASTRUCTURE_ERROR,
        started_at="2026-09-03T00:00:00Z",
        finished_at="2026-09-03T00:00:01Z",
        duration_s=1.0,
        outputs={},
        observation=ExecutionObservation(
            environment_executed=False,
            error_code="transport_error",
            infrastructure_error=True,
        ),
        verification=VerificationResult(
            VerificationVerdict.NOT_RUN, "transport failed", "none", False
        ),
        events=(),
        error_code="transport_error",
        error_message="transport failed",
    )

    event = evolution_event_from_runtime_result(
        result, identity="task/episode-2/seed-7", episode_id="episode-2"
    )

    assert event.outcome is ExecutionOutcome.INFRASTRUCTURE_ERROR
    assert event.verifier_confirmed is False
