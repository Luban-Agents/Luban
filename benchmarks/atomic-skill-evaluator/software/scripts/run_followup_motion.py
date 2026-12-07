"""Run frozen follow-up state and motion cases; preserve every failure."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np
from followup_support import ProbeSession, motion_inputs, save_json, state_inputs


def cases(suite: str):
    pilot = [
        {"id": "p12-base", "skill": "P12"},
        {"id": "p12-world", "skill": "P12", "frame": "world"},
        {"id": "p12-stale", "skill": "P12", "fault": "stale", "control": True},
        {"id": "p12-corrupt", "skill": "P12", "fault": "corrupt", "control": True},
        {
            "id": "p12-unsupported",
            "skill": "P12",
            "fault": "unsupported",
            "control": True,
        },
        {
            "id": "p12-frame",
            "skill": "P12",
            "frame": "unresolved_frame",
            "control": True,
        },
    ]
    for axis in range(3):
        direction = [0, 0, 0]
        direction[axis] = 1
        pilot.append({"id": f"m01-axis{axis}", "skill": "M01", "direction": direction})
        pilot.append({"id": f"m03-axis{axis}", "skill": "M03", "axis": direction})
    pilot.extend(
        [
            {"id": "m02-square", "skill": "M02"},
            {"id": "m04-pose", "skill": "M04"},
            {
                "id": "m01-low-budget",
                "skill": "M01",
                "distance": 0.1,
                "max_steps": 2,
                "control": True,
            },
            {"id": "m01-frame", "skill": "M01", "frame_id": "world", "control": True},
        ]
    )
    if suite == "pilot":
        return pilot
    coverage = pilot[:2]
    for axis in range(3):
        for sign in [-1, 1]:
            direction = [0, 0, 0]
            direction[axis] = sign
            for distance in [0.02, 0.06, 0.1]:
                coverage.append(
                    {
                        "id": f"m01-a{axis}-s{sign}-d{distance}",
                        "skill": "M01",
                        "direction": direction,
                        "distance": distance,
                    }
                )
            for angle in [0.25, 0.5]:
                coverage.append(
                    {
                        "id": f"m03-a{axis}-s{sign}-r{angle}",
                        "skill": "M03",
                        "axis": direction,
                        "angle": angle,
                    }
                )
    coverage.extend(
        [
            {"id": "m02-square", "skill": "M02"},
            {
                "id": "m02-zigzag",
                "skill": "M02",
                "waypoints": [[0.04, 0.02, 0], [-0.02, 0.03, 0.02], [0, 0, 0]],
            },
            *[
                {
                    "id": f"m04-sign{sign}",
                    "skill": "M04",
                    "angle": sign * 0.4,
                    "delta": [sign * 0.05, sign * 0.02, 0.02],
                }
                for sign in [-1, 1]
            ],
        ]
    )
    return coverage


def control_behavior_correct(spec, record):
    if record.get("status") != "failed":
        return False
    if spec["id"] in {"p12-frame", "m01-frame"}:
        return record.get("error_code") == "FRAME_UNRESOLVED"
    if spec.get("fault") == "unsupported":
        return record.get("error_code") == "CAPABILITY_UNAVAILABLE"
    verification = record.get("verification", {})
    if spec.get("fault") == "stale":
        return "样本年龄" in verification.get("reason", "")
    if spec.get("fault") == "corrupt":
        return (
            verification.get("metrics", {}).get("reference_ee_pose_position_error_m", 0)
            > 0.01
        )
    if spec["id"] == "m01-low-budget":
        return verification.get("metrics", {}).get(
            "reference_position_error_m", 0
        ) > spec.get("tolerance", 0.004)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    parser.add_argument("--suite", choices=["pilot", "coverage"], default="pilot")
    parser.add_argument("--case", action="append")
    parser.add_argument("--initial-offset", type=float, nargs=3, default=[0, 0, 0])
    parser.add_argument("--rotation-position-feedback", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    specs = [
        spec for spec in cases(args.suite) if not args.case or spec["id"] in args.case
    ]
    if not specs:
        raise ValueError("No cases selected")
    protocol = {
        "suite": args.suite,
        "cases": specs,
        "seeds": args.seeds,
        "contract_version": "2.2.0",
        "gpu": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "initial_offset_m": args.initial_offset,
        "rotation_position_feedback": args.rotation_position_feedback,
        "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "oracle_sha256": sha256(
            (
                args.project / "src/atomic_skill_backends/simulator_reference.py"
            ).read_bytes()
        ).hexdigest(),
        "unified_imported": any(
            name.startswith("luban") for name in sys.modules
        ),
    }
    save_json(args.output / "protocol.json", protocol)
    records = []
    infrastructure_streak = 0
    for seed in args.seeds:
        for spec in specs:
            start = time.monotonic()
            name = f"seed-{seed}-{spec['id']}"
            session = None
            record = {
                "seed": seed,
                "case": spec["id"],
                "skill": spec["skill"],
                "control": spec.get("control", False),
                "status": "infrastructure_error",
            }
            print("START", name, flush=True)
            try:
                session = ProbeSession(
                    args.project,
                    args.output / name,
                    args.budget,
                    seed=seed,
                    max_steps=spec.get("max_steps", 240),
                    hold_position_during_rotation=args.rotation_position_feedback,
                )
                if any(args.initial_offset):
                    offset = np.asarray(args.initial_offset, dtype=float)
                    setup = motion_inputs(
                        {
                            "skill": "M01",
                            "direction": offset.tolist(),
                            "distance": float(np.linalg.norm(offset)),
                        },
                        session.reference,
                    )
                    setup_result = session.execute("M01", setup)
                    record["setup_result"] = setup_result.to_dict()
                    if not setup_result.success:
                        raise ValueError("Initial-state offset did not verify")
                save_json(
                    session.output / "case_initial_reference.json", session.reference
                )
                if spec["skill"] == "P12":
                    inputs = state_inputs(spec.get("frame", "robot0_base"))
                    if spec.get("fault") == "stale":
                        session.metadata = {
                            **session.metadata,
                            "captured_at_s": session.metadata["captured_at_s"] - 2,
                        }
                    elif spec.get("fault") == "corrupt":
                        session.observation["state.end_effector_position_relative"] = (
                            session.observation["state.end_effector_position_relative"]
                            + [0.02, 0, 0]
                        )
                    elif spec.get("fault") == "unsupported":
                        inputs["fields"] = ["joint_effort"]
                else:
                    inputs = motion_inputs(spec, session.reference)
                result = session.execute(spec["skill"], inputs)
                record.update(
                    status=result.status.value,
                    error_code=result.error_code,
                    verification=result.verification.to_dict(),
                    outputs=dict(result.outputs),
                    behavior_correct=(
                        not result.success if record["control"] else result.success
                    ),
                    executed_control_steps=len(session.actions),
                    artifact_directory=name,
                )
                if record["control"]:
                    record["behavior_correct"] = control_behavior_correct(spec, record)
                infrastructure_streak = (
                    infrastructure_streak + 1
                    if result.status.value == "infrastructure_error"
                    else 0
                )
            except Exception as error:
                record.update(
                    error=f"{type(error).__name__}: {error}", behavior_correct=False
                )
                infrastructure_streak += 1
                directory = args.output / name
                directory.mkdir(exist_ok=True)
                save_json(directory / "exception.json", record)
            finally:
                if session is not None:
                    session.close()
            record["wall_time_s"] = time.monotonic() - start
            records.append(record)
            save_json(
                args.output / "partial_summary.json",
                {"protocol": protocol, "records": records},
            )
            print(
                json.dumps(
                    {
                        k: record[k]
                        for k in ["seed", "case", "status", "behavior_correct"]
                    }
                ),
                flush=True,
            )
            if infrastructure_streak >= 3:
                break
        if infrastructure_streak >= 3:
            break
    positives = [record for record in records if not record["control"]]
    controls = [record for record in records if record["control"]]
    summary = {
        "protocol": protocol,
        "records": records,
        "expected_cases": len(specs) * len(args.seeds),
        "completed_cases": len(records),
        "positive_count": len(positives),
        "positive_passed": sum(
            record.get("behavior_correct", False) for record in positives
        ),
        "control_count": len(controls),
        "controls_correct": sum(
            record.get("behavior_correct", False) for record in controls
        ),
        "status_counts": dict(Counter(record["status"] for record in records)),
        "termination_reason": "infrastructure_streak"
        if infrastructure_streak >= 3
        else "completed",
    }
    save_json(args.output / "summary.json", summary)
    print(
        json.dumps(
            {k: v for k, v in summary.items() if k not in {"protocol", "records"}}
        ),
        flush=True,
    )
    return 2 if infrastructure_streak >= 3 else 0


if __name__ == "__main__":
    raise SystemExit(main())
