import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--output", type=Path)
    a.add_argument("--seed-start", type=int, default=900)
    a.add_argument("--skill", action="append", default=[])
    args = a.parse_args()
    r = args.root
    s = r / "source"
    o = args.output or r / "ground50"
    o.mkdir(exist_ok=False)

    def trial(seed):
        env = dict(
            os.environ,
            PYTHONPATH=str(s / "src"),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        cmd = [
            os.environ["ATOMIC_NATIVE_PYTHON"],
            str(s / "scripts/run_catalog_ground.py"),
            "--project",
            str(s),
            "--output",
            str(o / f"seed-{seed}"),
            "--budget",
            str(r / "skill_budget.json"),
            "--seed",
            str(seed),
        ]
        for skill in args.skill:
            cmd.extend(["--skill", skill])
        with (o / f"seed-{seed}.log").open("w") as f:
            q = subprocess.run(
                cmd, cwd=s, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=600
            )
        return {"seed": seed, "returncode": q.returncode}

    rows = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for f in as_completed(
            [
                pool.submit(trial, seed)
                for seed in range(args.seed_start, args.seed_start + 50)
            ]
        ):
            rows.append(f.result())
            (o / "queue_status.json").write_text(
                json.dumps({"completed": len(rows), "total": 50, "jobs": rows})
            )
            print(json.dumps(rows[-1]), flush=True)
    (o / "done.json").write_text(json.dumps({"completed": len(rows), "total": 50}))


if __name__ == "__main__":
    main()
