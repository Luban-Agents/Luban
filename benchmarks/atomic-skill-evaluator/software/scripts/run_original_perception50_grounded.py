"""Actual original-contract calls, independently checked against native labels."""

import argparse
import json
import os
import time
import traceback
from pathlib import Path

from followup_support import reserve_skill_call, save_json
from run_followup_perception import COLORS, mask_array

from atomic_skill_backends.attribute_backend import (
    Molmo2AttributeBackend,
    Molmo2AttributeEnvironment,
)
from atomic_skill_backends.grounded_perception_backend import (
    BoxPromptSegmentEnvironment,
    GroundedDetectEnvironment,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.perception_backend import Sam3DetectBackend
from atomic_skill_backends.perception_client import LocalPerceptionClient
from atomic_skill_backends.recheck import iou
from atomic_skill_backends.segment_backend import Sam3SegmentBackend
from atomic_skill_backends.state_estimate_backend import (
    EstimateObjectStateVerifier,
    Molmo2StateEstimateBackend,
    Molmo2StateEstimateEnvironment,
)
from atomic_skill_backends.verifiers import (
    ClassifyObjectAttributesVerifier,
    DetectObjectsVerifier,
    SegmentInstancesVerifier,
)
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
    VerificationResult,
    VerificationVerdict,
)
from omni_atomic_skills.code_policy import (
    AtomicProgram,
    AtomicProgramExecutor,
    ProgramStep,
    SkillRuntimeProgramRunner,
)


class NativeTruthVerifier:
    def __init__(self, skill, truth):
        self.skill, self.truth = skill, truth

    def verify(self, contract, invocation, observation, context):
        primary = {
            "P01": DetectObjectsVerifier,
            "P02": SegmentInstancesVerifier,
            "P06": ClassifyObjectAttributesVerifier,
            "P09": EstimateObjectStateVerifier,
        }[self.skill]()
        local = primary.verify(contract, invocation, observation, context)
        problems = [] if local.verdict is VerificationVerdict.PASSED else [local.reason]
        m = {}
        out = observation.outputs
        if self.skill in ["P01", "P02"]:
            preds = out.get("detections", out.get("instances", []))
            labels = {
                o["object_id"]: o["class_name"]
                for o in invocation.inputs.get("detections", [])
            }
            used = set()
            scores = []
            if not self.truth.get("object_observation_valid", True):
                problems.append("predeclared observation visibility failed")
            for obj in self.truth["objects"]:
                best, bi = 0.0, None
                for j, p in enumerate(preds):
                    if (
                        j in used
                        or p.get("class_name", labels.get(p.get("object_id")))
                        != obj["label"]
                    ):
                        continue
                    if self.skill == "P01":
                        score = iou(p["bbox_xyxy"], obj["bbox_xyxy"])
                    else:
                        pm, tm = mask_array(p["mask_ref"]), mask_array(obj["mask_ref"])
                        union = (pm | tm).sum() if pm.shape == tm.shape else 0
                        score = float((pm & tm).sum() / union) if union else 0.0
                    if score > best:
                        best, bi = score, j
                scores.append(best)
                if best >= 0.5:
                    used.add(bi)
                else:
                    problems.append(obj["label"] + " IoU below 0.5")
            if len(preds) != len(used):
                problems.append("unmatched predictions")
            m.update(
                ious=scores,
                false_positives=len(preds) - len(used),
                native_instances=len(self.truth["objects"]),
            )
        elif self.skill == "P06":
            pred = out.get("attributes", {})
            truth = self.truth["attributes"]
            m.update(predicted=dict(pred), truth=truth)
            for key, val in truth.items():
                if pred.get(key) != val or pred.get(key) == "unknown":
                    problems.append(key + " incorrect or unknown")
        else:
            value = out.get("states", {}).get("open_state")
            m.update(
                predicted=value,
                truth=self.truth["state"],
                joint_state=self.truth["joint_state"],
            )
            if value != self.truth["state"] or value == "unknown":
                problems.append("state differs from native joints or unknown")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or "Output agrees with independent native reference",
            verifier_key="original_native_" + self.skill,
            independent=True,
            criteria={
                "geometry_iou_min": 0.5,
                "unknown_counts_as_success": False,
                "reference_not_sent_to_model": True,
            },
            metrics=m,
        )


def wait_json(p):
    deadline = time.monotonic() + 1800
    while not p.exists():
        if time.monotonic() > deadline:
            raise TimeoutError("Acquisition manifest unavailable: " + str(p))
        time.sleep(2)
    return json.loads(p.read_text())


def setup(project, d, truths, mode):
    registry = SkillRegistry.load_json_files(
        [project / "catalogs/v2.5/atomic_skills.json"]
    )
    rt = SkillRuntime(registry, event_sink=JsonlEventSink(d / "runtime_events.jsonl"))
    rt.register_guard("default", AtomicSemanticGuard())
    sam = LocalPerceptionClient(
        "sam3", int(os.environ.get("ATOMIC_SAM3_PORT", "18928"))
    )
    port_key, default_port = (
        ("ATOMIC_QWEN_VQA_PORT", 18925)
        if mode in {"attrs", "state"}
        else ("ATOMIC_QWEN_COMBO_PORT", 18927)
        if mode == "combo"
        else ("ATOMIC_QWEN_GROUND_PORT", 18926)
    )
    qwen = LocalPerceptionClient(
        "qwen3vl", int(os.environ.get(port_key, str(default_port)))
    )
    envs = {
        "P01": GroundedDetectEnvironment(qwen, sam),
        "P02": BoxPromptSegmentEnvironment(sam),
        "P06": Molmo2AttributeEnvironment(qwen, model_version="Qwen3-VL-8B-Instruct"),
        "P09": Molmo2StateEstimateEnvironment(
            qwen, model_version="Qwen3-VL-8B-Instruct"
        ),
    }
    backends = {
        "P01": Sam3DetectBackend(),
        "P02": Sam3SegmentBackend(),
        "P06": Molmo2AttributeBackend(),
        "P09": Molmo2StateEstimateBackend(),
    }
    for skill, truth in truths.items():
        c = registry.resolve(skill)
        backends[skill].backend_kind = (
            "sam3" if skill in ["P01", "P02"] else "qwen3vl_8b"
        )
        rt.register_backend(c.executor.adapter_key, backends[skill])
        rt.register_environment(skill, envs[skill])
        rt.register_verifier(c.verifier.adapter_key, NativeTruthVerifier(skill, truth))
    caps = frozenset().union(
        *(registry.resolve(k).requires_capabilities for k in truths)
    )
    return registry, rt, envs, ExecutionContext(episode_id=str(d), capabilities=caps)


def detect_inputs(scene, threshold=0.3):
    return {
        "image_ref": scene["image_ref"],
        "class_filter": ["cutting board", "sponge", "elephant"],
        "score_threshold": threshold,
        "frame_id": "rgb_camera_pixels",
        "verification_profile_ref": "profile://original/native-iou-v1",
    }


def attr_inputs(ref, oid, keys):
    return {
        "crop_ref": str(ref),
        "object_id": oid,
        "attribute_keys": keys,
        "candidate_values": {
            "color": COLORS,
            "shape": [
                "rectangular",
                "spherical",
                "cylindrical",
                "circular",
                "irregular",
                "unknown",
            ],
        },
        "verification_profile_ref": "profile://original/attributes-v1",
    }


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--root", type=Path, required=True)
    a.add_argument(
        "--mode", choices=["images", "attrs", "state", "combo"], required=True
    )
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--dataset-dir", default="dataset50")
    a.add_argument("--trials", type=int, default=50)
    a.add_argument("--score-threshold", type=float, default=0.3)
    args = a.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for i in range(args.trials):
        d = args.output / f"trial-{i:03d}"
        d.mkdir()
        row = {"trial": i, "mode": args.mode, "passed": False}
        envs = {}
        try:
            if args.mode == "attrs":
                scene = wait_json(
                    args.root / f"attribute_dataset50/trial-{i:03d}/record.json"
                )
                skill = "P06"
                registry, rt, envs, ctx = setup(
                    args.project, d, {skill: scene}, args.mode
                )
                inputs = attr_inputs(
                    scene["crop_ref"], scene["object_id"], ["color", "shape"]
                )
                reserve_skill_call(args.root / "skill_budget.json")
                result = rt.execute(skill, inputs, context=ctx, environment_key=skill)
                row.update(
                    skill=skill,
                    inputs=inputs,
                    result=result.to_dict(),
                    passed=result.success,
                )
            elif args.mode == "state":
                scene = wait_json(
                    args.root / f"{args.dataset_dir}/scene-{i // 2:03d}/record.json"
                )
                if not scene["acquired"]:
                    raise RuntimeError("Failed acquisition retained: " + scene["error"])
                truth = scene["doors"][i % 2]
                skill = "P09"
                registry, rt, envs, ctx = setup(
                    args.project, d, {skill: truth}, args.mode
                )
                inputs = {
                    "observation_ref": truth["image_ref"],
                    "object_id": truth["fixture"],
                    "state_keys": ["open_state"],
                    "allowed_values": {"open_state": ["open", "closed", "unknown"]},
                    "verification_profile_ref": "profile://original/cabinet-joints-v1",
                }
                reserve_skill_call(args.root / "skill_budget.json")
                result = rt.execute(skill, inputs, context=ctx, environment_key=skill)
                row.update(
                    skill=skill,
                    inputs=inputs,
                    result=result.to_dict(),
                    passed=result.success,
                )
            else:
                scene = wait_json(
                    args.root / f"{args.dataset_dir}/scene-{i:03d}/record.json"
                )
                if not scene["acquired"]:
                    raise RuntimeError("Failed acquisition retained: " + scene["error"])
                truths = {"P01": scene, "P02": scene}
                registry, rt, envs, ctx = setup(args.project, d, truths, args.mode)
                if args.mode == "images":
                    results = {}
                    reserve_skill_call(args.root / "skill_budget.json")
                    r = rt.execute(
                        "P01",
                        detect_inputs(scene, args.score_threshold),
                        context=ctx,
                        environment_key="P01",
                    )
                    results["P01"] = r.to_dict()
                    detections = [
                        {
                            "object_id": o["object_name"],
                            "class_name": o["label"],
                            "bbox_xyxy": o["bbox_xyxy"],
                            "score": 1.0,
                        }
                        for o in scene["objects"]
                    ]
                    inputs = {
                        "image_ref": scene["image_ref"],
                        "detections": detections,
                        "mask_format": "png",
                        "score_threshold": 0.3,
                        "verification_profile_ref": "profile://original/native-iou-v1",
                    }
                    reserve_skill_call(args.root / "skill_budget.json")
                    r2 = rt.execute("P02", inputs, context=ctx, environment_key="P02")
                    results["P02"] = r2.to_dict()
                    row.update(
                        results=results,
                        passed=r.success and r2.success,
                        segmentation_inputs_source=(
                            "independent detections for standalone P02; "
                            "chained P01 inputs tested separately"
                        ),
                    )
                else:
                    steps = (
                        ProgramStep(
                            "detect", "P01", detect_inputs(scene, args.score_threshold)
                        ),
                        ProgramStep(
                            "segment",
                            "P02",
                            {
                                "image_ref": scene["image_ref"],
                                "detections": {"$step": "detect.outputs.detections"},
                                "mask_format": "png",
                                "score_threshold": 0.3,
                                "verification_profile_ref": "profile://original/native-iou-v1",
                            },
                        ),
                    )
                    program = AtomicProgram(
                        program_id=f"original-detect-segment-{i}", steps=steps
                    )
                    save_json(d / "program.json", program.to_dict())
                    result = AtomicProgramExecutor(
                        registry,
                        SkillRuntimeProgramRunner(
                            rt, environment_by_skill={k: k for k in truths}
                        ),
                    ).execute(program, context=ctx)
                    raw = result.to_dict()
                    row.update(
                        program_result=raw,
                        passed=raw["status"] == "succeeded",
                        reset_between_steps=False,
                        max_attempts_per_step=1,
                    )
            for skill, env in envs.items():
                if env.last_response:
                    save_json(d / (skill + "-model-response.json"), env.last_response)
        except Exception as e:
            row.update(
                error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()
            )
        save_json(d / "result.json", row)
        rows.append(row)
        stats = {}
        if args.mode == "images":
            for s in ["P01", "P02"]:
                stats[s] = {
                    "passed": sum(
                        x.get("results", {}).get(s, {}).get("status") == "succeeded"
                        for x in rows
                    ),
                    "trials": len(rows),
                }
        save_json(
            args.output / "summary.json",
            {
                "mode": args.mode,
                "passed": sum(x["passed"] for x in rows),
                "trials": len(rows),
                "skills": stats,
                "records": [
                    {
                        "trial": x["trial"],
                        "passed": x["passed"],
                        "error": x.get("error"),
                    }
                    for x in rows
                ],
            },
        )
        print(
            json.dumps(
                {"trial": i, "passed": row["passed"], "error": row.get("error")}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
