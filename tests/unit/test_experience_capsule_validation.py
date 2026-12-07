from __future__ import annotations

from pathlib import Path

from luban.agent_core.agents.self_evolving import SelfEvolvingAgent
from luban.agent_core.experience_capsules import (
    ExperienceCapsule,
    ExperienceCapsuleStore,
)
from luban.agent_core.memories import InMemoryMemory
from luban.agent_core.planners.base import Planner
from luban.agent_core.verifiers.base import Verifier
from luban.backends.skills.base import SkillBackend

CONTEXT = {
    "code_version": "code-v1",
    "config_version": "config-v1",
    "base_policy": "policy-v1",
    "horizon": 1200,
}


def _store(tmp_path: Path) -> tuple[ExperienceCapsuleStore, str]:
    store = ExperienceCapsuleStore(tmp_path / "capsules.jsonl")
    capsule = ExperienceCapsule.candidate(
        source_identity={
            "task_name": "ScrubCuttingBoard",
            "episode_index": 0,
            "seed": 100,
        },
        **CONTEXT,
        skill_name="verify_grasp",
        skill_type="spatial_reasoning",
        description="Verify the grasp before sweeping.",
        instructions="Lift briefly and require visible separation.",
        failure_signature="skill_gap:grasp",
        responsible_module="planner",
        applicability=("ScrubCuttingBoard", "task:ScrubCuttingBoard"),
        evidence_refs=("trace:source",),
        source_robot_profile="xr1_mobile_manipulator",
        compatible_robot_profiles=("xr1_mobile_manipulator",),
        required_capabilities=("mobile_manipulation",),
        transfer_notes="Re-ground the target robot.",
    )
    store.add_candidate(capsule)
    return store, capsule.capsule_id


class _Planner(Planner):
    def __init__(self) -> None:
        self.inputs: list[dict] = []

    def plan(self, inputs):
        self.inputs.append(inputs)
        return {
            "skill": "Pick_Place",
            "subtask": "pick the object",
            "grounded_arguments": {"object": "object"},
            "expected_outcome": "object held",
        }


class _Verifier(Verifier):
    def verify(self, inputs):
        return {"execution_status": "in_progress"}


class _Backend(SkillBackend):
    def predict(self, inputs):
        return {"action": 0}


def test_validated_capsule_reaches_next_agent_planner(tmp_path: Path) -> None:
    store, capsule_id = _store(tmp_path)
    for index in (1, 2):
        store.record_paired_evaluation(
            capsule_id,
            evaluation_id=f"validation-{index}",
            identity={
                "task_name": "ScrubCuttingBoard",
                "episode_index": index,
                "seed": 100 + index,
            },
            control_success=False,
            treatment_success=True,
            context=CONTEXT,
            evidence_refs=(f"fixture:validation:{index}",),
        )
    assert store.get(capsule_id).state == "validated"

    planner = _Planner()
    agent = SelfEvolvingAgent(
        planner=planner,
        verifier=_Verifier(),
        memory=InMemoryMemory(),
        skill_backend=_Backend(),
        experience_capsule_store=store,
        experience_context={
            "code_version": CONTEXT["code_version"],
            "config_version": CONTEXT["config_version"],
            "base_policy": CONTEXT["base_policy"],
            "required_capabilities": [],
            "source_robot_profile": "xr1_mobile_manipulator",
            "compatible_robot_profiles": ["xr1_mobile_manipulator"],
            "transfer_notes": "Re-ground before execution.",
        },
        robot_profile="xr1_mobile_manipulator",
        robot_capabilities=["mobile_manipulation"],
    )
    task = {
        "name": "ScrubCuttingBoard",
        "task_set": "target50",
        "episode_index": 5,
        "seed": 105,
        "horizon": CONTEXT["horizon"],
    }
    begin = agent.begin_episode({"task": task, "initial_observation": {}})
    assert begin is not None
    assert begin["experience_capsules"]["capsule_ids"] == [capsule_id]
    agent.plan({"task": task, "observation": {}, "available_skills": ["Pick_Place"]})
    assert (
        planner.inputs[-1]["knowledge_context"]["validated_experiences"][0][
            "capsule_id"
        ]
        == capsule_id
    )
    agent.close()
