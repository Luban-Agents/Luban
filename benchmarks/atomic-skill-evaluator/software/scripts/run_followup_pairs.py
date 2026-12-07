"""Freeze, execute and audit real M03 baseline/candidate pairs."""

from __future__ import annotations

import argparse
import json
import os
import shutil
from hashlib import sha256
from pathlib import Path

import numpy as np
from followup_support import ProbeSession, motion_inputs, save_json
from run_followup_motion import cases

from atomic_skill_backends.simulator_reference import rotation_error
from omni_atomic_skills import SkillRegistry
from omni_atomic_skills.evolution import (
    EvaluationRecord,
    EvolutionController,
    EvolutionStore,
    ExecutionEvent,
    PromotionPolicy,
    aggregate_paired_evaluations,
)

CANDIDATE_ID = "m03-position-feedback-20261003-v1"
TASK_IDS = [
    "m03-a1-s-1-r0.5",
    "m03-a0-s1-r0.5",
    "m03-a1-s1-r0.5",
    "m03-a2-s-1-r0.5",
    "m03-a2-s1-r0.5",
]
SOURCE_FILES = [
    "scripts/run_followup_pairs.py",
    "scripts/run_followup_motion.py",
    "scripts/probe_pair_initial_state.py",
    "scripts/followup_support.py",
    "src/atomic_skill_backends/ee_motion_backend.py",
    "src/atomic_skill_backends/simulator_reference.py",
    "src/atomic_skill_backends/state_backend.py",
    "src/atomic_skill_backends/verifiers.py",
    "src/atomic_skill_backends/guards.py",
    "src/omni_atomic_skills/runtime.py",
    "src/omni_atomic_skills/evolution.py",
    "catalogs/v2.2/atomic_skills.json",
]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def source_hashes(project):
    return {
        name: sha256((project / name).read_bytes()).hexdigest() for name in SOURCE_FILES
    }


def freeze(args):
    initial_probe = json.loads(args.initial_state_probe.read_text())
    if (
        not initial_probe["passed"]
        or initial_probe.get("strategy") != "shared_snapshot"
    ):
        raise ValueError("Common snapshot repeatability probe did not pass")
    for name, expected in initial_probe["source_hashes"].items():
        if sha256((args.project / name).read_bytes()).hexdigest() != expected:
            raise ValueError("Initial-state probe source has changed")
    args.output.mkdir(parents=True, exist_ok=False)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    controller = EvolutionController(
        EvolutionStore(args.output / "evolution.jsonl"),
        contract_resolver=registry.resolve,
        proposal_only=True,
    )
    gains = {
        "rotation_position_feedback_enabled": True,
        "rotation_position_feedback_deadband_m": 0.002,
    }
    proposal = {"config_delta": {"controller_gains": gains}}
    events = []
    source = json.loads(args.source.read_text())
    for row in source["records"]:
        if (
            row["case"] != TASK_IDS[0]
            or row.get("control")
            or row["status"] != "failed"
        ):
            continue
        if not row["verification"]["independent"]:
            raise ValueError("Candidate source failure was not independently verified")
        event = ExecutionEvent(
            event_id=f"generation-seed-{row['seed']}-{row['case']}",
            episode_id=f"{args.source.parent.name}:seed-{row['seed']}-{row['case']}",
            identity=f"generation:seed-{row['seed']}:{row['case']}",
            skill_id="M03",
            version_id="M03@2.2.0-baseline",
            outcome="failure",
            verifier_confirmed=True,
            metrics=row["verification"]["metrics"],
            evidence=(
                str(args.source),
                str(args.source.parent / row["artifact_directory"]),
            ),
            payload={
                "verification": row["verification"],
                "control": False,
                "seed": row["seed"],
            },
        )
        controller.record_execution(event)
        events.append(event)
    if not events:
        raise ValueError("No eligible real failure found")
    capsule = controller.create_capsule(
        skill_id="M03",
        summary="Negative y rotation 0.5rad exceeds position hold in real simulation.",
        source_event_ids=[event.event_id for event in events],
        failure_signature="rotation_position_drift",
        diagnosis={"cause": "Rotation command has no starting-position feedback"},
        proposed_change=proposal,
        context={
            "scope": "shared-simulator raw-state verification",
            "physical_robot": False,
        },
    )
    baseline = {
        "controller_gains": {**gains, "rotation_position_feedback_enabled": False}
    }
    candidate = {"controller_gains": gains}
    hashes = source_hashes(args.project)
    protocol = {
        "candidate_id": CANDIDATE_ID,
        "parent_version_id": "M03@2.2.0-baseline",
        "contract_version": "2.2.0",
        "configs": {"baseline": baseline, "candidate": candidate},
        "tasks": [spec for spec in cases("coverage") if spec["id"] in TASK_IDS],
        "development_rounds": {"1": list(range(10, 15)), "2": list(range(15, 20))},
        "held_out_rounds": {"3": list(range(20, 25)), "4": list(range(25, 30))},
        "generation_seeds": [event.payload["seed"] for event in events],
        "generation_source": str(args.source),
        "generation_source_sha256": sha256(args.source.read_bytes()).hexdigest(),
        "initial_offsets_m": [[0.02, 0.01, 0], [-0.02, 0.015, 0.01]],
        "arm_order": "SHA256(identity) parity; common input restored in both arms",
        "initialization_rng": (
            "Global RNGs seeded and SDK generator state reset in place; "
            "exact pairing uses a common snapshot"
        ),
        "initial_state_probe": str(args.initial_state_probe),
        "initial_state_probe_sha256": sha256(
            args.initial_state_probe.read_bytes()
        ).hexdigest(),
        "initial_state_pairing": (
            "Common real setup snapshot, XML, qpos/qvel/act, applied forces, "
            "control and solver warmstart restored in each fresh SDK episode"
        ),
        "max_steps": 240,
        "whole_episode_seconds": 300,
        "position_hold_tolerance_m": 0.012,
        "orientation_tolerance_rad": 0.04,
        "angular_speed_radps": 0.4,
        "non_regression": {
            "p95_duration_max_increase_s": 0.0,
            "new_external_contacts": 0,
        },
        "source_hashes": hashes,
        "code_version": digest(hashes),
        "verifier_version": hashes["src/atomic_skill_backends/simulator_reference.py"],
        "environment_version": (
            "rc311:robocasa-1.0.0:robosuite-1.5.2:mujoco-3.3.1:ScrubCuttingBoard"
        ),
        "promotion_policy": PromotionPolicy().to_dict(),
        "proposal_only": True,
        "visual_6d_pose_verified": False,
        "physical_robot": False,
    }
    protocol["protocol_id"] = digest(protocol)
    save_json(args.output / "protocol.json", protocol)
    for name in SOURCE_FILES:
        target = args.output / "source_snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.project / name, target)
    candidate_version = controller.propose_candidate(
        skill_id="M03",
        parent_version_id=protocol["parent_version_id"],
        proposal=proposal,
        source_capsule_ids=[capsule.capsule_id],
        generation_split_ids=["generation"],
        artifact_ref=str(args.output / "protocol.json"),
        artifact_builder_id="atomic-followup-config-freezer-v1",
        artifact_metadata={
            "protocol_id": protocol["protocol_id"],
            "source_hashes": hashes,
        },
        candidate_id=CANDIDATE_ID,
    )
    controller.start_shadow(candidate_version.candidate_id)
    print(
        json.dumps(
            {
                "candidate_id": CANDIDATE_ID,
                "state": "shadow",
                "protocol_id": protocol["protocol_id"],
            }
        )
    )


def run(args):
    protocol = json.loads((args.frozen / "protocol.json").read_text())
    if source_hashes(args.project) != protocol["source_hashes"]:
        raise ValueError("Execution source differs from frozen candidate")
    split = "development" if args.round in [1, 2] else "held_out"
    seeds = protocol[split + "_rounds"][str(args.round)]
    args.output.mkdir(parents=True, exist_ok=False)
    save_json(
        args.output / "protocol.json",
        {
            **protocol,
            "split_id": split,
            "round": args.round,
            "gpu": os.environ.get("CUDA_VISIBLE_DEVICES"),
        },
    )
    rows, evaluations, streak, mismatch_streak = [], [], 0, 0
    for seed in seeds:
        offset = protocol["initial_offsets_m"][seed % 2]
        for spec in protocol["tasks"]:
            identity = f"ScrubCuttingBoard:seed-{seed}:{spec['id']}:offset-{seed % 2}"
            order = ["baseline", "candidate"]
            if int(sha256(identity.encode()).hexdigest()[-1], 16) % 2:
                order.reverse()
            pair = []
            shared_initial = None
            for arm in order:
                print("START", identity, arm, flush=True)
                directory = args.output / f"seed-{seed}-{spec['id']}-{arm}"
                session = None
                row = {
                    "identity": identity,
                    "seed": seed,
                    "case": spec["id"],
                    "arm": arm,
                    "status": "infrastructure_error",
                    "artifact_directory": str(directory),
                }
                try:
                    session = ProbeSession(
                        args.project,
                        directory,
                        args.budget,
                        seed=seed,
                        hold_position_during_rotation=protocol["configs"][arm][
                            "controller_gains"
                        ]["rotation_position_feedback_enabled"],
                        deterministic_initialization=True,
                    )
                    if shared_initial is None:
                        initial = np.asarray(offset)
                        setup = session.execute(
                            "M01",
                            motion_inputs(
                                {
                                    "skill": "M01",
                                    "direction": offset,
                                    "distance": float(np.linalg.norm(initial)),
                                },
                                session.reference,
                            ),
                        )
                        row["setup_result"] = setup.to_dict()
                        if not setup.success:
                            raise ValueError("Pair starting-state setup did not verify")
                        shared_initial = session.export_initial_snapshot(
                            args.output / "shared_inputs", f"seed-{seed}-{spec['id']}"
                        )
                    session.restore_initial_snapshot(shared_initial)
                    row["shared_input_ref"] = str(
                        args.output / "shared_inputs" / f"seed-{seed}-{spec['id']}.json"
                    )
                    row["starting_reference"] = dict(session.reference)
                    row["starting_state"] = session.physics_snapshot()
                    result = session.execute(
                        "M03", motion_inputs(spec, session.reference)
                    )
                    row.update(
                        status=result.status.value,
                        result=result.to_dict(),
                        simulated_duration_s=result.outputs.get("duration_s", 0),
                        full_task_success_signal=session.reference[
                            "full_task_success_signal"
                        ],
                    )
                    if not result.verification.independent:
                        raise ValueError(
                            "Actual pair lacks independent raw-reference verification"
                        )
                    streak = 0
                except Exception as error:
                    row.update(
                        status="infrastructure_error",
                        error=f"{type(error).__name__}: {error}",
                    )
                    streak += 1
                finally:
                    if session is not None:
                        session.close()
                pair.append(row)
            starts = [r.get("starting_reference") for r in pair]
            comparable = all(starts)
            if comparable:
                comparable = bool(
                    np.linalg.norm(
                        np.array(starts[0]["ee_position_base_m"])
                        - np.array(starts[1]["ee_position_base_m"])
                    )
                    <= 1e-5
                    and rotation_error(
                        starts[0]["ee_rotation_base"], starts[1]["ee_rotation_base"]
                    )
                    <= 1e-4
                    and pair[0]["starting_state"]["state_sha256"]
                    == pair[1]["starting_state"]["state_sha256"]
                )
            if not comparable:
                mismatch_streak += 1
            else:
                mismatch_streak = 0
            for row in pair:
                row["same_start_verified"] = comparable
                verification = row.get("result", {}).get("verification", {})
                metrics = verification.get("metrics", {})
                status = row["status"]
                outcome = (
                    "success"
                    if status == "succeeded"
                    else "failure"
                    if status == "failed"
                    else "infrastructure_error"
                )
                if not comparable:
                    outcome = "invalid"
                evaluation = EvaluationRecord(
                    candidate_id=CANDIDATE_ID,
                    identity=identity,
                    arm=row["arm"],
                    outcome=outcome,
                    episode_id=Path(row["artifact_directory"])
                    .relative_to(args.budget.parent)
                    .as_posix(),
                    skill_id="M03",
                    version_id=protocol["parent_version_id"]
                    if row["arm"] == "baseline"
                    else CANDIDATE_ID,
                    code_version=protocol["code_version"],
                    config_version=digest(protocol["configs"][row["arm"]]),
                    environment_version=protocol["environment_version"],
                    verifier_version=protocol["verifier_version"],
                    protocol_id=protocol["protocol_id"],
                    split_id=split,
                    evaluation_round=args.round,
                    metrics={
                        **metrics,
                        "simulated_duration_s": float(
                            row.get("simulated_duration_s", 0)
                        ),
                    },
                    safety_violations=("new_external_contact",)
                    if metrics.get("new_external_robot_contact_pairs", 0) > 0
                    else (),
                    evidence=(row["artifact_directory"],),
                )
                row["evaluation"] = evaluation.to_dict()
                evaluations.append(evaluation)
                rows.append(row)
                save_json(
                    args.output / (Path(row["artifact_directory"]).name + ".json"), row
                )
                print(
                    json.dumps(
                        {
                            k: row[k]
                            for k in [
                                "seed",
                                "case",
                                "arm",
                                "status",
                                "same_start_verified",
                            ]
                        }
                    ),
                    flush=True,
                )
            save_json(
                args.output / "partial_summary.json",
                {
                    "records": rows,
                    "paired_summary": aggregate_paired_evaluations(
                        CANDIDATE_ID, evaluations
                    ).to_dict(),
                },
            )
            if streak >= 3 or mismatch_streak >= 3:
                break
        if streak >= 3 or mismatch_streak >= 3:
            break
    summary = {
        "records": rows,
        "expected_arms": len(seeds) * len(protocol["tasks"]) * 2,
        "completed_arms": len(rows),
        "paired_summary": aggregate_paired_evaluations(
            CANDIDATE_ID, evaluations
        ).to_dict(),
        "termination_reason": "initial_state_mismatch_streak"
        if mismatch_streak >= 3
        else "infrastructure_failure_streak"
        if streak >= 3
        else "completed",
    }
    save_json(args.output / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}), flush=True)
    return (
        0
        if len(rows) == summary["expected_arms"]
        and not summary["paired_summary"]["unpaired_identities"]
        else 2
    )


def audit(args):
    protocol = json.loads((args.frozen / "protocol.json").read_text())
    rows = []
    for path in args.summary:
        rows.extend(json.loads(path.read_text())["records"])
    records = [EvaluationRecord.from_dict(row["evaluation"]) for row in rows]
    details = {}
    duration_regression = False
    for split in ["development", "held_out"]:
        selected = [r for r in records if r.split_id == split]
        paired = aggregate_paired_evaluations(CANDIDATE_ID, selected)
        duration = {}
        for arm in ["baseline", "candidate"]:
            values = [
                r.metrics["simulated_duration_s"]
                for r in selected
                if r.arm.value == arm and r.pair_eligible
            ]
            duration[arm] = float(np.percentile(values, 95)) if values else None
        regression = (
            duration["candidate"] is None
            or duration["baseline"] is None
            or duration["candidate"]
            > duration["baseline"]
            + protocol["non_regression"]["p95_duration_max_increase_s"]
            + 1e-9
        )
        duration_regression |= regression
        details[split] = {
            "paired_summary": paired.to_dict(),
            "p95_duration_s": duration,
            "duration_non_regression_passed": not regression,
            "gate": PromotionPolicy().decide(paired).to_dict(),
        }
    controller = EvolutionController(
        EvolutionStore(args.frozen / "evolution.jsonl"), proposal_only=True
    )
    if controller.store.evaluations(CANDIDATE_ID):
        raise ValueError(
            "Audit already imported records; use a separate rescore artifact"
        )
    for record in records:
        if duration_regression and record.arm.value == "candidate":
            data = record.to_dict()
            data["regression_tags"] = [
                *data["regression_tags"],
                "p95_duration_regression",
            ]
            record = EvaluationRecord.from_dict(data)
        controller.record_evaluation(record)
    decision = controller.assess(CANDIDATE_ID)
    save_json(
        args.frozen / "assessment.json",
        {
            "splits": details,
            "combined_decision": decision.to_dict(),
            "catalog_promoted": False,
            "active_version": controller.store.active_version("M03"),
            "full_task_successes": sum(
                row.get("full_task_success_signal", False) for row in rows
            ),
            "actual_arms": len(rows),
        },
    )
    print(
        json.dumps(
            {
                "action": decision.action,
                "eligible": decision.eligible,
                "reason_codes": decision.reason_codes,
                "pairs": decision.summary.paired_count,
                "catalog_promoted": False,
            }
        )
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    freezing = sub.add_parser("freeze")
    freezing.add_argument("--source", type=Path, required=True)
    freezing.add_argument("--output", type=Path, required=True)
    freezing.add_argument("--initial-state-probe", type=Path, required=True)
    running = sub.add_parser("run")
    running.add_argument("--frozen", type=Path, required=True)
    running.add_argument("--output", type=Path, required=True)
    running.add_argument("--budget", type=Path, required=True)
    running.add_argument("--round", type=int, choices=[1, 2, 3, 4], required=True)
    auditing = sub.add_parser("audit")
    auditing.add_argument("--frozen", type=Path, required=True)
    auditing.add_argument("--summary", type=Path, action="append", required=True)
    args = parser.parse_args()
    return {"freeze": freeze, "run": run, "audit": audit}[args.mode](args)


if __name__ == "__main__":
    raise SystemExit(main())
