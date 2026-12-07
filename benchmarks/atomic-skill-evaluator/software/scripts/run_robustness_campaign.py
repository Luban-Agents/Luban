"""Run the complete 64/25 catalogue under fixed disturbance conditions."""

import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

from evaluate_all import save


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=50)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--gpu-ids", type=int, nargs="+", default=[0, 1, 2, 3])
    parser.add_argument("--seed-start", type=int, default=75100000)
    parser.add_argument("--candidate-config", type=Path)
    parser.add_argument(
        "--profiles",
        nargs="+",
        choices=["clean", "mild", "moderate"],
        default=["clean", "mild", "moderate"],
    )
    args = parser.parse_args()
    from atomic_skill_backends.robustness import PROFILE_VERSION, PROFILES

    if args.trials < 50 or not 2 <= len(args.gpu_ids) <= 4:
        parser.error("Formal campaign requires at least 50 trials and two to four GPUs")
    args.output.mkdir(parents=True, exist_ok=False)
    save(
        args.output / "perturbation_definition.json",
        {
            "version": PROFILE_VERSION,
            "profiles": PROFILES,
            "dosing_mass_exemptions": (
                "eight calibrated one-gram pellets and calibrated scale tare; "
                "friction/damping and gate mass still vary"
            ),
        },
    )
    package = Path(__file__).resolve().parents[2]
    env = dict(
        os.environ,
        ATOMIC_ALLOWED_GPU_IDS=",".join(map(str, args.gpu_ids)),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    configuration = None
    if args.candidate_config:
        data = args.candidate_config.read_bytes()
        snapshot = args.output / "executor_configuration.json"
        snapshot.write_bytes(data)
        env["ATOMIC_CANDIDATE_CONFIG"] = str(snapshot.resolve())
        configuration = {
            "path": str(snapshot.resolve()),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    else:
        env.pop("ATOMIC_CANDIDATE_CONFIG", None)
    sources = {
        str(p.relative_to(package)): hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in [
            "software/src",
            "software/scripts",
            "software/catalogs",
            "calibration",
        ]
        for p in (package / folder).rglob("*")
        if p.is_file() and p.suffix in {".py", ".json"}
    }
    save(args.output / "source_manifest.json", sources)
    save(
        args.output / "protocol.json",
        {
            "profiles": args.profiles,
            "trials_per_item": args.trials,
            "skills": 64,
            "combinations": 25,
            "seed_start": args.seed_start,
            "executor_configuration": configuration,
            "gpu_ids": args.gpu_ids,
            "cpu_affinity": sorted(os.sched_getaffinity(0)),
            "workers": args.workers,
            "retries": 0,
            "wall_scope": "invocation prepare+execute+verify",
            "simulation_scope": (
                "actual environment physics clock delta; null when unavailable"
            ),
            "baseline_acceptance": (
                "each atomic >90%; each composite >=60%; fixed scoring thresholds"
            ),
        },
    )
    status = {"state": "running", "started_at_unix_s": time.time(), "conditions": []}
    save(args.output / "status.json", status)
    try:
        for profile in args.profiles:
            command = [
                sys.executable,
                str(package / "software/scripts/evaluate_all.py"),
                "--rounds",
                "1",
                "--trials",
                str(args.trials),
                "--workers",
                str(args.workers),
                "--profile",
                profile,
                "--seed-start",
                str(args.seed_start),
                "--gpu-ids",
                *map(str, args.gpu_ids),
                "--output",
                str(args.output / profile),
            ]
            status["active_profile"] = profile
            save(args.output / "status.json", status)
            start = time.monotonic()
            with (args.output / (profile + ".log")).open("w") as stream:
                proc = subprocess.Popen(
                    command, env=env, stdout=stream, stderr=subprocess.STDOUT
                )
                save(
                    args.output / "active_process.json",
                    {"pid": proc.pid, "command": command},
                )
                code = proc.wait()
            status["conditions"].append(
                {
                    "profile": profile,
                    "returncode": code,
                    "elapsed_wall_s": time.monotonic() - start,
                }
            )
            save(args.output / "status.json", status)
            if code not in {0, 1}:
                raise RuntimeError(
                    f"{profile} infrastructure failure; see retained condition log"
                )
        status.update(state="completed", finished_at_unix_s=time.time())
        save(args.output / "status.json", status)
    except Exception as error:
        status.update(state="error", error=f"{type(error).__name__}: {error}")
        save(args.output / "status.json", status)
        raise


if __name__ == "__main__":
    main()
