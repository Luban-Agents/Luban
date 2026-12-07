import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from atomic_skill_backends.grounded_perception_backend import (
    BoxPromptSegmentEnvironment,
    GroundedDetectEnvironment,
)
from omni_atomic_skills import ExecutionContext


class Client:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def analyze(self, frames, **kwargs):
        self.requests.append(kwargs)
        return self.response


def frame(tmp_path):
    p = tmp_path / "rgb.png"
    Image.fromarray(np.zeros((100, 200, 3), np.uint8)).save(p)
    return p


def invocation(command):
    return SimpleNamespace(prepared_command=SimpleNamespace(command=command))


def test_grounding_normalized_pixels_and_real_mask_refinement(tmp_path):
    rgb = frame(tmp_path)
    mask = np.zeros((100, 200), np.uint8)
    mask[11:31, 21:61] = 255
    mp = tmp_path / "mask.png"
    Image.fromarray(mask).save(mp)
    q = Client(
        {
            "raw_answers": [
                {
                    "text": (
                        '```json\n[{"label":"sponge",'
                        '"bbox_xyxy":[100,100,300,300]}]\n```'
                    )
                }
            ]
        }
    )
    sam = Client(
        {
            "entities": [
                {
                    "label": "sponge",
                    "bbox_xyxy": [21, 11, 61, 31],
                    "confidence": 0.9,
                    "mask_ref": str(mp),
                }
            ]
        }
    )
    env = GroundedDetectEnvironment(q, sam)
    result = env.execute(
        invocation(
            {
                "image_ref": str(rgb),
                "queries": ["sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="test"),
    )
    assert sam.requests[0]["task"]["box_xyxy"] == [20.0, 10.0, 60.0, 30.0]
    assert result.outputs["detections"][0]["bbox_xyxy"] == [21, 11, 61, 31]
    assert env.last_response["grounding"] == q.response


def test_grounding_never_guesses_missing_json(tmp_path):
    rgb = frame(tmp_path)
    q = Client({"raw_answers": [{"text": "I cannot see this object."}]})
    sam = Client({})
    with pytest.raises(ValueError, match="no JSON array"):
        GroundedDetectEnvironment(q, sam).execute(
            invocation(
                {
                    "image_ref": str(rgb),
                    "queries": ["sponge"],
                    "camera_id": "video.robot0_agentview_left",
                    "score_threshold": 0.3,
                }
            ),
            ExecutionContext(episode_id="test"),
        )
    assert not sam.requests


def test_grounding_queries_each_class_once_and_retains_all_proposals(tmp_path):
    class PerClassClient(Client):
        def analyze(self, frames, **kwargs):
            self.requests.append(kwargs)
            return {
                "raw_answers": [
                    {
                        "text": json.dumps(
                            [
                                {
                                    "label": kwargs["queries"][0],
                                    "bbox_xyxy": [100, 100, 300, 300],
                                },
                                {
                                    "label": "unexpected class",
                                    "bbox_xyxy": [0, 0, 1000, 1000],
                                },
                            ]
                        )
                    }
                ]
            }

    qwen = PerClassClient(None)
    sam = Client({"entities": []})
    result = GroundedDetectEnvironment(qwen, sam).execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "queries": ["cutting board", "sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="per-class"),
    )
    assert [request["queries"] for request in qwen.requests] == [
        ["cutting board"],
        ["sponge"],
    ]
    assert [request["frame_index"] for request in qwen.requests] == [0, 1]
    assert [d["class_name"] for d in result.outputs["detections"]] == [
        "cutting board",
        "sponge",
    ]
    assert all(d["bbox_xyxy"] == [20, 10, 60, 30] for d in result.outputs["detections"])
    assert len(sam.requests) == 2


def test_grounding_empty_class_checks_sam_once_and_preserves_absence(tmp_path):
    qwen = Client({"raw_answers": [{"text": "[]"}]})
    sam = Client({"entities": []})
    result = GroundedDetectEnvironment(qwen, sam).execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "queries": ["sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="absent"),
    )
    assert len(qwen.requests) == 1
    assert len(sam.requests) == 1
    assert sam.requests[0]["task"] == {"mode": "text_grounding"}
    assert result.outputs["detections"] == []


def test_grounding_semantic_proposal_is_refined_in_original_pixel_coordinates(tmp_path):
    qwen = Client({"raw_answers": [{"text": "[]"}]})
    mask = np.zeros((100, 200), np.uint8)
    mask[11:31, 21:61] = 255
    path = tmp_path / "mask.png"
    Image.fromarray(mask).save(path)
    sam = Client(
        {
            "entities": [
                {
                    "label": "sponge",
                    "confidence": 0.8,
                    "bbox_xyxy": [20, 10, 60, 30],
                    "mask_ref": str(path),
                }
            ]
        }
    )
    env = GroundedDetectEnvironment(qwen, sam)
    result = env.execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "queries": ["sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="semantic"),
    )
    assert len(qwen.requests) == 1
    assert len(sam.requests) == 2
    assert sam.requests[0]["task"] == {"mode": "text_grounding"}
    assert sam.requests[1]["task"] == {"box_xyxy": [20, 10, 60, 30]}
    assert result.outputs["detections"][0]["bbox_xyxy"] == [21, 11, 61, 31]
    assert len(env.last_response["semantic_grounding_calls"]) == 1


@pytest.mark.parametrize("label,confidence", [("sponge", 0.29), ("bowl", 0.99)])
def test_grounding_semantic_proposals_must_match_class_and_threshold(
    tmp_path, label, confidence
):
    qwen = Client({"raw_answers": [{"text": "[]"}]})
    sam = Client(
        {
            "entities": [
                {
                    "label": label,
                    "confidence": confidence,
                    "bbox_xyxy": [20, 10, 60, 30],
                }
            ]
        }
    )
    result = GroundedDetectEnvironment(qwen, sam).execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "queries": ["sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="rejected-semantic"),
    )
    assert len(qwen.requests) == len(sam.requests) == 1
    assert result.outputs["detections"] == []


def test_box_mask_does_not_accept_wrong_class(tmp_path):
    rgb = frame(tmp_path)
    sam = Client(
        {
            "entities": [
                {
                    "label": "bowl",
                    "bbox_xyxy": [20, 10, 60, 30],
                    "confidence": 0.99,
                    "mask_ref": "wrong",
                }
            ]
        }
    )
    result = BoxPromptSegmentEnvironment(sam).execute(
        invocation(
            {
                "image_ref": str(rgb),
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
                "detections": [
                    {
                        "object_id": "a",
                        "class_name": "sponge",
                        "bbox_xyxy": [20, 10, 60, 30],
                    }
                ],
            }
        ),
        ExecutionContext(episode_id="test"),
    )
    assert result.outputs["instances"] == []


def test_reference_mask_removes_isolated_renderer_pixel_without_inflating_box():
    from capture_followup_rgb import bounding_box
    from capture_original_dataset_v4 import clean_mask

    raw = np.zeros((64, 64), bool)
    raw[20:40, 10:30] = True
    raw[60, 60] = True
    fixed = clean_mask(raw)
    assert bounding_box(fixed) == [10, 20, 30, 40]
    assert fixed.sum() == 400


def test_original_names_and_io_retained():
    project = Path(__file__).resolve().parents[2]
    old = {
        s["id"]: s
        for s in json.loads((project / "catalogs/v2.3/atomic_skills.json").read_text())[
            "skills"
        ]
    }
    new = {
        s["id"]: s
        for s in json.loads((project / "catalogs/v2.5/atomic_skills.json").read_text())[
            "skills"
        ]
    }
    assert len(new) == 64
    for k in ["P01", "P02", "P04", "P06", "P09"]:
        for f in [
            "name",
            "name_zh",
            "description",
            "inputs",
            "outputs",
            "success_criteria",
        ]:
            assert new[k][f] == old[k][f], (k, f)
    assert new["P04"]["inputs"]["required"][0] == "rgb_ref"
    assert new["P01"]["timeout_policy"]["hard_deadline_s"] == 10


@pytest.mark.parametrize("mode,port", [("state", 18925), ("combo", 18927)])
def test_model_lane_uses_mode_instead_of_output_folder(
    monkeypatch, tmp_path, mode, port
):
    import run_original_perception50_grounded as runner

    calls = []

    class LocalClient:
        def __init__(self, provider, number):
            calls.append((provider, number))

        def analyze(self, *args, **kwargs):
            raise AssertionError("setup must not call the model")

    monkeypatch.setattr(runner, "LocalPerceptionClient", LocalClient)
    project = Path(__file__).resolve().parents[2]
    runner.setup(project, tmp_path / "arbitrary-folder", {"P09": {}}, mode)
    assert ("qwen3vl", port) in calls


def test_materialized_detection_config_changes_real_rpc_path(tmp_path, monkeypatch):
    artifact = tmp_path / "executor.json"
    artifact.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "skills": {
                    "P01": {
                        "version_id": "bounded-candidate",
                        "config": {"refine_boxes": False},
                    }
                },
            }
        )
    )
    monkeypatch.setenv("ATOMIC_CANDIDATE_CONFIG", str(artifact))
    qwen = Client(
        {
            "raw_answers": [
                {"text": '[{"label":"sponge","bbox_xyxy":[100,100,300,300]}]'}
            ]
        }
    )
    sam = Client({"entities": []})
    result = GroundedDetectEnvironment(qwen, sam).execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "queries": ["sponge"],
                "camera_id": "video.robot0_agentview_left",
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="candidate-rpc"),
    )
    assert len(qwen.requests) == 1 and not sam.requests
    assert result.signals["loaded_version"] == "bounded-candidate"
    assert result.signals["model_rpc_calls"] == 1
    assert result.signals["configuration_sha256"]


def test_materialized_segmentation_padding_is_sent_to_model(tmp_path, monkeypatch):
    artifact = tmp_path / "executor.json"
    artifact.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "skills": {
                    "P02": {
                        "version_id": "padded-candidate",
                        "config": {"box_padding_fraction": 0.1},
                    }
                },
            }
        )
    )
    monkeypatch.setenv("ATOMIC_CANDIDATE_CONFIG", str(artifact))
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "clean")
    sam = Client({"entities": []})
    result = BoxPromptSegmentEnvironment(sam).execute(
        invocation(
            {
                "image_ref": str(frame(tmp_path)),
                "camera_id": "video.robot0_agentview_left",
                "detections": [
                    {
                        "class_name": "sponge",
                        "bbox_xyxy": [20, 10, 60, 30],
                        "object_id": "x",
                    }
                ],
                "score_threshold": 0.3,
            }
        ),
        ExecutionContext(episode_id="candidate-padding"),
    )
    assert sam.requests[0]["task"]["box_xyxy"] == [16, 8, 64, 32]
    assert result.signals["loaded_version"] == "padded-candidate"
