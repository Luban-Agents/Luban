"""Evaluate real SAM3/Molmo2 calls against frozen SDK reference images."""

from __future__ import annotations

import argparse
import colorsys
import json
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json
from PIL import Image

from atomic_skill_backends.attribute_backend import (
    Molmo2AttributeBackend,
    Molmo2AttributeEnvironment,
)
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.perception_backend import (
    Sam3DetectBackend,
    Sam3PerceptionEnvironment,
)
from atomic_skill_backends.perception_client import LocalPerceptionClient
from atomic_skill_backends.recheck import iou
from atomic_skill_backends.segment_backend import (
    Sam3SegmentBackend,
    Sam3SegmentEnvironment,
)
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

COLORS = [
    "white",
    "black",
    "gray",
    "brown",
    "orange",
    "yellow",
    "green",
    "blue",
    "purple",
    "red",
    "unknown",
]


def mask_array(path):
    return np.asarray(Image.open(path).convert("L")) > 0


def supported_point(mask, point, radius):
    x, y = (int(np.floor(v)) for v in point)
    height, width = mask.shape
    if not 0 <= x < width or not 0 <= y < height:
        return False
    return bool(
        mask[
            max(0, y - radius) : min(height, y + radius + 1),
            max(0, x - radius) : min(width, x + radius + 1),
        ].any()
    )


def hsv_truth(rgb, mask):
    hsv = np.array([colorsys.rgb_to_hsv(*(pixel / 255)) for pixel in rgb[mask]])
    hue, saturation, value = np.median(hsv, axis=0)
    h, s, v = float(hue * 360), float(saturation * 255), float(value * 255)
    if v > 200 and s < 40:
        color = "white"
    elif v < 60 and s < 60:
        color = "black"
    elif s < 45:
        color = "gray"
    elif 10 <= h < 45:
        color = "brown" if v < 150 else "orange"
    elif 45 <= h < 70:
        color = "yellow"
    elif 70 <= h < 160:
        color = "green"
    elif 160 <= h < 260:
        color = "blue"
    elif 260 <= h < 320:
        color = "purple"
    else:
        color = "red"
    return {
        "color": color,
        "median_hue_deg": h,
        "median_saturation_255": s,
        "median_value_255": v,
    }


class ReferenceVerifier:
    def __init__(self, primary, reference, secondary=None):
        self.primary, self.reference, self.secondary = primary, reference, secondary

    def verify(self, contract, invocation, observation, context):
        local = self.primary.verify(contract, invocation, observation, context)
        problems = [] if local.verdict is VerificationVerdict.PASSED else [local.reason]
        metrics = dict(local.metrics)
        outputs = dict(observation.outputs)
        detail = {}
        if contract.skill_id in {"P01", "P02"}:
            objects = self.reference["objects"]
            predictions = outputs.get("detections", outputs.get("instances", []))
            input_labels = {
                item["object_id"]: item["class_name"]
                for item in invocation.inputs.get("detections", [])
            }
            used = set()
            matches = []
            for obj in objects:
                best, best_score = None, 0.0
                for index, prediction in enumerate(predictions):
                    label = prediction.get(
                        "class_name", input_labels.get(prediction.get("object_id"))
                    )
                    if index in used or label != obj["label"]:
                        continue
                    if contract.skill_id == "P01":
                        score = iou(prediction["bbox_xyxy"], obj["bbox_xyxy"])
                    else:
                        predicted, truth = (
                            mask_array(prediction["mask_ref"]),
                            mask_array(obj["mask_ref"]),
                        )
                        if predicted.shape != truth.shape:
                            score = 0.0
                        else:
                            union = (predicted | truth).sum()
                            score = (
                                float((predicted & truth).sum() / union)
                                if union
                                else 0.0
                            )
                    if score > best_score:
                        best, best_score = index, score
                if best is not None and best_score >= 0.5:
                    used.add(best)
                else:
                    problems.append(f"{obj['label']} reference IoU below 0.5")
                matches.append({"label": obj["label"], "best_iou": best_score})
            false_positives = len(predictions) - len(used)
            if false_positives:
                problems.append(f"{false_positives} unmatched prediction instances")
            metrics.update(
                reference_matches=float(len(used)),
                reference_total=float(len(objects)),
                false_positives=float(false_positives),
                reference_mean_iou=float(np.mean([m["best_iou"] for m in matches])),
            )
            detail["reference_matches"] = matches
            points = (
                [] if self.secondary is None else self.secondary.get("entities", [])
            )
            point_scores = {}
            for radius in [0, 3, 8]:
                accepted = sum(
                    any(
                        entity["label"] == obj["label"]
                        and supported_point(
                            mask_array(obj["mask_ref"]), entity["point_xy"], radius
                        )
                        for obj in objects
                    )
                    for entity in points
                )
                covered = sum(
                    any(
                        entity["label"] == obj["label"]
                        and supported_point(
                            mask_array(obj["mask_ref"]), entity["point_xy"], radius
                        )
                        for entity in points
                    )
                    for obj in objects
                )
                point_scores[str(radius)] = {
                    "accepted": accepted,
                    "points": len(points),
                    "covered_objects": covered,
                    "total_objects": len(objects),
                }
            detail["molmo_point_scores_by_tolerance_px"] = point_scores
            if self.secondary is not None and self.secondary.get(
                "undecoded_coordinate_answers"
            ):
                problems.append("Independent model returned undecoded coordinates")
            elif self.secondary is not None and (
                point_scores["3"]["covered_objects"] != len(objects)
                or point_scores["3"]["accepted"] != len(points)
            ):
                problems.append(
                    "Independent model points do not cover the reference objects at 3px"
                )
            metrics.update(
                second_source_points=float(len(points)),
                second_source_objects_covered_3px=float(
                    point_scores["3"]["covered_objects"]
                ),
            )
        elif contract.skill_id == "P06":
            value = outputs.get("attributes", {}).get("color")
            detail["hsv_reference"] = self.reference
            if value != self.reference["color"]:
                problems.append(f"Color {value!r} differs from fixed HSV reference")
        else:
            value = outputs.get("states", {}).get("open_state")
            detail["joint_reference"] = self.reference
            if value != self.reference["state"]:
                problems.append(
                    f"Visible open state {value!r} differs from fixture state"
                )
        missing_second_model = (
            contract.skill_id in {"P01", "P02"} and self.secondary is None
        )
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.INCONCLUSIVE
            if missing_second_model
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or ("Independent model response missing" if missing_second_model else "")
            or "Local predicate and independent references agree",
            verifier_key=f"followup_reference_{contract.skill_id}",
            independent=self.secondary is not None
            if contract.skill_id in {"P01", "P02"}
            else True,
            criteria={
                "local_verification": local.to_dict(),
                **detail,
                "reference_scope": (
                    "controlled simulator RGB and independent model/pixel/joint checks"
                ),
                "physical_robot": False,
            },
            metrics=metrics,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--sam3-port", type=int, default=18901)
    parser.add_argument("--molmo2-port", type=int, default=18902)
    parser.add_argument("--seed", type=int, action="append")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    scenes = json.loads(args.manifest.read_text())["records"]
    scenes = [scene for scene in scenes if not args.seed or scene["seed"] in args.seed]
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    sam3 = LocalPerceptionClient("sam3", args.sam3_port)
    molmo = LocalPerceptionClient("molmo2", args.molmo2_port)
    save_json(
        args.output / "protocol.json",
        {
            "source_manifest": str(args.manifest),
            "seeds": [s["seed"] for s in scenes],
            "contract_version": "2.2.0",
            "sam3": sam3.healthcheck(),
            "molmo2": molmo.healthcheck(),
            "box_and_mask_iou_threshold": 0.5,
            "point_tolerance_px": [0, 3, 8],
            "verdict_point_tolerance_px": 3,
            "color_profile": "fixed HSV median rules",
            "ground_truth_passed_to_models": False,
        },
    )
    records = []
    for scene in scenes:
        seed = scene["seed"]
        directory = args.output / f"seed-{seed}"
        directory.mkdir()
        runtime = SkillRuntime(
            registry, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
        )
        runtime.register_guard("default", AtomicSemanticGuard())
        envs = {
            "P01": Sam3PerceptionEnvironment(sam3),
            "P02": Sam3SegmentEnvironment(sam3),
            "P06": Molmo2AttributeEnvironment(molmo),
            "P09": Molmo2StateEstimateEnvironment(molmo),
        }
        for skill, key, backend in [
            ("P01", "detect_objects", Sam3DetectBackend()),
            ("P02", "segment_instances", Sam3SegmentBackend()),
            ("P06", "classify_object_attributes", Molmo2AttributeBackend()),
            ("P09", "estimate_object_state", Molmo2StateEstimateBackend()),
        ]:
            runtime.register_backend(key, backend)
            runtime.register_environment(skill, envs[skill])
        context = ExecutionContext(
            episode_id=f"{args.output.name}:seed-{seed}",
            capabilities=frozenset(
                capability
                for skill in ["P01", "P02", "P06", "P09"]
                for capability in registry.resolve(skill).requires_capabilities
            ),
        )
        rgb = np.asarray(Image.open(scene["image_ref"]).convert("RGB"))
        secondary = None
        try:
            secondary = molmo.analyze(
                {"video.robot0_agentview_left": rgb},
                queries=["cutting board", "sponge", "elephant"],
                session_id=context.episode_id + "-reference",
                frame_index=0,
            )
            save_json(directory / "molmo_points.json", secondary)
        except Exception as error:
            save_json(
                directory / "molmo_points_error.json",
                {"error": f"{type(error).__name__}: {error}"},
            )

        def execute(
            skill,
            name,
            inputs,
            verifier,
            *,
            seed=seed,
            runtime=runtime,
            context=context,
            envs=envs,
            directory=directory,
        ):
            call_id = reserve_skill_call(args.budget)
            record = {
                "seed": seed,
                "skill": skill,
                "case": name,
                "call_id": call_id,
                "input": inputs,
                "control": name.startswith("refuse-"),
            }
            try:
                envs[skill].last_response = {}
                invocation = runtime.prepare(
                    skill, inputs, context=context, version_constraint="==2.2.0"
                )
                observation = envs[skill].execute(invocation, context)
                if observation.environment_executed:
                    verdict = verifier.verify(
                        registry.get(invocation.skill_ref),
                        invocation,
                        observation,
                        context,
                    )
                    result = runtime.finalize(
                        invocation, observation, context=context, verification=verdict
                    )
                else:
                    result = runtime.finalize(invocation, observation, context=context)
                record.update(result=result.to_dict(), status=result.status.value)
                if record["control"]:
                    record["behavior_correct"] = (
                        result.error_code == "CAPABILITY_UNAVAILABLE"
                        and observation.signals.get("model_calls") == 0
                        and not observation.environment_executed
                    )
                else:
                    record["behavior_correct"] = result.success
                save_json(
                    directory / f"{name}-model-response.json", envs[skill].last_response
                )
                outputs = dict(result.outputs)
            except Exception as error:
                record.update(status="failed", error=f"{type(error).__name__}: {error}")
                outputs = {}
            records.append(record)
            save_json(directory / f"{name}.json", record)
            save_json(args.output / "partial_summary.json", {"records": records})
            print(
                json.dumps({"seed": seed, "case": name, "status": record["status"]}),
                flush=True,
            )
            return outputs

        p01 = execute(
            "P01",
            "detection",
            {
                "image_ref": scene["image_ref"],
                "class_filter": ["cutting board", "sponge", "elephant"],
                "score_threshold": 0.3,
                "frame_id": "rgb_camera_pixels",
                "verification_profile_ref": "profile://followup/rgb-ground-truth-v1",
            },
            ReferenceVerifier(DetectObjectsVerifier(), scene, secondary),
        )
        detections = p01.get("detections", [])
        if detections:
            execute(
                "P02",
                "segmentation-chain",
                {
                    "image_ref": scene["image_ref"],
                    "detections": detections,
                    "mask_format": "png",
                    "score_threshold": 0.3,
                    "verification_profile_ref": "profile://followup/rgb-ground-truth-v1",
                },
                ReferenceVerifier(SegmentInstancesVerifier(), scene, secondary),
            )
        else:
            records.append(
                {
                    "seed": seed,
                    "skill": "P02",
                    "case": "segmentation-chain",
                    "status": "not_executed",
                    "reason": "No primary detections; kept in denominator",
                }
            )
        for obj in scene["objects"]:
            truth = hsv_truth(rgb, mask_array(obj["mask_ref"]))
            execute(
                "P06",
                obj["object_name"] + "-color",
                {
                    "crop_ref": obj["crop_ref"],
                    "object_id": obj["object_name"],
                    "attribute_keys": ["color"],
                    "candidate_values": {"color": COLORS},
                    "verification_profile_ref": "profile://followup/color-hsv-v1",
                },
                ReferenceVerifier(ClassifyObjectAttributesVerifier(), truth),
            )
        for door in scene["doors"]:
            execute(
                "P09",
                "door-" + door["state"],
                {
                    "observation_ref": door["crop_ref"],
                    "object_id": door["fixture"],
                    "state_keys": ["open_state"],
                    "allowed_values": {"open_state": ["open", "closed", "unknown"]},
                    "verification_profile_ref": "profile://followup/visible-open-joints-v1",
                },
                ReferenceVerifier(EstimateObjectStateVerifier(), door),
            )
        if not scene["doors"]:
            for state in ["closed", "open"]:
                records.append(
                    {
                        "seed": seed,
                        "skill": "P09",
                        "case": "door-" + state,
                        "status": "not_observed",
                        "control": False,
                        "behavior_correct": False,
                        "reason": "No visible eligible fixture in frozen input",
                    }
                )
        execute(
            "P06",
            "refuse-temperature-weight",
            {
                "crop_ref": scene["objects"][0]["crop_ref"],
                "object_id": "cutting_board",
                "attribute_keys": ["temperature", "weight"],
                "verification_profile_ref": "profile://followup/rgb-capability-v1",
            },
            ReferenceVerifier(ClassifyObjectAttributesVerifier(), {}),
        )
        execute(
            "P09",
            "refuse-contact-force",
            {
                "observation_ref": scene["image_ref"],
                "object_id": "cutting_board",
                "state_keys": ["contact_force"],
                "verification_profile_ref": "profile://followup/rgb-capability-v1",
            },
            ReferenceVerifier(EstimateObjectStateVerifier(), {}),
        )
    summary = {
        "records": records,
        "source_scenes": len(scenes),
        "actual_skill_calls": sum("call_id" in r for r in records),
        "controls_correct": sum(
            r.get("control", False) and r.get("behavior_correct", False)
            for r in records
        ),
        "status_counts": {
            status: sum(r["status"] == status for r in records)
            for status in sorted({r["status"] for r in records})
        },
    }
    save_json(args.output / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
