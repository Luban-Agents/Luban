"""Load immutable, bounded executor configuration without changing requests."""

import copy
import hashlib
import json
import math
import os
from pathlib import Path

from omni_atomic_skills.evolution import CandidateArtifact, validate_candidate_proposal

DEFAULTS = {
    "P01": {"nms_threshold": 0.8, "refine_boxes": True},
    "P02": {"box_padding_fraction": 0.0},
    "M03": {"controller_gains": {"position_feedback": 1.0, "rotation_feedback": 1.0}},
    "I09": {"pose_controller_gains": {"step_fraction": 0.5}},
}


def validate_config(skill, value):
    if (
        skill not in DEFAULTS
        or not isinstance(value, dict)
        or set(value) - set(DEFAULTS[skill])
    ):
        raise ValueError(f"Unsupported executor configuration for {skill}")
    merged = copy.deepcopy(DEFAULTS[skill])
    merged.update(value)
    if skill == "P01":
        values = [(merged["nms_threshold"], 0.1, 0.95)]
        if not isinstance(merged["refine_boxes"], bool):
            raise ValueError("refine_boxes must be boolean")
    elif skill == "P02":
        values = [(merged["box_padding_fraction"], 0.0, 0.15)]
    elif skill == "M03":
        gains = merged["controller_gains"]
        if not isinstance(gains, dict) or set(gains) != {
            "position_feedback",
            "rotation_feedback",
        }:
            raise ValueError("M03 requires the two declared feedback gains")
        values = [(x, 0.25, 1.5) for x in gains.values()]
    else:
        gains = merged["pose_controller_gains"]
        if not isinstance(gains, dict) or set(gains) != {"step_fraction"}:
            raise ValueError("I09 requires the declared step fraction")
        values = [(gains["step_fraction"], 0.1, 1.0)]
    if any(
        isinstance(x, bool)
        or not isinstance(x, (int, float))
        or not math.isfinite(x)
        or not low <= x <= high
        for x, low, high in values
    ):
        raise ValueError(f"Executor configuration outside declared bounds: {skill}")
    return merged


def load_skill_configuration(skill):
    file = os.environ.get("ATOMIC_CANDIDATE_CONFIG")
    if not file:
        return {
            "version_id": "baseline-v3",
            "config": copy.deepcopy(DEFAULTS[skill]),
            "artifact": None,
            "sha256": None,
        }
    path = Path(file)
    content = path.read_bytes()
    bundle = json.loads(content)
    if bundle.get("schema_version") != 1 or not isinstance(bundle.get("skills"), dict):
        raise ValueError("Invalid executor configuration artifact")
    item = bundle["skills"].get(skill, {"version_id": "baseline-v3", "config": {}})
    if not isinstance(item.get("version_id"), str) or not item["version_id"]:
        raise ValueError("A loaded executor needs a version identity")
    return {
        "version_id": item["version_id"],
        "config": validate_config(skill, item["config"]),
        "artifact": str(path.resolve()),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def configuration_signals(value):
    return {
        "loaded_version": value["version_id"],
        "effective_executor_config": value["config"],
        "configuration_artifact": value["artifact"],
        "configuration_sha256": value["sha256"],
    }


class ExecutorConfigurationBuilder:
    """Materialize a concrete backend-loadable receipt for the existing controller."""

    def __init__(self, output, base_bundle=None, contract_resolver=None):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.base_bundle = copy.deepcopy(
            base_bundle or {"schema_version": 1, "skills": {}}
        )
        self.contract_resolver = contract_resolver

    def build(self, candidate):
        contract = (
            self.contract_resolver(candidate.skill_id)
            if self.contract_resolver
            else None
        )
        validate_candidate_proposal(candidate.proposal, contract)
        if "config_delta" not in candidate.proposal:
            raise ValueError("This builder materializes executor configuration only")
        delta = candidate.to_dict()["proposal"]["config_delta"]
        config = validate_config(candidate.skill_id, delta)
        bundle = copy.deepcopy(self.base_bundle)
        bundle["skills"][candidate.skill_id] = {
            "version_id": candidate.candidate_id,
            "config": config,
        }
        path = self.output / (candidate.candidate_id + ".json")
        content = (
            json.dumps(bundle, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        ).encode()
        with path.open("xb") as stream:
            stream.write(content)
        return CandidateArtifact(
            candidate.candidate_id,
            candidate.skill_id,
            candidate.parent_version_id,
            str(path.resolve()),
            "bounded_executor_configuration_v1",
            metadata={
                "sha256": hashlib.sha256(content).hexdigest(),
                "effective_config": config,
            },
        )
