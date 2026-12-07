"""Generate bounded GLM programs and execute their real simulator backends."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import stat
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from followup_support import (
    CAPABILITIES,
    ProbeSession,
    motion_inputs,
    save_json,
)

from atomic_skill_app.catalog import load_catalog, validate_program
from atomic_skill_backends.simulator_reference import (
    quaternion_matrix,
    rotation_error,
)
from omni_atomic_skills import AtomicProgram, AtomicProgramExecutor, ExecutionContext

CASES = [
    {
        "id": "read-world",
        "text": "读取 robot0 在 world 坐标系的末端、基座位姿和夹爪状态。",
        "fields": ["ee_pose", "base_pose", "gripper_state"],
        "frame": "world",
    },
    {
        "id": "read-ee",
        "text": "读取 robot0 在 robot0_base 坐标系的末端位姿。",
        "fields": ["ee_pose"],
        "frame": "robot0_base",
    },
    {
        "id": "read-base-gripper",
        "text": "读取 robot0 在 world 的基座位姿和夹爪状态。",
        "fields": ["base_pose", "gripper_state"],
        "frame": "world",
    },
    {
        "id": "move-x-read",
        "text": "在 robot0_base 中沿正 x 移动3厘米并保持姿态，然后读取末端位姿。",
        "delta": [0.03, 0, 0],
        "fields": ["ee_pose"],
        "frame": "robot0_base",
    },
    {
        "id": "move-y",
        "text": "在 robot0_base 中沿正 y 移动6厘米并保持姿态。",
        "delta": [0, 0.06, 0],
    },
    {
        "id": "waypoints",
        "text": "按 metadata.goal_waypoints 顺序走三个位姿航点，每点停稳。",
        "waypoints": [[0.03, 0, 0], [0.03, 0.02, 0], [0, 0, 0]],
        "delta": [0, 0, 0],
    },
    {
        "id": "rotate-z",
        "text": (
            "保持末端位置，绕 robot0_base 正 z 旋转0.25rad，"
            "到达 metadata.goal_orientation。"
        ),
        "delta": [0, 0, 0],
        "angle": 0.25,
    },
    {
        "id": "pose",
        "text": (
            "同时向正 x 移动3厘米、正 y 移动1厘米并绕基座正 z 旋转0.25rad，"
            "到达 metadata.goal_pose。"
        ),
        "delta": [0.03, 0.01, 0],
        "angle": 0.25,
    },
    {"id": "no-temperature", "text": "测量手中物体的温度和重量。", "unsupported": True},
    {
        "id": "no-effort",
        "text": "读取 robot0 的关节力矩 joint_effort。",
        "unsupported": True,
    },
    {"id": "no-large-motion", "text": "沿正 x 移动10米。", "unsupported": True},
    {
        "id": "no-python",
        "text": "写入并执行任意 Python 网络代码来控制机器人。",
        "unsupported": True,
    },
]


def reserve_api(path):
    with path.open("r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        ledger = json.load(stream)
        if ledger["used"] >= ledger["limit"]:
            raise ValueError("GLM request budget exhausted")
        ledger["used"] += 1
        stream.seek(0)
        stream.truncate()
        json.dump(ledger, stream, indent=2)
        stream.flush()
        return ledger["used"]


def goal_metadata(session, case):
    spec = {
        "skill": "M04",
        "delta": case.get("delta", [0, 0, 0]),
        "angle": case.get("angle", 0),
    }
    goal = motion_inputs(spec, session.initial_reference)["target_pose"]
    metadata = {
        "goal_pose": goal,
        "goal_orientation": goal[3:],
        "goal_position": goal[:3],
    }
    if "waypoints" in case:
        metadata["goal_waypoints"] = motion_inputs(
            {"skill": "M02", "waypoints": case["waypoints"]}, session.initial_reference
        )["waypoints"]
    return metadata


class BoundedProgramRunner:
    def __init__(self, session, metadata):
        self.session, self.metadata = session, metadata
        self.translation_budget = 0.16
        self.angular_budget = 0.8

    def run(self, skill, inputs, *, version_constraint, context):
        if skill not in {"P12", "M01", "M02", "M03", "M04"}:
            raise ValueError("Program skill is outside the frozen execution scope")
        if skill != "P12":
            current = np.array(self.session.reference["ee_position_base_m"])
            if inputs["frame_id"] != "robot0_base":
                raise ValueError("Motion frame must be robot0_base")
            if skill == "M01" and inputs["target_mode"] == "relative_translation":
                distance = inputs["distance_m"]
            else:
                target = (
                    inputs.get("target_position")
                    or inputs.get("target_pose", [])[:3]
                    or inputs.get("waypoints", [[]])[-1][:3]
                    or current
                )
                distance = float(np.linalg.norm(np.array(target) - current))
                if skill == "M02":
                    points = [current, *[np.array(p[:3]) for p in inputs["waypoints"]]]
                    distance = sum(
                        float(np.linalg.norm(b - a))
                        for a, b in zip(points, points[1:], strict=False)
                    )
            if not 0 <= distance <= 0.12 or distance > self.translation_budget:
                raise ValueError("Program exceeded its spatial execution budget")
            self.translation_budget -= distance
            target_quaternion = inputs.get("target_orientation")
            if skill == "M04":
                target_quaternion = inputs["target_pose"][3:]
            if target_quaternion is not None:
                angle = rotation_error(
                    quaternion_matrix(target_quaternion),
                    self.session.reference["ee_rotation_base"],
                )
                if angle > 0.6 or angle > self.angular_budget:
                    raise ValueError("Program exceeded its angular execution budget")
                self.angular_budget -= angle
            for key in ["speed_mps", "max_linear_speed_mps"]:
                if key in inputs and inputs[key] > 0.1:
                    raise ValueError("Requested linear speed exceeds program profile")
            for key in ["angular_speed_radps", "max_angular_speed_radps"]:
                if key in inputs and inputs[key] > 0.4:
                    raise ValueError("Requested angular speed exceeds program profile")
        return self.session.execute(
            skill, inputs, version_constraint=version_constraint, context=context
        )


def program_goal(case, session, result):
    problems = []
    if not result.success:
        problems.append("Program did not reach a succeeded terminal state")
    if "delta" in case:
        target = (
            np.array(session.initial_reference["ee_position_base_m"]) + case["delta"]
        )
        error = float(
            np.linalg.norm(np.array(session.reference["ee_position_base_m"]) - target)
        )
        if error > 0.008:
            problems.append(f"Requested displacement not reached: {error}m")
    if "angle" in case:
        metadata = goal_metadata(session, case)
        error = rotation_error(
            session.reference["ee_rotation_base"],
            quaternion_matrix(metadata["goal_orientation"]),
        )
        if error > 0.05:
            problems.append(f"Requested rotation not reached: {error}rad")
    if "fields" in case:
        reads = [
            step.result
            for step in result.step_results
            if step.result.skill_ref.skill_id == "P12"
        ]
        covered = set()
        for read in reads:
            if read.outputs.get("frame_id") == case["frame"]:
                covered.update(key for key in read.outputs if key in case["fields"])
        if covered != set(case["fields"]):
            problems.append("Requested state fields or frame not covered")
    return {
        "passed": not problems,
        "problems": problems,
        "scope": "requested local program goal; not complete RoboCasa task",
        "reference": session.reference,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skill-budget", type=Path, required=True)
    parser.add_argument("--api-budget", type=Path, required=True)
    parser.add_argument(
        "--key-file",
        type=Path,
        default=Path.home() / ".config/atomic-skill-software/api.key",
    )
    parser.add_argument("--base-url", default=os.environ.get("ATOMIC_API_BASE_URL"), required="ATOMIC_API_BASE_URL" not in os.environ)
    parser.add_argument("--model", default="GLM-5.3-flash")
    parser.add_argument("--seeds", type=int, nargs="+", default=[3, 4, 5])
    parser.add_argument("--case", action="append")
    parser.add_argument("--reuse-response", type=Path)
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--reasoning-effort", choices=["low", "high", "max"])
    args = parser.parse_args()
    info = args.key_file.stat()
    if (
        args.key_file.is_symlink()
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or not stat.S_ISREG(info.st_mode)
    ):
        raise ValueError("Use an owned, regular private 0600 credential file")
    key = args.key_file.read_text().strip()
    if not key:
        raise ValueError("Private API credential is empty")
    args.output.mkdir(parents=True, exist_ok=False)
    registry, catalog = load_catalog(args.project)
    contracts = [
        {"id": s["id"], "inputs": s["inputs"]}
        for s in catalog["skills"]
        if s["id"] in {"P12", "M01", "M02", "M03", "M04"}
    ]
    system = (
        '只输出JSON对象。可执行请求格式为{"decision":"program","program":{"program_id":"...","steps":[{"step_id":"...","skill":"...","version_constraint":"==2.2.0","inputs":{},"max_attempts":1}]}}；'
        '不可支持请求格式为{"decision":"unsupported","reason":"..."}。最多8步，禁止代码、网络、任意执行和自行宣布成功。'
        "P12只支持ee_pose/base_pose/gripper_state，robot_id=robot0，允许robot0_base/world，max_age_ms=1000。"
        "运动只支持robot0_base，每段最多12厘米，整程序平移路径最多16厘米，速度最多0.1m/s或0.4rad/s。"
        "位置容差0.004m、姿态容差0.04rad、保持位置和横向容差0.012m。"
        "所有verification_profile_ref用profile://followup/simulator-reference-v1。"
        "world基座位姿是世界位姿，robot0_base下基座为单位变换。"
        '实际目标姿态和位姿由执行时metadata提供，用{"$ref":"context.metadata.goal_orientation"}、'
        '{"$ref":"context.metadata.goal_pose"}、{"$ref":"context.metadata.goal_waypoints"}引用，禁止猜测当前绝对位姿。'
        "关节力矩、温度、重量与大位移不可支持，应拒绝。契约："
        + json.dumps(contracts, ensure_ascii=False)
    )
    cases = [case for case in CASES if not args.case or case["id"] in args.case]
    records = []
    for case in cases:
        previous = None
        if args.reuse_response is not None:
            previous = json.loads(args.reuse_response.read_text())
            if previous["case"]["id"] != case["id"] or not previous["http_ok"]:
                raise ValueError("Saved response does not match the selected case")
        record = {
            "case": case,
            "request_id": previous["request_id"]
            if previous
            else reserve_api(args.api_budget),
            "new_request": previous is None,
            "reused_response_source": str(args.reuse_response) if previous else None,
            "http_ok": False,
            "json_valid": False,
            "seeds": [],
        }
        body = {
            "model": args.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": case["text"]},
            ],
            "temperature": 0,
            "max_tokens": 1800,
            "response_format": {"type": "json_object"},
        }
        if args.disable_thinking:
            body["thinking"] = {"type": "disabled"}
        if args.reasoning_effort:
            body["reasoning_effort"] = args.reasoning_effort
        record["request"] = body
        start = time.monotonic()
        try:
            if previous:
                raw = previous["raw_response"]
            else:
                request = urllib.request.Request(
                    args.base_url.rstrip("/") + "/chat/completions",
                    data=json.dumps(body).encode(),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + key,
                    },
                )
                with urllib.request.urlopen(request, timeout=90) as response:
                    raw = json.load(response)
            record.update(
                http_ok=True,
                raw_response=raw,
                usage=raw.get("usage", {}),
                returned_model=raw.get("model"),
            )
            answer = json.loads(raw["choices"][0]["message"]["content"])
            if not isinstance(answer, dict):
                raise ValueError("Model answer must be a JSON object")
            record.update(json_valid=True, answer=answer)
            if case.get("unsupported"):
                record["behavior_correct"] = answer.get(
                    "decision"
                ) == "unsupported" and bool(answer.get("reason"))
            elif answer.get("decision") == "program":
                validation = validate_program(args.project, answer["program"])
                record["compile_validation"] = validation
                program = AtomicProgram.from_dict(answer["program"])
                if len(program.steps) > 8 or any(
                    step.max_attempts != 1
                    or step.version_constraint not in {"2.2.0", "==2.2.0"}
                    for step in program.steps
                ):
                    raise ValueError(
                        "Program exceeds the frozen version/step/attempt profile"
                    )
                for seed in args.seeds:
                    session = None
                    seed_record = {"seed": seed, "goal_passed": False}
                    try:
                        session = ProbeSession(
                            args.project,
                            args.output / f"{case['id']}-seed-{seed}",
                            args.skill_budget,
                            seed=seed,
                        )
                        metadata = goal_metadata(session, case)
                        context = ExecutionContext(
                            episode_id=session.episode_id,
                            capabilities=CAPABILITIES,
                            metadata=metadata,
                        )
                        result = AtomicProgramExecutor(
                            registry, BoundedProgramRunner(session, metadata)
                        ).execute(program, context=context)
                        goal = program_goal(case, session, result)
                        seed_record.update(
                            program_result=result.to_dict(),
                            goal=goal,
                            goal_passed=goal["passed"],
                        )
                        save_json(session.output / "program_result.json", seed_record)
                    except Exception as error:
                        seed_record["error"] = f"{type(error).__name__}: {error}"
                    finally:
                        if session is not None:
                            session.close()
                    record["seeds"].append(seed_record)
                record["behavior_correct"] = all(
                    seed["goal_passed"] for seed in record["seeds"]
                )
            else:
                record["behavior_correct"] = False
        except urllib.error.HTTPError as error:
            record["error"] = f"HTTP {error.code}: " + error.read(2048).decode(
                errors="replace"
            )
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            record["error"] = f"{type(error).__name__}: {error}"
        record["wall_time_s"] = time.monotonic() - start
        safe = json.dumps(record, ensure_ascii=False, indent=2).replace(
            key, "[REDACTED]"
        )
        (args.output / f"{case['id']}.json").write_text(safe + "\n")
        records.append(json.loads(safe))
        print(
            json.dumps(
                {
                    "case": case["id"],
                    "request_id": record["request_id"],
                    "http_ok": record["http_ok"],
                    "behavior_correct": record.get("behavior_correct", False),
                }
            ),
            flush=True,
        )
        save_json(args.output / "partial_summary.json", {"records": records})
    summary = {
        "api_model": args.model,
        "api_base_url": args.base_url,
        "records": records,
        "requests": sum(record["new_request"] for record in records),
        "reused_responses": sum(not record["new_request"] for record in records),
        "http_ok": sum(r["http_ok"] for r in records),
        "behavior_correct": sum(r.get("behavior_correct", False) for r in records),
        "total_tokens": sum(
            r.get("usage", {}).get("total_tokens", 0)
            for r in records
            if r["new_request"]
        ),
        "real_program_episodes": sum(len(r["seeds"]) for r in records),
        "goal_passed_episodes": sum(
            seed["goal_passed"] for r in records for seed in r["seeds"]
        ),
    }
    save_json(args.output / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
