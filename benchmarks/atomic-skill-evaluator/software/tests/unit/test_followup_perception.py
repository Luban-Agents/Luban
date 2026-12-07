from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from atomic_skill_backends.verifiers import SegmentInstancesVerifier
from omni_atomic_skills import ExecutionObservation, VerificationVerdict


def test_nonempty_mask_with_a_correct_detection_still_fails_wrong_pixel_coverage(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = importlib.import_module("run_followup_perception")
    truth = np.zeros((10, 10), dtype=np.uint8)
    truth[3:6, 3:6] = 255
    gt = tmp_path / "gt.png"
    prediction = tmp_path / "prediction.png"
    Image.fromarray(truth).save(gt)
    Image.fromarray(np.ones((10, 10), dtype=np.uint8) * 255).save(prediction)
    reference = {
        "objects": [{"label": "thing", "mask_ref": str(gt), "bbox_xyxy": [3, 3, 6, 6]}]
    }
    secondary = {"entities": [{"label": "thing", "point_xy": [4, 4]}]}
    invocation = SimpleNamespace(
        inputs={
            "detections": [{"object_id": "obj1", "class_name": "thing"}],
            "score_threshold": 0.3,
            "mask_format": "png",
        }
    )
    observation = ExecutionObservation(
        environment_executed=True,
        outputs={
            "instances": [
                {"object_id": "obj1", "mask_ref": str(prediction), "score": 0.9}
            ]
        },
    )
    primary = SegmentInstancesVerifier()
    assert (
        primary.verify(None, invocation, observation, None).verdict
        is VerificationVerdict.PASSED
    )
    result = module.ReferenceVerifier(primary, reference, secondary).verify(
        SimpleNamespace(skill_id="P02"), invocation, observation, None
    )
    assert result.verdict is VerificationVerdict.FAILED
    assert result.metrics["reference_mean_iou"] == 0.09


def test_missing_second_model_keeps_valid_detection_unverified(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = importlib.import_module("run_followup_perception")
    from atomic_skill_backends.verifiers import DetectObjectsVerifier

    reference = {"objects": [{"label": "thing", "bbox_xyxy": [3, 3, 6, 6]}]}
    invocation = SimpleNamespace(
        inputs={"score_threshold": 0.3, "image_ref": "frame.png"}
    )
    observation = ExecutionObservation(
        environment_executed=True,
        outputs={
            "detections": [
                {
                    "object_id": "obj1",
                    "class_name": "thing",
                    "bbox_xyxy": [3, 3, 6, 6],
                    "score": 0.9,
                }
            ],
            "model_version": "sam3-test",
            "captured_at_s": 1.0,
        },
    )
    result = module.ReferenceVerifier(DetectObjectsVerifier(), reference).verify(
        SimpleNamespace(skill_id="P01"), invocation, observation, None
    )
    assert result.verdict is VerificationVerdict.INCONCLUSIVE
    assert not result.independent
