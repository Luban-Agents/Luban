"""Exercise every native family under each declared profile before formal runs."""

import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from evaluate_all import FIVE, SUITES, aggregate_round, read, save


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profiles", nargs="+", default=["clean", "mild", "moderate"])
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    package = Path(__file__).resolve().parents[2]
    project = package / "software"
    config = read(package / "environment/local_paths.json")
    args.output.mkdir(parents=True, exist_ok=False)
    targets = {
        x["id"]: x
        for x in read(project / "catalogs/v2.5/atomic_skills.json")["skills"]
        if x["id"] not in FIVE
    }
    versions = {
        x["id"] + "@" + x["version"]: x
        for file in (project / "catalogs").glob("*/atomic_skills.json")
        for x in read(file)["skills"]
    }
    outcomes = []
    for profile in args.profiles:
        root = args.output / profile
        root.mkdir()
        (root / "logs").mkdir()
        budget = root / "budget.json"
        save(budget, {"limit": 100000, "used": 0})
        jobs = []
        for family, script, runtime, extra, skills in SUITES:
            opts = list(extra)
            if family == "motion":
                opts += ["--seeds", "68000001"]
            if family == "ground":
                opts += ["--seed", "68000001"]
            jobs.append(
                {
                    "name": family,
                    "output": str(root / family),
                    "phase": "native",
                    "skills": skills,
                    "group": None,
                    "command": [
                        config["sdk_python" if runtime == "sdk" else "native_python"],
                        str(project / "scripts" / script),
                        "--project",
                        str(project),
                        "--output",
                        str(root / family),
                        "--budget",
                        str(budget),
                        *opts,
                    ],
                }
            )

        def run(job, profile=profile, root=root):
            env = dict(
                os.environ,
                PYTHONPATH=str(project / "src"),
                ATOMIC_ROBUSTNESS_PROFILE=profile,
                ATOMIC_TRIAL_SEED="68000001",
                ATOMIC_PERTURBATION_DIR=str(root / "perturbations" / job["name"]),
                OMP_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                CUDA_VISIBLE_DEVICES="0,1,2,3",
                MUJOCO_GL="egl",
                MUJOCO_EGL_DEVICE_ID="3",
            )
            with (root / "logs" / (job["name"] + ".log")).open("w") as log:
                result = subprocess.run(
                    job["command"],
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=1200,
                )
            return {
                "profile": profile,
                "family": job["name"],
                "returncode": result.returncode,
            }

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for future in as_completed([pool.submit(run, job) for job in jobs]):
                row = future.result()
                outcomes.append(row)
                save(
                    args.output / "status.json",
                    {"state": "running", "jobs_completed": outcomes},
                )
                print(json.dumps(row), flush=True)
        summary = aggregate_round(root, jobs, 1, targets, versions, [])
        counts = {
            "profile": profile,
            "expected_skills": len(targets),
            "executed": sum(s["executed"] for s in summary["skills"]),
            "passed": sum(s["passed"] for s in summary["skills"]),
        }
        print(json.dumps(counts), flush=True)
    save(
        args.output / "status.json",
        {"state": "completed", "formal_trials": False, "jobs_completed": outcomes},
    )


if __name__ == "__main__":
    main()
