"""Rejudge saved trajectories without changing runtime logs or making requests."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from followup_support import save_json
from run_followup_motion import control_behavior_correct

from atomic_skill_backends.simulator_reference import SimulatorReferenceVerifier
from atomic_skill_backends.verifiers import ReadRobotStateVerifier
from omni_atomic_skills import ExecutionObservation, SkillRegistry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    rows = []
    summaries = {}
    for phase in ["motion_pilot_r1", "motion_coverage_g0_r1", "motion_coverage_g5_r1"]:
        summary_path = args.batch / phase / "summary.json"
        source = json.loads(summary_path.read_text())
        specs = {s["id"]: s for s in source["protocol"]["cases"]}
        phase_rows = []
        for original in source["records"]:
            row = {
                "phase": phase,
                "seed": original["seed"],
                "case": original["case"],
                "skill": original["skill"],
                "control": original["control"],
                "original_runtime_status": original["status"],
                "original_verification": original.get("verification"),
            }
            directory = args.batch / phase / original["artifact_directory"]
            calls = [json.loads(p.read_text()) for p in directory.glob("call-*.json")]
            calls = [
                c
                for c in calls
                if c.get("result", {}).get("skill_ref", "").split("@")[0]
                == row["skill"]
            ]
            call = max(calls, key=lambda c: c["call_id"])
            result = call["result"]
            row.update(
                call_id=call["call_id"],
                artifact_directory=str(directory),
                original_finished_at=result["finished_at"],
            )
            observation = ExecutionObservation(**result["observation"])
            if observation.environment_executed:
                trajectory = call["raw_trajectory"]
                verifier = SimulatorReferenceVerifier(
                    lambda trajectory=trajectory: trajectory[-1],
                    lambda trajectory=trajectory: trajectory,
                )
                verification_time = datetime.fromisoformat(
                    result["finished_at"].replace("Z", "+00:00")
                ).timestamp()
                verifier.primary["P12"] = ReadRobotStateVerifier(
                    clock=lambda verification_time=verification_time: verification_time
                )
                verification = verifier.verify(
                    registry.resolve(row["skill"]),
                    SimpleNamespace(inputs=call["inputs"]),
                    observation,
                    None,
                )
                row.update(
                    recomputed_verdict=verification.verdict.value,
                    recomputed_verification=verification.to_dict(),
                    criterion_passed=verification.verdict.value == "passed",
                )
            else:
                row.update(
                    recomputed_verdict="not_run",
                    recomputed_verification=result["verification"],
                    criterion_passed=False,
                )
            if row["control"]:
                checked = {**original, "verification": row["recomputed_verification"]}
                row["behavior_correct"] = control_behavior_correct(
                    specs[row["case"]], checked
                )
            else:
                row["behavior_correct"] = row["criterion_passed"]
            phase_rows.append(row)
        positive = [r for r in phase_rows if not r["control"]]
        controls = [r for r in phase_rows if r["control"]]
        summaries[phase] = {
            "source_sha256": sha256(summary_path.read_bytes()).hexdigest(),
            "positive_count": len(positive),
            "recomputed_positive_passed": sum(r["criterion_passed"] for r in positive),
            "control_count": len(controls),
            "strict_controls_correct": sum(r["behavior_correct"] for r in controls),
            "original_runtime_counts": dict(
                Counter(r["original_runtime_status"] for r in phase_rows)
            ),
            "changed_verdicts": [
                {
                    "seed": r["seed"],
                    "case": r["case"],
                    "original": r["original_verification"]["verdict"],
                    "recomputed": r["recomputed_verdict"],
                }
                for r in phase_rows
                if r["original_verification"]["verdict"] != r["recomputed_verdict"]
                and r["recomputed_verdict"] != "not_run"
            ],
        }
        rows.extend(phase_rows)
    save_json(
        args.output / "summary.json",
        {
            "records": rows,
            "phases": summaries,
            "verifier_sha256": sha256(
                (
                    args.project / "src/atomic_skill_backends/simulator_reference.py"
                ).read_bytes()
            ).hexdigest(),
            "evaluation_clock": (
                "Original invocation finished_at; no restamping old captures"
            ),
            "new_sdk_calls": 0,
            "new_api_requests": 0,
            "new_model_requests": 0,
            "original_runtime_logs_modified": False,
        },
    )
    print(json.dumps(summaries, ensure_ascii=False))


if __name__ == "__main__":
    main()
