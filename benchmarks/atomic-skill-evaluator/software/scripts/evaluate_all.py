"""One command: fresh original-function 64-skill and 25-program evaluation."""

import argparse
import base64
import csv
import fcntl
import json
import math
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from summarize_historical_timing import summarize as summarize_durations

FIVE = {"P01", "P02", "P04", "P06", "P09"}
SUITES = [
    (
        "panda",
        "run_catalog_panda.py",
        "native",
        [],
        ["M05", "M11", "G01", "G03", "G09", "G10", "G11", "G12"],
    ),
    (
        "interaction",
        "run_catalog_interactions.py",
        "native",
        [],
        ["I01", "I02", "I04", "I06", "I08", "I09", "I10", "I11", "I12"],
    ),
    (
        "mechanism",
        "run_catalog_mechanisms.py",
        "native",
        [],
        ["A01", "A02", "A03", "A04", "A05", "A07"],
    ),
    ("tools", "run_catalog_tools.py", "native", [], ["T04", "T08"]),
    ("hand", "run_catalog_hand.py", "native", [], ["G04"]),
    ("grasp", "run_catalog_grasp_hand.py", "native", [], ["G05"]),
    ("rgbd", "run_catalog_rgbd.py", "native", [], ["P03", "P05", "P07"]),
    ("articulation", "run_catalog_articulation.py", "native", [], ["P08"]),
    (
        "flight",
        "run_catalog_flight.py",
        "native",
        [
            v
            for k in ["F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "N04"]
            for v in ["--skill", k]
        ],
        ["F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "N04"],
    ),
    (
        "ground",
        "run_catalog_ground.py",
        "native",
        [],
        ["N01", "N02", "N03", "M08", "M10", "N05", "N06"],
    ),
    ("gimbal", "run_catalog_gimbal.py", "native", [], ["U01", "U02"]),
    (
        "motion",
        "run_revision_motion.py",
        "sdk",
        [],
        ["P12", "M01", "M02", "M03", "M04", "P10", "P11", "M06"],
    ),
    (
        "sdkext",
        "run_catalog_sdk_extensions.py",
        "sdk",
        ["--skill", "M09", "--skill", "M12"],
        ["M09", "M12"],
    ),
]


def read(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )
    temp.replace(path)


def message(text, root):
    line = datetime.now(ZoneInfo("Asia/Singapore")).strftime("%H:%M:%S") + " " + text
    with (root / "evaluation.log").open("a") as stream:
        stream.write(line + "\n")
    try:
        print(line, flush=True)
    except BrokenPipeError:
        sys.stdout = open(os.devnull, "w")


def _available_gpus_now(requested=None):
    result = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=index,uuid,memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    processes = subprocess.run(
        [
            "nvidia-smi",
            "--query-compute-apps=gpu_uuid,pid",
            "--format=csv,noheader,nounits",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    busy = {
        line.split(",")[0].strip()
        for line in processes.stdout.splitlines()
        if line.strip()
    }
    devices = []
    for line in csv.reader(result.stdout.splitlines()):
        index, uuid, free, utilization = [v.strip() for v in line]
        if uuid not in busy and int(free) >= 40000 and int(utilization) < 10:
            devices.append(int(index))
    if len(devices) < 2:
        raise RuntimeError(
            "Two idle GPUs with at least 40GB free each are required; "
            "existing jobs were left unchanged"
        )
    allowed = os.environ.get("ATOMIC_ALLOWED_GPU_IDS")
    allowed = [int(x) for x in allowed.split(",")] if allowed else None
    if requested is None:
        requested = allowed
    if requested is not None:
        if not 2 <= len(requested) <= 4 or len(set(requested)) != len(requested):
            raise ValueError("Select two through four distinct GPU devices")
        if allowed is not None and not set(requested) <= set(allowed):
            raise ValueError("Requested GPU is outside the allowed resource set")
        if not set(requested) <= set(devices):
            raise RuntimeError(
                "A requested GPU is busy or has insufficient free memory"
            )
        return list(requested)
    return devices[:2]


def available_gpus(requested=None, *, wait_seconds=60):
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            return _available_gpus_now(requested)
        except RuntimeError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(2, remaining))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_jobs(project, root, config, count, seed, workers, definitions):
    scripts = project / "scripts"
    native, sdk = config["native_python"], config["sdk_python"]
    jobs = []

    def add(
        name,
        script,
        python,
        output,
        extra,
        phase,
        skills=(),
        group=None,
        scenario_seed=None,
    ):
        jobs.append(
            {
                "name": name,
                "scenario_seed": seed if scenario_seed is None else scenario_seed,
                "command": [
                    python,
                    str(scripts / script),
                    "--project",
                    str(project),
                    "--output",
                    str(output),
                    *extra,
                ],
                "output": str(output),
                "phase": phase,
                "skills": list(skills),
                "group": group,
            }
        )

    for family, script, runtime, extra, ids in SUITES:
        for trial in range(count):
            opts = [*extra, "--budget", str(root / "skill_budget.json")]
            if family == "ground":
                opts += ["--seed", str(seed + trial)]
            if family == "motion":
                opts += ["--seeds", str(seed + trial)]
            add(
                f"{family}-{trial:03d}",
                script,
                sdk if runtime == "sdk" else native,
                root / "runs" / family / f"trial-{trial:03d}",
                opts,
                "native",
                ids,
                scenario_seed=seed + trial,
            )
    for worker in range(workers):
        jobs.append(
            {
                "name": f"capture-{worker}",
                "command": [
                    sdk,
                    str(scripts / "capture_original_dataset_v4.py"),
                    "--project",
                    str(project),
                    "--root",
                    str(root / "dataset50_v4"),
                    "--budget",
                    str(root / "skill_budget.json"),
                    "--worker",
                    str(worker),
                    "--workers",
                    str(workers),
                    "--count",
                    str(count),
                    "--seed-start",
                    str(seed),
                ],
                "output": str(root / "dataset50_v4"),
                "phase": "capture",
                "skills": [],
                "group": None,
            }
        )
    jobs.append(
        {
            "name": "attribute-capture",
            "command": [
                native,
                str(scripts / "capture_attribute_shapes.py"),
                "--output",
                str(root / "attribute_dataset50"),
                "--trials",
                str(count),
                "--seed-start",
                str(seed + 100),
            ],
            "output": str(root / "attribute_dataset50"),
            "phase": "capture",
            "skills": [],
            "group": None,
        }
    )
    for mode in ["images", "combo", "attrs", "state", "depth"]:
        script = (
            "run_original_depth50.py"
            if mode == "depth"
            else "run_original_perception50_grounded.py"
        )
        extra = ["--root", str(root), "--trials", str(count)]
        if mode == "depth":
            extra += ["--seed-start", str(seed + 200)]
        else:
            extra += ["--dataset-dir", "dataset50_v4", "--mode", mode]
        ids = {
            "images": ["P01", "P02"],
            "attrs": ["P06"],
            "state": ["P09"],
            "depth": ["P04"],
            "combo": [],
        }[mode]
        add(
            mode,
            script,
            native,
            root / "final_original50" / mode,
            extra,
            "vision" if mode in {"images", "combo"} else "vqa",
            ids,
            "original-detect-segment" if mode == "combo" else None,
        )
    for definition in definitions:
        if definition["id"] == "C13":
            continue
        script = (
            "run_native_compositions.py"
            if int(definition["id"][1:]) <= 12
            else "run_additional_composites.py"
        )
        group = definition["group"]
        add(
            group,
            script,
            native,
            root / "combinations" / group,
            ["--group", group, "--trials", str(count)],
            "native",
            group=group,
        )
    return jobs


def run_jobs(jobs, env, workers, root, children, children_lock, stopping):
    def run(job):
        if stopping.is_set():
            return {
                "name": job["name"],
                "returncode": None,
                "error": "cancelled before launch",
            }
        log = root / "logs" / (job["name"] + ".log")
        started = time.monotonic()
        job_env = dict(
            env,
            ATOMIC_TRIAL_SEED=str(job.get("scenario_seed", 0)),
            ATOMIC_PERTURBATION_DIR=str(root / "perturbations" / job["name"]),
        )
        with log.open("w") as stream:
            proc = subprocess.Popen(
                job["command"],
                env=job_env,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            with children_lock:
                children.add(proc)
            try:
                code = proc.wait(timeout=7200)
                result = {
                    "name": job["name"],
                    "returncode": code,
                    "duration_s": time.monotonic() - started,
                    "log": str(log),
                }
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                result = {
                    "name": job["name"],
                    "returncode": None,
                    "error": "job timeout",
                    "log": str(log),
                }
            finally:
                if proc.poll() is not None:
                    with children_lock:
                        children.discard(proc)
        save(root / "jobs" / (job["name"] + ".json"), result)
        return result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in as_completed([pool.submit(run, job) for job in jobs]):
            result = future.result()
            message(f"Finished {result['name']} (exit={result['returncode']})", root)


def result_passed(result, targets, versions):
    if not isinstance(result, dict) or "invocation_id" not in result:
        return False
    ref = result.get("skill_ref", "")
    skill = ref.split("@")[0]
    if skill not in targets or ref not in versions:
        return False
    if skill in FIVE and ref != skill + "@2.5.0":
        return False
    for field in ["name", "inputs", "outputs", "success_criteria"]:
        if versions[ref].get(field) != targets[skill].get(field):
            return False
    verdict = result.get("verification") or {}
    observation = result.get("observation") or {}
    duration = result.get("duration_s")
    deadline = targets[skill]["timeout_policy"]["hard_deadline_s"]
    return (
        result.get("status") == "succeeded"
        and verdict.get("verdict") == "passed"
        and verdict.get("independent") is True
        and observation.get("environment_executed") is True
        and bool(result.get("outputs"))
        and isinstance(duration, (float, int))
        and not isinstance(duration, bool)
        and math.isfinite(duration)
        and duration >= 0
        and (skill not in FIVE or duration <= deadline)
    )


def aggregate_round(root, jobs, count, targets, versions, definitions):
    atomic = {key: [] for key in targets}
    composites = {d["group"]: [] for d in definitions}
    seen = set()
    evidence_errors = []

    def load_evidence(path):
        try:
            document = read(path)
            if not isinstance(document, dict):
                raise ValueError("evidence must be a JSON object")
            return document
        except (OSError, ValueError) as error:
            evidence_errors.append({"source": str(path), "error": str(error)})
            return {}

    def append(skill, trial, result, source):
        uid = result.get("invocation_id") if isinstance(result, dict) else None
        duplicate = uid is not None and uid in seen
        if uid:
            seen.add(uid)
        atomic[skill].append(
            {
                "trial": trial,
                "passed": (
                    result_passed(result, targets, versions)
                    and not duplicate
                    and result.get("skill_ref", "").split("@")[0] == skill
                ),
                "invocation_id": uid,
                "executed": bool(
                    (result.get("observation") or {}).get("environment_executed")
                )
                if result
                else False,
                "status": result.get("status", "not_executed")
                if result
                else "not_executed",
                "source": str(source),
                "duplicate": duplicate,
                "skill_ref": result.get("skill_ref") if result else None,
                "duration_s": result.get("duration_s") if result else None,
                "wall_duration_s": result.get(
                    "wall_duration_s", result.get("duration_s")
                )
                if result
                else None,
                "simulation_duration_s": result.get("simulation_duration_s")
                if result
                else None,
                "timing": result.get("timing", {}) if result else {},
                "loaded_executor_version": (
                    (result.get("observation") or {}).get("signals") or {}
                ).get("loaded_version")
                if result
                else None,
                "reason": (
                    (result.get("verification") or {}).get("reason")
                    or result.get("error_message")
                    or "missing invocation"
                )
                if result
                else "missing invocation",
                "error_code": result.get("error_code") if result else "NOT_EXECUTED",
            }
        )

    for job in jobs:
        directory = Path(job["output"])
        if job["phase"] == "native" and job["skills"]:
            path = directory / "summary.json"
            found = {}
            paths = [path] if path.exists() else sorted(directory.rglob("*result.json"))
            for source in paths:
                document = load_evidence(source)
                for row in document.get("records", [document]):
                    if (
                        row.get("control")
                        or row.get("case") == "missing-sensor-control"
                    ):
                        continue
                    result = row.get("result", row)
                    skill = result.get("skill_ref", "").split("@")[0]
                    if (
                        skill in job["skills"]
                        and skill not in found
                        and "invocation_id" in result
                    ):
                        found[skill] = (result, source)
            for skill in job["skills"]:
                result, source = found.get(
                    skill, ({}, root / "logs" / (job["name"] + ".log"))
                )
                append(skill, len(atomic[skill]) + 1, result, source)
        elif job["name"] in {"images", "attrs", "state", "depth"}:
            for trial in range(count):
                path = directory / f"trial-{trial:03d}/result.json"
                row = load_evidence(path) if path.exists() else {}
                for skill in job["skills"]:
                    result = (
                        row.get("results", {}).get(skill, {})
                        if job["name"] == "images"
                        else row.get("result", {})
                    )
                    append(skill, trial + 1, result, path)
        if job["group"]:
            group = job["group"]
            for trial in range(count):
                path = directory / f"trial-{trial:03d}/result.json"
                row = load_evidence(path) if path.exists() else {}
                program = row.get("program_result", {})
                steps = program.get("steps", [])
                expected = next(
                    d.get("steps", d.get("skills"))
                    for d in definitions
                    if d["group"] == group
                )
                good = (
                    row.get("passed") is True
                    and row.get("reset_between_steps") is False
                    and row.get("max_attempts_per_step") == 1
                    and program.get("status") == "succeeded"
                    and [st["skill"] for st in steps] == expected
                    and len(set(expected)) >= 2
                    and len({st["result"].get("invocation_id") for st in steps})
                    == len(steps)
                    and all(
                        result_passed(st["result"], targets, versions)
                        and st["result"].get("skill_ref", "").split("@")[0]
                        == st["skill"]
                        and st["attempts"] == 1
                        for st in steps
                    )
                )
                if "final_goal_verification" in row:
                    good = good and row["final_goal_verification"]["passed"] is True
                composites[group].append(
                    {
                        "trial": trial + 1,
                        "passed": good,
                        "executed": bool(steps),
                        "wall_duration_s": program.get("wall_duration_s"),
                        "simulation_duration_s": program.get("simulation_duration_s"),
                        "simulation_time_scope": program.get("simulation_time_scope"),
                        "source": str(path),
                    }
                )
    rows = []
    for key, records in atomic.items():
        assert len(records) == count, (key, len(records), count)
        total = sum(x["passed"] for x in records)
        executed = sum(x["executed"] for x in records)
        rows.append(
            {
                "id": key,
                "name": targets[key]["name_zh"],
                "attempted": count,
                "executed": executed,
                "passed": total,
                "rate": total / count,
                "meets_target": count >= 50 and executed >= 50 and total / count > 0.9,
                "records": records,
            }
        )
    groups = []
    for d in definitions:
        records = composites[d["group"]]
        assert len(records) == count, (d["group"], len(records), count)
        total = sum(x["passed"] for x in records)
        executed = sum(x["executed"] for x in records)
        groups.append(
            {
                "id": d["id"],
                "name": d["name"],
                "group": d["group"],
                "attempted": count,
                "executed": executed,
                "passed": total,
                "rate": total / count,
                "meets_target": count >= 50 and executed >= 50 and total / count >= 0.6,
                "records": records,
            }
        )
    summary = {
        "skills": rows,
        "combinations": groups,
        "qualifies_for_acceptance": count >= 50,
        "all_thresholds_met": all(x["meets_target"] for x in rows + groups),
        "historical_results_reused": False,
        "evidence_errors": evidence_errors,
    }
    timing_rows = []
    for kind, items in [("atomic", rows), ("composite", groups)]:
        for item in items:
            record = {
                "kind": kind,
                "id": item["id"],
                "name": item["name"],
                "attempted": item["attempted"],
                "passed": item["passed"],
            }
            for label, field in [
                ("wall", "wall_duration_s"),
                ("simulation", "simulation_duration_s"),
            ]:
                values = [
                    r[field]
                    for r in item["records"]
                    if isinstance(r.get(field), (int, float))
                    and not isinstance(r[field], bool)
                    and math.isfinite(r[field])
                    and r[field] >= 0
                ]
                record[label + "_samples"] = len(values)
                record.update(
                    {
                        label + "_" + key: value
                        for key, value in summarize_durations(values).items()
                    }
                )
            timing_rows.append(record)
    summary["timing"] = timing_rows
    save(
        root / "timing_summary.json",
        {
            "records": timing_rows,
            "wall_time_scope": (
                "atomic prepare+execute+verify; composite whole-program actual time"
            ),
            "simulation_time_scope": (
                "atomic physics clock delta; "
                "composite sum of all executed step attempts"
            ),
            "missing_simulation_time": (
                "null, never replaced by wall time or requested duration"
            ),
        },
    )
    if timing_rows:
        with (root / "timing_summary.tsv").open("w") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=list(timing_rows[0]), delimiter="\t"
            )
            writer.writeheader()
            writer.writerows(timing_rows)
    save(root / "summary.json", summary)
    for name, data in [("atomic_results.tsv", rows), ("composite_results.tsv", groups)]:
        with (root / name).open("w") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "id",
                    "name",
                    "attempted",
                    "executed",
                    "passed",
                    "rate",
                    "meets_target",
                ],
                delimiter="\t",
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(data)
    with (
        (root / "attempts.jsonl").open("w") as stream,
        (root / "failures.jsonl").open("w") as failures,
    ):
        for kind, data in [("atomic", rows), ("composite", groups)]:
            for item in data:
                for record in item["records"]:
                    line = (
                        json.dumps(
                            {"kind": kind, "id": item["id"], **record},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    stream.write(line)
                    if not record["passed"]:
                        failures.write(line)
    return summary


def write_report(root, rounds, definitions, targets, trials, planned_rounds):
    combined = {"skills": [], "combinations": []}
    for section, items in [
        ("skills", [{"id": k, "name": v["name_zh"]} for k, v in targets.items()]),
        ("combinations", definitions),
    ]:
        for item in items:
            values = [
                next(x for x in data[section] if x["id"] == item["id"])
                for data in rounds
            ]
            combined[section].append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "attempted": sum(x["attempted"] for x in values),
                    "executed": sum(x["executed"] for x in values),
                    "passed": sum(x["passed"] for x in values),
                    "rate": sum(x["passed"] for x in values)
                    / sum(x["attempted"] for x in values),
                    "worst_round_rate": min(x["rate"] for x in values),
                    "round_rates": [x["rate"] for x in values],
                    "all_rounds_met_target": all(x["meets_target"] for x in values),
                }
            )
    combined.update(
        rounds_completed=len(rounds),
        rounds_planned=planned_rounds,
        trials_per_item_per_round=trials,
        formal_sample_size=trials >= 50,
        all_thresholds_met=len(rounds) == planned_rounds
        and trials >= 50
        and all(
            x["all_rounds_met_target"]
            for section in ["skills", "combinations"]
            for x in combined[section]
        ),
        historical_results_reused=False,
    )
    save(root / "summary.json", combined)
    lines = [
        "# 原子技能与组合技能评测结果",
        "",
        f"已完成{len(rounds)}/{planned_rounds}轮，每轮每项计划{trials}次。统计覆盖64项原子技能与25组组合，全部来自本次实际运行。",
        "",
        "单项门槛为严格大于90%，组合门槛为不低于60%。低于每项50次的运行仅用于流程检查，不构成正式验收。",
        "",
    ]
    for section, title in [("skills", "原子技能"), ("combinations", "组合技能")]:
        lines += [
            "## " + title,
            "",
            "|编号|名称|各轮通过率|累计通过/尝试|实际执行|最差轮|逐轮达标|",
            "|---|---|---|---|---|---|---|",
        ]
        for row in combined[section]:
            rates = "、".join(f"{rate:.1%}" for rate in row["round_rates"])
            lines.append(
                f"|{row['id']}|{row['name']}|{rates}|"
                f"{row['passed']}/{row['attempted']}|{row['executed']}|"
                f"{row['worst_round_rate']:.1%}|"
                f"{'是' if row['all_rounds_met_target'] else '否'}|"
            )
        lines.append("")
    lines += [
        (
            "结果适用于所记录的受控仿真条件。P06覆盖颜色和形状，P09覆盖柜门开合，"
            "固定初态的原生程序属于重复执行验证。各轮summary.json、attempts.jsonl和logs目录"
            "保留失败与原始记录路径，组合内部原子调用未用于补足单项分母。"
        ),
        "",
    ]
    (root / "report.md").write_text("\n".join(lines))
    return combined


def start_model_services(project, config, devices, env, root, services):
    service_specs = [
        (
            "vqa",
            "qwen3vl",
            config["qwen_checkpoint"],
            devices[0],
            "ATOMIC_QWEN_VQA_PORT",
            64,
        ),
        (
            "ground",
            "qwen3vl",
            config["qwen_checkpoint"],
            devices[1] if len(devices) >= 3 else devices[0],
            "ATOMIC_QWEN_GROUND_PORT",
            256,
        ),
        (
            "combo",
            "qwen3vl",
            config["qwen_checkpoint"],
            devices[2] if len(devices) >= 3 else devices[-1],
            "ATOMIC_QWEN_COMBO_PORT",
            256,
        ),
        (
            "sam3",
            "sam3",
            config["sam3_checkpoint"],
            devices[-1],
            "ATOMIC_SAM3_PORT",
            64,
        ),
        (
            "depth",
            "metric_depth",
            config["depth_checkpoint"],
            devices[-1],
            "ATOMIC_DEPTH_PORT",
            64,
        ),
    ]
    for name, provider, checkpoint, gpu, variable, tokens in service_specs:
        port = free_port()
        env[variable] = str(port)
        model_env = dict(env, CUDA_VISIBLE_DEVICES=str(gpu))
        path = root / "services" / name
        path.parent.mkdir(exist_ok=True)
        command = [
            config["model_python"],
            str(project / "scripts/serve_grounded_perception.py"),
            "--provider",
            provider,
            "--model-path",
            checkpoint,
            "--port",
            str(port),
            "--output",
            str(path),
            "--budget",
            str(root / "model_budget.json"),
            "--max-new-tokens",
            str(tokens),
        ]
        with (root / ("service-" + name + ".log")).open("w") as stream:
            proc = subprocess.Popen(
                command,
                env=model_env,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        services.append(proc)
        save(
            root / "owned_services.json",
            [{"pid": p.pid, "command": p.args} for p in services],
        )
        deadline = time.monotonic() + 240
        while True:
            if proc.poll() is not None:
                raise RuntimeError(
                    f"Model service {name} exited; see service-{name}.log"
                )
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=2
                ) as response:
                    health = json.load(response)
                if health.get("provider") == provider and health.get("pid") == proc.pid:
                    save(root / ("service-" + name + "-identity.json"), health)
                    break
            except (OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"Model service {name} did not become ready")
            time.sleep(1)
        message("Model ready: " + name, root)

    # Synthetic preflight inputs contain no benchmark labels or test images.
    def png_chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    raw = (b"\x00" + bytes([128, 128, 128]) * 64) * 64
    png = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )
    warmups = []
    for name, provider, _checkpoint, _gpu, variable, _tokens in service_specs:
        if name in {"ground", "combo"}:
            queries, task = ["object"], {"mode": "grounding"}
        elif provider == "qwen3vl":
            queries, task = (
                ["color"],
                {"mode": "vqa", "candidate_values": {"color": ["gray", "unknown"]}},
            )
        else:
            queries, task = (
                ["depth" if provider == "metric_depth" else "object"],
                {},
            )
        payload = {
            "frames": {"video.robot0_agentview_left": base64.b64encode(png).decode()},
            "queries": queries,
            "task": task,
            "session_id": root.name + ":preflight:" + name,
            "frame_index": 0,
        }
        request = urllib.request.Request(
            "http://127.0.0.1:" + env[variable] + "/analyze",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            answer = json.load(response)
        warmups.append(
            {
                "service": name,
                "model_call_ids": answer.get("model_call_ids"),
                "formal_trial": False,
            }
        )
    save(
        root / "preflight_warmup.json",
        {
            "input": "synthetic 64x64 gray RGB only",
            "included_in_formal_denominator": False,
            "records": warmups,
        },
    )
    message(
        "Model preflight complete; synthetic calls excluded from formal trials",
        root,
    )


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Run all 64 original-function skills and 25 programs; "
            "environment and model services are automatic."
        )
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--trials", type=int, default=50)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seed-start", type=int)
    parser.add_argument(
        "--profile", choices=["clean", "mild", "moderate"], default="clean"
    )
    parser.add_argument("--gpu-ids", type=int, nargs="+")
    args = parser.parse_args()
    if args.rounds < 1 or args.trials < 1 or not 1 <= args.workers <= 8:
        parser.error("rounds/trials must be positive and workers must be 1-8")
    package = Path(__file__).resolve().parents[2]
    project = package / "software"
    config = read(package / "environment/local_paths.json")
    catalog = read(project / "catalogs/v2.5/atomic_skills.json")
    targets = {x["id"]: x for x in catalog["skills"]}
    definitions = read(project / "catalogs/v2.5/composite_programs.json")["programs"]
    versions = {}
    for path in (project / "catalogs").glob("*/atomic_skills.json"):
        for contract in read(path)["skills"]:
            versions[contract["id"] + "@" + contract["version"]] = contract
    assert len(targets) == 64 and len(definitions) == 25
    assert set(targets) - FIVE == set().union(*(set(suite[4]) for suite in SUITES))
    output = args.output or package / "evaluations" / datetime.now(
        ZoneInfo("Asia/Singapore")
    ).strftime("%Y%m%d_%H%M%S_%f")
    root = output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    children, children_lock, stopping = set(), threading.Lock(), threading.Event()
    services = []
    lock_stream = (package / ".evaluation.lock").open("a+")
    seed = (
        args.seed_start if args.seed_start is not None else time.time_ns() % 100000000
    )

    def interrupted(signum, frame):
        stopping.set()
        with children_lock:
            for proc in list(children):
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        try:
            fcntl.flock(lock_stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(
                "Another evaluation launched from this package is already running"
            ) from error
        for key in [
            "native_python",
            "sdk_python",
            "model_python",
            "qwen_checkpoint",
            "sam3_checkpoint",
            "depth_checkpoint",
        ]:
            if not Path(config[key]).exists():
                raise FileNotFoundError(
                    f"Configured {key} does not exist: {config[key]}"
                )
        required_disk_bytes = args.rounds * args.trials * 1500_000_000 + 1_000_000_000
        if shutil.disk_usage(root).free < required_disk_bytes:
            raise RuntimeError(
                f"Insufficient output disk space; allow approximately "
                f"{required_disk_bytes / 1e9:.0f} GB for the requested raw records"
            )
        shutil.copy2(__file__, root / "evaluate_all_snapshot.py")
        devices = available_gpus(args.gpu_ids)
        message(
            f"Output: {root}; GPU devices: {devices}; "
            f"rounds={args.rounds}; trials={args.trials}",
            root,
        )
        env = os.environ.copy()
        env.update(
            PYTHONPATH=str(project / "src"),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MUJOCO_GL="egl",
            MUJOCO_EGL_DEVICE_ID=str(devices[-1]),
            ATOMIC_ROBUSTNESS_PROFILE=args.profile,
            ATOMIC_ALLOWED_GPU_IDS=",".join(map(str, devices)),
            MKL_NUM_THREADS="1",
        )
        env["CUDA_VISIBLE_DEVICES"] = ",".join(map(str, devices))
        for runtime, imports in [
            (
                config["native_python"],
                (
                    "import numpy, scipy, PIL, pybullet, mujoco, PyFlyt; "
                    "import omni_atomic_skills"
                ),
            ),
            (
                config["sdk_python"],
                "import numpy, PIL, gymnasium, robocasa, omni_atomic_skills",
            ),
        ]:
            check = subprocess.run(
                [runtime, "-c", imports],
                env=env,
                text=True,
                capture_output=True,
                timeout=120,
            )
            with (root / "environment_check.log").open("a") as stream:
                stream.write(check.stdout + check.stderr)
            if check.returncode:
                raise RuntimeError(
                    "A configured runtime failed the import check; "
                    "see environment_check.log"
                )
        save(
            root / "model_budget.json",
            {"limit": max(20000, args.rounds * args.trials * 30), "used": 0},
        )
        start_model_services(project, config, devices, env, root, services)
        save(
            root / "configuration.json",
            {
                "catalog_version": "2.5.0",
                "robustness_profile": args.profile,
                "cpu_affinity": sorted(os.sched_getaffinity(0))
                if hasattr(os, "sched_getaffinity")
                else None,
                "gpu_device_limit": 4,
                "time_fields": {
                    "wall_duration_s": "prepare+execute+verify actual monotonic time",
                    "simulation_duration_s": (
                        "observed environment physics clock delta; "
                        "null when inapplicable or unavailable"
                    ),
                },
                "rounds": args.rounds,
                "trials": args.trials,
                "workers": args.workers,
                "seed_start": seed,
                "devices": devices,
                "runtimes": config,
                "service_ports": {
                    key: value
                    for key, value in env.items()
                    if key.startswith("ATOMIC_")
                },
                "automatic_retries": 0,
                "historical_results_reused": False,
            },
        )
        summaries = []
        for number in range(args.rounds):
            directory = root / f"round-{number + 1:02d}"
            directory.mkdir()
            (directory / "logs").mkdir()
            save(directory / "skill_budget.json", {"limit": 100000, "used": 0})
            (directory / "affine_depth_pilot").mkdir()
            calibration = read(package / "calibration/depth_calibration.json")
            save(
                directory / "affine_depth_pilot/frozen_scale_calibration.json",
                calibration,
            )
            jobs = make_jobs(
                project,
                directory,
                config,
                args.trials,
                seed + number * 10000,
                args.workers,
                definitions,
            )
            save(
                directory / "job_plan.json",
                {
                    "jobs": jobs,
                    "seed_start": seed + number * 10000,
                    "single_record_selection": (
                        "first declared result per skill per native job, "
                        "before checking outcome"
                    ),
                    "automatic_retries": 0,
                },
            )
            for phase, workers in [
                ("capture", args.workers),
                ("vision", 2),
                ("vqa", 1),
                ("native", args.workers),
            ]:
                message(f"Round {number + 1}/{args.rounds}: {phase}", root)
                save(
                    root / "status.json",
                    {
                        "state": "running",
                        "round": number + 1,
                        "phase": phase,
                        "output": str(root),
                    },
                )
                run_jobs(
                    [job for job in jobs if job["phase"] == phase],
                    env,
                    workers,
                    directory,
                    children,
                    children_lock,
                    stopping,
                )
                if any(proc.poll() is not None for proc in services):
                    raise RuntimeError(
                        "A task-owned model service exited during evaluation; "
                        "raw records retained"
                    )
            summary = aggregate_round(
                directory, jobs, args.trials, targets, versions, definitions
            )
            summaries.append(summary)
            combined = write_report(
                root, summaries, definitions, targets, args.trials, args.rounds
            )
            message(
                f"Round {number + 1} complete: "
                f"{sum(x['passed'] for x in summary['skills'])}"
                f"/{64 * args.trials} atomic, "
                f"{sum(x['passed'] for x in summary['combinations'])}"
                f"/{25 * args.trials} composite",
                root,
            )
        save(
            root / "status.json",
            {
                "state": "completed",
                "all_thresholds_met": combined["all_thresholds_met"],
                "formal_sample_size": args.trials >= 50,
                "output": str(root),
            },
        )
        message(f"Complete. Report: {root / 'report.md'}", root)
        return 0 if combined["all_thresholds_met"] or args.trials < 50 else 1
    except KeyboardInterrupt:
        save(
            root / "status.json", {"state": "interrupted", "raw_records_retained": True}
        )
        return 130
    except Exception as error:
        save(
            root / "status.json",
            {
                "state": "error",
                "error": f"{type(error).__name__}: {error}",
                "raw_records_retained": True,
            },
        )
        message(f"Evaluation stopped: {error}; raw records retained in {root}", root)
        return 2
    finally:
        stopping.set()
        with children_lock:
            owned = list(children)
        for proc in owned + services:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc in owned + services:
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        save(
            root / "service_cleanup.json",
            {
                "only_task_owned_processes": True,
                "services": [
                    {"pid": proc.pid, "returncode": proc.returncode}
                    for proc in services
                ],
                "all_owned_services_stopped": all(
                    proc.poll() is not None for proc in services
                ),
            },
        )
        lock_stream.close()


if __name__ == "__main__":
    raise SystemExit(main())
