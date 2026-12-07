"""RGB grounding and box-conditioned instance masks using local learned models."""

import json
import re
import time

import numpy as np
from PIL import Image

from omni_atomic_skills import ExecutionObservation

from .candidate_config import configuration_signals, load_skill_configuration
from .perception_backend import load_image_hwc
from .recheck import iou
from .robustness import perturb_box


class GroundedDetectEnvironment:
    simulation_time_applicability = "not_applicable"

    environment_kind = "qwen3vl_grounding_sam3_refine"

    def __init__(self, client, segment_client):
        self.client, self.segment_client = client, segment_client
        self.configuration = load_skill_configuration("P01")
        self.last_response = {}
        self.calls = 0

    def execute(self, invocation, context):
        command = invocation.prepared_command.command
        rgb = load_image_hwc(command["image_ref"])
        h, w = rgb.shape[:2]
        queries = command["queries"]
        camera = command["camera_id"]
        items = []
        grounding_calls = []
        semantic_calls = []
        # A separate request per class avoids cross-class omissions and repeated
        # JSON keys that silently overwrite another class's predicted box.
        for query in queries:
            response = self.client.analyze(
                {camera: rgb},
                queries=[query],
                session_id=context.episode_id,
                frame_index=self.calls,
                task={"mode": "grounding"},
            )
            self.calls += 1
            grounding_calls.append(response)
            text = response["raw_answers"][0]["text"]
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
            start = text.find("[")
            end = text.rfind("]")
            if start < 0 or end < start:
                raise ValueError("Grounding response has no JSON array")
            proposals = [
                item
                for item in json.loads(text[start : end + 1])
                if item.get("label") == query
            ]
            if not proposals:
                semantic = self.segment_client.analyze(
                    {camera: rgb},
                    queries=[query],
                    session_id=context.episode_id + ":semantic",
                    frame_index=self.calls,
                    task={"mode": "text_grounding"},
                )
                semantic_calls.append(semantic)
                for entity in semantic["entities"]:
                    if entity["label"] != query or entity["confidence"] < float(
                        command["score_threshold"]
                    ):
                        continue
                    box = entity["bbox_xyxy"]
                    proposals.append(
                        {
                            "label": query,
                            "bbox_xyxy": [
                                box[0] * 1000 / w,
                                box[1] * 1000 / h,
                                box[2] * 1000 / w,
                                box[3] * 1000 / h,
                            ],
                            "proposal_source": "sam3_text",
                            "semantic_confidence": float(entity["confidence"]),
                        }
                    )
            items.extend(proposals)
        detections = []
        refinements = []
        for index, item in enumerate(items):
            label = item.get("label")
            box = item.get("bbox_xyxy")
            if label not in queries or not isinstance(box, list) or len(box) != 4:
                continue
            x1, y1, x2, y2 = [float(x) for x in box]
            pixel = [
                max(0, x1 * w / 1000),
                max(0, y1 * h / 1000),
                min(w, x2 * w / 1000),
                min(h, y2 * h / 1000),
            ]
            if pixel[2] <= pixel[0] or pixel[3] <= pixel[1]:
                continue
            selected = None
            if self.configuration["config"]["refine_boxes"]:
                refined = self.segment_client.analyze(
                    {camera: rgb},
                    queries=[label],
                    session_id=context.episode_id + ":refine",
                    frame_index=index,
                    task={"box_xyxy": pixel},
                )
                eligible = [x for x in refined["entities"] if x["label"] == label]
                selected = max(
                    eligible, key=lambda x: iou(x["bbox_xyxy"], pixel), default=None
                )
                if selected is not None and iou(selected["bbox_xyxy"], pixel) >= 0.3:
                    mask = np.asarray(Image.open(selected["mask_ref"]).convert("L")) > 0
                    ys, xs = np.where(mask)
                    if len(xs):
                        pixel = [
                            int(xs.min()),
                            int(ys.min()),
                            int(xs.max()) + 1,
                            int(ys.max()) + 1,
                        ]
                refinements.append({"proposal": item, "response": refined})
            # Grounding has no calibrated confidence. The matching score is a
            # proposal/refinement agreement proxy, preserved as such in signals.
            score = float(selected["confidence"]) if selected is not None else 1.0
            if score < float(command["score_threshold"]):
                continue
            if any(
                x["class_name"] == label
                and iou(x["bbox_xyxy"], pixel)
                > self.configuration["config"]["nms_threshold"]
                for x in detections
            ):
                continue
            detections.append(
                {
                    "object_id": f"grounded/{context.episode_id}/{index}",
                    "class_name": label,
                    "bbox_xyxy": pixel,
                    "score": score,
                }
            )
        self.last_response = {
            "grounding": grounding_calls[0],
            "grounding_calls": grounding_calls,
            "semantic_grounding_calls": semantic_calls,
            "refinements": refinements,
        }
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "detections": detections,
                "captured_at_s": time.time(),
                "model_version": "Qwen3-VL-8B-Instruct+SAM3-per-class-v3",
            },
            signals={
                "done": True,
                "provider": "qwen3vl+sam3",
                **configuration_signals(self.configuration),
                "model_rpc_calls": len(grounding_calls)
                + len(semantic_calls)
                + len(refinements),
                "confidence_source": (
                    "SAM3 refinement score, not calibrated class probability"
                ),
            },
            trace=(
                {
                    "stage": "rgb_grounding_then_box_refinement",
                    "detections": len(detections),
                },
            ),
        )


class BoxPromptSegmentEnvironment:
    simulation_time_applicability = "not_applicable"

    environment_kind = "sam3_box_conditioned"

    def __init__(self, client):
        self.client = client
        self.configuration = load_skill_configuration("P02")
        self.last_response = {}
        self.calls = 0

    def execute(self, invocation, context):
        c = invocation.prepared_command.command
        rgb = load_image_hwc(c["image_ref"])
        camera = c["camera_id"]
        instances = []
        exchanges = []
        effective_boxes = []
        for det in c["detections"]:
            box = np.asarray(perturb_box(det["bbox_xyxy"], rgb.shape), dtype=float)
            pad = self.configuration["config"]["box_padding_fraction"]
            width, height = box[2] - box[0], box[3] - box[1]
            box += [-pad * width, -pad * height, pad * width, pad * height]
            box[[0, 2]] = np.clip(box[[0, 2]], 0, rgb.shape[1])
            box[[1, 3]] = np.clip(box[[1, 3]], 0, rgb.shape[0])
            observed_box = box.tolist()
            effective_boxes.append(observed_box)
            response = self.client.analyze(
                {camera: rgb},
                queries=[det["class_name"]],
                session_id=context.episode_id,
                frame_index=self.calls,
                task={"box_xyxy": observed_box},
            )
            self.calls += 1
            exchanges.append(response)
            eligible = [
                x
                for x in response["entities"]
                if x["label"] == det["class_name"]
                and x["confidence"] >= float(c["score_threshold"])
            ]
            best = max(
                eligible,
                key=lambda x: iou(x["bbox_xyxy"], det["bbox_xyxy"]),
                default=None,
            )
            if best is not None and iou(best["bbox_xyxy"], det["bbox_xyxy"]) >= 0.3:
                instances.append(
                    {
                        "object_id": det["object_id"],
                        "mask_ref": best["mask_ref"],
                        "score": float(best["confidence"]),
                    }
                )
        self.last_response = {
            "box_conditioned_calls": exchanges,
            "effective_boxes": effective_boxes,
            **configuration_signals(self.configuration),
        }
        return ExecutionObservation(
            environment_executed=True,
            outputs={"instances": instances, "model_version": "SAM3-box-v1"},
            signals={
                "done": True,
                "provider": "sam3",
                **configuration_signals(self.configuration),
                "model_rpc_calls": len(exchanges),
                "box_prompts_are_input_detections": True,
            },
            trace=({"stage": "box_prompt_segmentation", "instances": len(instances)},),
        )
