"""Cross-check a P12 invocation and its same-sample RGB gripper visibility."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from capture_followup_rgb import geom_mask, rgb_segmentation
from followup_support import ProbeSession, reserve_skill_call, save_json, state_inputs
from PIL import Image
from run_followup_perception import supported_point

from atomic_skill_backends.perception_client import LocalPerceptionClient
from atomic_skill_backends.simulator_reference import SimulatorReferenceVerifier
from atomic_skill_backends.state_backend import RoboCasaStateEnvironment
from omni_atomic_skills import VerificationResult, VerificationVerdict


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--molmo2-port", type=int, default=18902)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    client = LocalPerceptionClient("molmo2", args.molmo2_port)
    save_json(
        args.output / "protocol.json",
        {
            "seeds": [3, 4, 5],
            "frames": ["robot0_base", "world"],
            "contract_version": "2.2.0",
            "same_invocation_finalize": True,
            "max_age_ms": 5000,
            "query": "robot gripper",
            "point_tolerance_px": [0, 3, 8],
            "verdict_point_tolerance_px": 3,
            "model": client.healthcheck(),
            "ground_truth_passed_to_model": False,
            "visual_scope": (
                "visible gripper location in RGB; no 6D pose or aperture measurement"
            ),
            "visual_6d_pose_verified": False,
            "visual_gripper_qpos_verified": False,
            "independent_physical_sensor": False,
        },
    )
    records = []
    for seed in [3, 4, 5]:
        session = None
        try:
            session = ProbeSession(
                args.project,
                args.output / f"seed-{seed}",
                args.budget,
                seed=seed,
                deterministic_initialization=True,
            )
            oracle = SimulatorReferenceVerifier(
                lambda session=session: session.reference,
                lambda session=session: session.trajectory,
            )
            environment = RoboCasaStateEnvironment(
                observation_provider=lambda invocation, context, session=session: (
                    session.begin()
                ),
                sample_metadata_provider=lambda session=session: session.metadata,
            )
            for frame in ["robot0_base", "world"]:
                session.step(session.zero_action)
                call_id = reserve_skill_call(args.budget)
                inputs = {**state_inputs(frame), "max_age_ms": 5000}
                invocation = session.runtime.prepare(
                    "P12", inputs, context=session.context, version_constraint="==2.2.0"
                )
                observation = environment.execute(invocation, session.context)
                reference = dict(session.reference)
                rgb, segmentation, alignment = rgb_segmentation(
                    session, "robot0_agentview_left"
                )
                robot = session.simulator.robots[0]
                mask, geoms = geom_mask(
                    session.simulator,
                    segmentation,
                    robot.gripper[robot.arms[0]].root_body,
                )
                prefix = f"call-{call_id}"
                Image.fromarray(rgb).save(session.output / (prefix + "-rgb.png"))
                Image.fromarray(mask.astype(np.uint8) * 255).save(
                    session.output / (prefix + "-gripper-gt.png")
                )
                response, model_error = None, None
                try:
                    response = client.analyze(
                        {"video.robot0_agentview_left": rgb},
                        queries=["robot gripper"],
                        session_id=session.episode_id,
                        frame_index=call_id,
                    )
                except Exception as error:
                    model_error = f"{type(error).__name__}: {error}"
                base = oracle.verify(
                    session.runtime.registry.resolve("P12"),
                    invocation,
                    observation,
                    session.context,
                )
                entities = [] if response is None else response["entities"]
                scores = {
                    str(radius): {
                        "supported_points": sum(
                            supported_point(mask, p["point_xy"], radius)
                            for p in entities
                        ),
                        "points": len(entities),
                    }
                    for radius in [0, 3, 8]
                }
                visible = bool(mask.any())
                visual_passed = (
                    visible
                    and bool(entities)
                    and scores["3"]["supported_points"] == len(entities)
                    and not (response or {}).get("undecoded_coordinate_answers")
                )
                verdict = (
                    base.verdict
                    if base.verdict is not VerificationVerdict.PASSED
                    else VerificationVerdict.PASSED
                    if visual_passed
                    else VerificationVerdict.INCONCLUSIVE
                )
                verification = VerificationResult(
                    verdict=verdict,
                    reason=base.reason
                    if base.verdict is not VerificationVerdict.PASSED
                    else "Raw state agrees and model point supports visible gripper"
                    if visual_passed
                    else "Raw state agrees; RGB gripper cross-check is incomplete",
                    verifier_key="same_sample_p12_raw_and_rgb_v1",
                    independent=True,
                    criteria={
                        "raw_state": base.to_dict(),
                        "rgb_sample_id": reference["sample_id"],
                        "alignment": alignment,
                        "gripper_geom_ids": geoms,
                        "point_scores_by_tolerance_px": scores,
                        "visual_6d_pose_verified": False,
                        "visual_gripper_qpos_verified": False,
                        "independent_physical_sensor": False,
                        "visual_passed": visual_passed,
                    },
                    metrics={
                        **base.metrics,
                        "visible_gripper_pixels": float(mask.sum()),
                        "visual_supported_points_3px": float(
                            scores["3"]["supported_points"]
                        ),
                        "visual_total_points": float(len(entities)),
                    },
                )
                result = session.runtime.finalize(
                    invocation,
                    observation,
                    context=session.context,
                    verification=verification,
                )
                record = {
                    "seed": seed,
                    "frame": frame,
                    "call_id": call_id,
                    "inputs": inputs,
                    "result": result.to_dict(),
                    "reference": reference,
                    "image_ref": str(session.output / (prefix + "-rgb.png")),
                    "mask_ref": str(session.output / (prefix + "-gripper-gt.png")),
                    "model_response": response,
                    "model_error": model_error,
                    "visual_passed": visual_passed,
                    "raw_state_verdict": base.verdict.value,
                    "finalized_at_s": time.time(),
                }
                records.append(record)
                save_json(session.output / (prefix + ".json"), record)
                save_json(args.output / "partial_summary.json", {"records": records})
                print(
                    json.dumps(
                        {
                            "seed": seed,
                            "frame": frame,
                            "status": result.status.value,
                            "visible_pixels": int(mask.sum()),
                            "visual_passed": visual_passed,
                        }
                    ),
                    flush=True,
                )
        finally:
            if session is not None:
                session.close()
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "expected_calls": 6,
            "completed_calls": len(records),
            "raw_state_passed": sum(
                r["raw_state_verdict"] == "passed" for r in records
            ),
            "rgb_gripper_crosschecks_passed": sum(r["visual_passed"] for r in records),
            "full_visual_6d_verifications": 0,
        },
    )


if __name__ == "__main__":
    main()
