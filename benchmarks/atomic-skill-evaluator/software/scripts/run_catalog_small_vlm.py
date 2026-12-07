"""Test the downloaded 500M VLM on fresh physical-scene object color crops."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json
from PIL import Image
from run_followup_perception import ReferenceVerifier, hsv_truth

from atomic_skill_backends.attribute_backend import (
    Molmo2AttributeBackend,
    Molmo2AttributeEnvironment,
)
from atomic_skill_backends.bullet_manipulation_plant import BulletManipulationPlant
from atomic_skill_backends.guards import AtomicSemanticGuard
from atomic_skill_backends.perception_client import LocalPerceptionClient
from atomic_skill_backends.verifiers import ClassifyObjectAttributesVerifier
from omni_atomic_skills import (
    ExecutionContext,
    JsonlEventSink,
    SkillRegistry,
    SkillRuntime,
)


class SmallVLMAttributeBackend(Molmo2AttributeBackend):
    backend_kind = "smolvlm2_500m"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    client = LocalPerceptionClient("smolvlm2", 18913)
    save_json(args.output / "model_identity.json", client.healthcheck())
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    records = []
    for number, rgba in enumerate(
        [[0.8, 0.1, 0.1, 1], [0.1, 0.2, 0.8, 1], [0.1, 0.8, 0.1, 1]], 1
    ):
        directory = args.output / f"case-{number}"
        directory.mkdir()
        plant = BulletManipulationPlant(object_between_fingers=True)
        try:
            sim = plant.sim
            sim.changeVisualShape(plant.object_body, -1, rgbaColor=rgba)
            center = np.array(plant.current["object"]["pose"][:3])
            view = sim.computeViewMatrix(
                (center + [0.08, -0.12, 0.1]).tolist(), center.tolist(), [0, 0, 1]
            )
            projection = sim.computeProjectionMatrixFOV(45, 1, 0.02, 3)
            captured_at_s = time.time()
            image = sim.getCameraImage(
                256,
                256,
                viewMatrix=view,
                projectionMatrix=projection,
                renderer=sim.ER_TINY_RENDERER,
                flags=sim.ER_SEGMENTATION_MASK_OBJECT_AND_LINKINDEX,
            )
            rgb = np.asarray(image[2], dtype=np.uint8).reshape(256, 256, 4)[:, :, :3]
            segmentation = np.asarray(image[4]).reshape(256, 256)
            mask = (segmentation & ((1 << 24) - 1)) == plant.object_body
            Image.fromarray(rgb).save(directory / "scene.png")
            Image.fromarray(mask.astype(np.uint8) * 255).save(
                directory / "reference_mask.png"
            )
            y, x = np.where(mask)
            if not len(x):
                raise ValueError("Object is not visible to the actual camera")
            x1, x2 = max(0, int(x.min()) - 6), min(256, int(x.max()) + 7)
            y1, y2 = max(0, int(y.min()) - 6), min(256, int(y.max()) + 7)
            crop = rgb[y1:y2, x1:x2]
            Image.fromarray(crop).save(directory / "crop.png")
            truth = hsv_truth(rgb, mask)
            inputs = {
                "crop_ref": str(directory / "crop.png"),
                "object_id": plant.object_id,
                "attribute_keys": ["color"],
                "candidate_values": {
                    "color": [
                        "red",
                        "blue",
                        "green",
                        "yellow",
                        "white",
                        "black",
                        "gray",
                        "unknown",
                    ]
                },
                "verification_profile_ref": "profile://catalog64/rendered-color-v1",
            }
            save_json(
                directory / "protocol.json",
                {
                    "inputs": inputs,
                    "object_rgba": rgba,
                    "truth": truth,
                    "captured_at_s": captured_at_s,
                    "crop_xyxy": [x1, y1, x2, y2],
                    "crop_source": (
                        "native rendered segmentation used only to supply "
                        "the requested crop"
                    ),
                    "model_receives": (
                        "RGB crop and color candidates; "
                        "no shader, mask or reference color"
                    ),
                    "plant": plant.model_identity(),
                },
            )
            runtime = SkillRuntime(
                registry, event_sink=JsonlEventSink(directory / "runtime_events.jsonl")
            )
            runtime.register_guard("default", AtomicSemanticGuard())
            contract = registry.resolve("P06")
            env = Molmo2AttributeEnvironment(
                client, model_version="ModelScope SmolVLM2-500M-Video-Instruct"
            )
            runtime.register_backend(
                contract.executor.adapter_key, SmallVLMAttributeBackend()
            )
            runtime.register_environment("small-vlm", env)
            runtime.register_verifier(
                contract.verifier.adapter_key,
                ReferenceVerifier(ClassifyObjectAttributesVerifier(), truth),
            )
            call_id = reserve_skill_call(args.budget)
            result = runtime.execute(
                "P06",
                inputs,
                context=ExecutionContext(
                    episode_id=f"{args.output.name}:case-{number}",
                    capabilities=frozenset(contract.requires_capabilities),
                ),
                version_constraint="==2.2.0",
                environment_key="small-vlm",
            )
            row = {
                "skill": "P06",
                "call_id": call_id,
                "case": number,
                "status": result.status.value,
                "result": result.to_dict(),
            }
            records.append(row)
            save_json(directory / "result.json", row)
            save_json(directory / "model_exchange.json", client.last_exchange)
            print(
                json.dumps(
                    {
                        "skill": "P06",
                        "case": number,
                        "status": result.status.value,
                        "outputs": result.to_dict()["outputs"],
                    }
                ),
                flush=True,
            )
        finally:
            plant.close()
        save_json(args.output / "partial_summary.json", {"records": records})
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "scope": (
                "color-only controlled rendered scenes, candidate-match confidence, "
                "actual model forward passes"
            ),
        },
    )


if __name__ == "__main__":
    main()
