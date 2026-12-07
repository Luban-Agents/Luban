"""Fresh 5-skill and 13-program round; services must be running beforehand."""

import argparse
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GROUPS = [
    "grasp-lift-hold",
    "grasp-lift-force-place",
    "grasp-flip-restore",
    "grasp-align-hold",
    "grasp-pull-lift",
    "ground-map-move-stop",
    "ground-dock-stop",
    "ground-path-stop",
    "flight-takeoff-waypoint",
    "flight-hover-yaw-hold",
    "flight-track-brake-hold",
    "grasp-lift-force-hold",
]


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--native-python", required=True)
    a.add_argument("--sdk-python", required=True)
    a.add_argument("--calibration", type=Path, required=True)
    a.add_argument("--seed-start", type=int, default=6000)
    a.add_argument("--workers", type=int, default=4)
    a.add_argument("--gpu", type=int, default=6)
    args = a.parse_args()
    if not 1 <= args.workers <= 8:
        raise ValueError("workers must be 1-8")
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    project = args.project.resolve()
    scripts = project / "scripts"
    env = os.environ.copy()
    env.update(
        PYTHONPATH=str(project / "src"),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MUJOCO_GL="egl",
        MUJOCO_EGL_DEVICE_ID=str(args.gpu),
    )
    (root / "skill_budget.json").write_text(json.dumps({"limit": 20000, "used": 0}))
    (root / "affine_depth_pilot").mkdir()
    shutil.copy2(
        args.calibration, root / "affine_depth_pilot/frozen_scale_calibration.json"
    )
    jobs = []
    for w in range(args.workers):
        jobs.append(
            (
                f"capture-{w}",
                [
                    args.sdk_python,
                    str(scripts / "capture_original_dataset_v4.py"),
                    "--project",
                    str(project),
                    "--root",
                    str(root / "dataset50_v4"),
                    "--budget",
                    str(root / "skill_budget.json"),
                    "--worker",
                    str(w),
                    "--workers",
                    str(args.workers),
                    "--seed-start",
                    str(args.seed_start),
                ],
            )
        )
    jobs.append(
        (
            "attribute-capture",
            [
                args.native_python,
                str(scripts / "capture_attribute_shapes.py"),
                "--output",
                str(root / "attribute_dataset50"),
                "--seed-start",
                str(args.seed_start + 100),
            ],
        )
    )

    def run(job):
        name, cmd = job
        with (root / (name + ".log")).open("w") as stream:
            subprocess.run(
                cmd, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True
            )
        print(json.dumps({"completed": name}), flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(run, jobs))
    jobs = []
    for mode in ["images", "combo", "attrs", "state", "depth"]:
        script = (
            "run_original_depth50.py"
            if mode == "depth"
            else "run_original_perception50_grounded.py"
        )
        cmd = [
            args.native_python,
            str(scripts / script),
            "--project",
            str(project),
            "--root",
            str(root),
            "--output",
            str(root / "final_original50" / mode),
        ]
        if mode == "depth":
            cmd += ["--seed-start", str(args.seed_start + 200)]
        else:
            cmd += ["--dataset-dir", "dataset50_v4", "--mode", mode]
        jobs.append((mode, cmd))
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(run, jobs))
    jobs = [
        (
            g,
            [
                args.native_python,
                str(scripts / "run_additional_composites.py"),
                "--project",
                str(project),
                "--output",
                str(root / "new_composites" / g),
                "--group",
                g,
                "--trials",
                "50",
            ],
        )
        for g in GROUPS
    ]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(run, jobs))

    def read(path):
        return json.loads(path.read_text())

    images = read(root / "final_original50/images/summary.json")
    skills = dict(images["skills"])
    for key, mode in [("P04", "depth"), ("P06", "attrs"), ("P09", "state")]:
        skills[key] = read(root / "final_original50" / mode / "summary.json")
    combos = {g: read(root / "new_composites" / g / "summary.json") for g in GROUPS}
    combos["original-detect-segment"] = read(
        root / "final_original50/combo/summary.json"
    )
    passed = all(
        s["trials"] == 50 and s["passed"] / 50 > 0.9 for s in skills.values()
    ) and all(s["trials"] == 50 and s["passed"] / 50 >= 0.7 for s in combos.values())
    summary = {
        "scope": (
            "fresh five original perception skills, twelve additional native "
            "programs, and original-model detection-segmentation program"
        ),
        "skills": skills,
        "programs": combos,
        "all_thresholds_met": passed,
        "reused_old_results": False,
    }
    (root / "fresh_restored_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    if not passed:
        raise SystemExit("Actual measured thresholds not met; failures retained.")


if __name__ == "__main__":
    main()
