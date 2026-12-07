"""Fixed trial queue with separate outputs and bounded simulation concurrency."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse, json, os, subprocess, time


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--trials", type=int, default=50)
    p.add_argument("--workers", type=int, default=6)
    a = p.parse_args()
    r = a.root
    s = r / "source"
    out = r / "native50"
    out.mkdir(exist_ok=False)
    jobs = []
    groups = [
        ("tools", "run_catalog_tools.py", ["--skill", "T04"]),
        ("flight", "run_catalog_flight.py", ["--skill", "F07"]),
        ("panda", "run_catalog_panda.py", ["--skill", "G09"]),
        ("rgbd", "run_catalog_rgbd.py", []),
        ("ground", "run_catalog_ground.py", ["--skill", "N05", "--skill", "M09"]),
    ]
    for n, script, args in groups:
        for i in range(a.trials):
            jobs.append((n, i, script, args))

    def call(job):
        n, i, script, args = job
        dest = out / n / f"trial-{i:03d}"
        env = dict(
            os.environ,
            PYTHONPATH=str(s / "src"),
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            MUJOCO_GL="egl",
            MUJOCO_EGL_DEVICE_ID="4",
        )
        cmd = [
            os.environ["ATOMIC_NATIVE_PYTHON"],
            str(s / "scripts" / script),
            "--project",
            str(s),
            "--output",
            str(dest),
            "--budget",
            str(r / "skill_budget.json"),
            *args,
        ]
        t = time.monotonic()
        with (out / (n + f"-{i:03d}.log")).open("w") as f:
            try:
                q = subprocess.run(
                    cmd, cwd=s, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=600
                )
                row = {
                    "group": n,
                    "trial": i,
                    "returncode": q.returncode,
                    "duration_s": time.monotonic() - t,
                }
            except Exception as e:
                row = {
                    "group": n,
                    "trial": i,
                    "error": str(e),
                    "duration_s": time.monotonic() - t,
                }
        return row

    rows = []
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        pending = [pool.submit(call, j) for j in jobs]
        for f in as_completed(pending):
            row = f.result()
            rows.append(row)
            (out / "queue_status.json").write_text(
                json.dumps(
                    {"completed": len(rows), "total": len(jobs), "jobs": rows}, indent=2
                )
            )
            print(json.dumps(row), flush=True)
    (out / "done.json").write_text(
        json.dumps({"completed": len(rows), "total": len(jobs)})
    )


if __name__ == "__main__":
    main()
