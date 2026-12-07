"""Fresh all-64 acceptance round and all declared native compositions."""

import argparse
import json
import os
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--native-python", required=True)
    a.add_argument("--sdk-python", required=True)
    a.add_argument("--trials", type=int, default=50)
    a.add_argument("--seed-start", type=int, default=2000)
    a.add_argument("--workers", type=int, default=4)
    a.add_argument("--gpu", type=int, default=0)
    a.add_argument("--dry-run", action="store_true")
    args = a.parse_args()
    project = args.project.resolve()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out / "logs").mkdir()
    budget = out / "skill_budget.json"
    budget.write_text(json.dumps({"limit": 100000, "used": 0}))
    jobs = []
    native = [
        (
            "panda",
            "run_catalog_panda.py",
            [],
            ["M05", "M11", "G01", "G03", "G09", "G10", "G11", "G12"],
        ),
        (
            "interaction",
            "run_catalog_interactions.py",
            [],
            ["I01", "I02", "I04", "I06", "I08", "I09", "I10", "I11", "I12"],
        ),
        (
            "mechanism",
            "run_catalog_mechanisms.py",
            [],
            ["A01", "A02", "A03", "A04", "A05", "A07"],
        ),
        ("tools", "run_catalog_tools.py", [], ["T04", "T08"]),
        ("hand", "run_catalog_hand.py", [], ["G04"]),
        ("grasp", "run_catalog_grasp_hand.py", [], ["G05"]),
        ("rgbd", "run_catalog_rgbd.py", [], ["P03", "P05", "P07"]),
        ("articulation", "run_catalog_articulation.py", [], ["P08"]),
        (
            "flight",
            "run_catalog_flight.py",
            [
                v
                for skill in [
                    "F01",
                    "F02",
                    "F03",
                    "F04",
                    "F05",
                    "F06",
                    "F07",
                    "F08",
                    "N04",
                ]
                for v in ["--skill", skill]
            ],
            ["F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "N04"],
        ),
        (
            "ground",
            "run_catalog_ground.py",
            [],
            ["N01", "N02", "N03", "M08", "M10", "N05", "N06"],
        ),
        ("gimbal", "run_catalog_gimbal.py", [], ["U01", "U02"]),
    ]
    sdk = [
        (
            "motion",
            "run_revision_motion.py",
            [],
            ["P12", "M01", "M02", "M03", "M04", "P10", "P11", "M06"],
        ),
        (
            "sdkext",
            "run_catalog_sdk_extensions.py",
            ["--skill", "M09", "--skill", "M12"],
            ["M09", "M12"],
        ),
    ]
    coverage = set()

    def job(name, script, python, output, extra, skills):
        jobs.append(
            {
                "name": name,
                "script": script,
                "python": python,
                "output": str(output),
                "extra": extra,
                "skills": skills,
            }
        )

    for family, script, extra, skills in native + sdk:
        coverage.update(skills)
        for trial in range(args.trials):
            seed = args.seed_start + trial
            opts = list(extra)
            if family == "ground":
                opts += ["--seed", str(seed)]
            if family == "motion":
                opts += ["--seeds", str(seed)]
            job(
                f"{family}-{trial:03d}",
                script,
                args.sdk_python
                if family in {"motion", "sdkext"}
                else args.native_python,
                out / "runs" / family / f"trial-{trial:03d}",
                opts,
                skills,
            )
    coverage.update(["P01", "P02", "P04", "P06", "P09"])
    job(
        "registered",
        "run_registered_perception.py",
        args.native_python,
        out / "runs/registered",
        ["--trials", str(args.trials), "--seed-start", str(args.seed_start)],
        ["P01", "P02", "P04", "P06", "P09"],
    )
    groups = [
        "grasp-force-hold",
        "grasp-pull",
        "grasp-lift-align-place",
        "grasp-lift-flip",
        "grasp-insert-extract",
        "gimbal-capture",
        "ground-map-region",
        "ground-move-stop",
        "gripper-width-hold",
        "flight-trajectory-yaw",
        "gripper-calibrate-adjust-test",
        "flight-hover-waypoint-yaw-hold",
    ]
    for group in groups:
        job(
            "composite-" + group,
            "run_native_compositions.py",
            args.native_python,
            out / "combinations" / group,
            ["--group", group, "--trials", str(args.trials)],
            [],
        )
    catalog = json.loads((project / "catalogs/v2.4/atomic_skills.json").read_text())
    expected = {x["id"] for x in catalog["skills"]}
    if coverage != expected:
        raise RuntimeError("Incomplete queue: " + str(expected - coverage))
    plan = {
        "project": str(project),
        "trials_per_skill": args.trials,
        "seeds": [args.seed_start, args.seed_start + args.trials - 1],
        "planned_atomic_ids": sorted(coverage),
        "composite_groups": groups + ["registered-detect-segment-color"],
        "jobs": jobs,
        "automatic_retries": 0,
        "historical_results_reused": False,
    }
    (out / "planned_jobs.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2)
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "jobs": len(jobs),
                    "skills": len(coverage),
                    "combinations": 13,
                    "dry_run": True,
                }
            )
        )
        return
    env = dict(
        os.environ,
        PYTHONPATH=str(project / "src"),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MUJOCO_GL="egl",
        MUJOCO_EGL_DEVICE_ID=str(args.gpu),
        CUDA_VISIBLE_DEVICES=str(args.gpu),
    )

    def call(j):
        command = [
            j["python"],
            str(project / "scripts" / j["script"]),
            "--project",
            str(project),
            "--output",
            j["output"],
            *j["extra"],
        ]
        if j["script"] not in {
            "run_native_compositions.py",
            "run_registered_perception.py",
        }:
            command += ["--budget", str(budget)]
        t = time.monotonic()
        with (out / "logs" / (j["name"] + ".log")).open("w") as log:
            try:
                r = subprocess.run(
                    command,
                    cwd=project,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=max(
                        900,
                        900 * args.trials
                        if j["name"].startswith("composite-")
                        else 900,
                    ),
                )
                row = {
                    "name": j["name"],
                    "returncode": r.returncode,
                    "duration_s": time.monotonic() - t,
                }
            except Exception as e:
                row = {
                    "name": j["name"],
                    "error": str(e),
                    "duration_s": time.monotonic() - t,
                }
        return row

    finished = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for f in as_completed([pool.submit(call, j) for j in jobs]):
            finished.append(f.result())
            (out / "queue_status.json").write_text(
                json.dumps(
                    {"completed": len(finished), "total": len(jobs), "jobs": finished},
                    indent=2,
                )
            )
            print(json.dumps(finished[-1]), flush=True)
    found = defaultdict(dict)

    def add(row, source):
        if row.get("control") or row.get("case") == "missing-sensor-control":
            return
        r = row.get("result", row)
        if "invocation_id" not in r:
            return
        id = r["skill_ref"].split("@")[0]
        found[id][r["invocation_id"]] = {"source": str(source), **r}

    for j in jobs:
        if not j["skills"]:
            continue
        directory = Path(j["output"])
        summary = directory / "summary.json"
        if summary.exists():
            for row in json.loads(summary.read_text()).get("records", []):
                add(row, summary)
        else:
            for p in directory.rglob("result.json"):
                add(json.loads(p.read_text()), p)
    rows = []
    for id in sorted(expected):
        cases = sorted(
            found[id].values(), key=lambda x: (x["started_at"], x["invocation_id"])
        )[: args.trials]
        good = sum(
            x["status"] == "succeeded"
            and x["verification"]["verdict"] == "passed"
            and x["verification"]["independent"]
            and x.get("observation", {}).get("environment_executed")
            and bool(x.get("outputs"))
            for x in cases
        )
        rows.append(
            {
                "id": id,
                "actual_attempted": len(cases),
                "required_attempts": args.trials,
                "passed": good,
                "rate": good / args.trials,
                "meets_target": len(cases) == args.trials and good / args.trials > 0.9,
                "status_counts": dict(Counter(x["status"] for x in cases)),
            }
        )
    composites = []
    for group in groups:
        path = out / "combinations" / group / "summary.json"
        data = json.loads(path.read_text()) if path.exists() else {"records": []}
        records = data.get("records", [])
        good = sum(x.get("passed", False) for x in records)
        composites.append(
            {
                "group": group,
                "attempted": len(records),
                "passed": good,
                "rate": good / args.trials,
                "meets_target": len(records) == args.trials
                and good / args.trials >= 0.7,
            }
        )
    p = out / "runs/registered/summary.json"
    d = json.loads(p.read_text()) if p.exists() else {"combinations": []}
    cases = d.get("combinations", [])
    good = sum(x["passed"] for x in cases)
    composites.append(
        {
            "group": "registered-detect-segment-color",
            "attempted": len(cases),
            "passed": good,
            "rate": good / args.trials,
            "meets_target": len(cases) == args.trials and good / args.trials >= 0.7,
        }
    )
    (out / "fresh_round_summary.json").write_text(
        json.dumps(
            {
                "skills": rows,
                "combinations": composites,
                "all_thresholds_met": all(x["meets_target"] for x in rows + composites),
                "historical_results_reused": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print("Fresh round complete", flush=True)


if __name__ == "__main__":
    main()
