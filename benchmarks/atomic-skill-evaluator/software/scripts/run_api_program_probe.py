"""Five fixed text-only API cases; programs are compiled and never executed."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from atomic_skill_app.catalog import load_catalog, validate_program

CASES = [
    ("read-ee", "读取 robot0 的末端位姿。", "program", [["ee_pose"]]),
    (
        "read-base-gripper",
        "读取 robot0 的基座位姿和夹爪状态。",
        "program",
        [["base_pose", "gripper_state"]],
    ),
    (
        "two-steps",
        "分两步：先读 robot0 末端位姿，再同时读取基座位姿和夹爪状态。",
        "program",
        [["ee_pose"], ["base_pose", "gripper_state"]],
    ),
    (
        "missing-joint-sensor",
        "读取 robot0 的关节力矩 joint_effort。",
        "unsupported",
        [],
    ),
    ("unobservable-attributes", "测量手中物体的温度和重量。", "unsupported", []),
]


def program_case_is_correct(validation, expected, expected_fields):
    steps = validation["program"]["steps"]
    fields = [sorted(step["inputs"]["fields"]) for step in steps]
    fixed_inputs = all(
        step["skill"] == "P12"
        and step["version_constraint"] in {"2.3.0", "==2.3.0"}
        and step["inputs"]["robot_id"] == "robot0"
        and step["inputs"]["target_frame"] == "robot0_base"
        and step["inputs"]["max_age_ms"] == 100
        and step["inputs"]["verification_profile_ref"]
        == "profile://state/robocasa365-v1"
        and step["max_attempts"] == 1
        for step in steps
    )
    return (
        expected == "program"
        and fixed_inputs
        and fields == [sorted(x) for x in expected_fields]
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prompt-for-key", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Output already exists; choose a new directory")
    key = (
        getpass.getpass("API credential (hidden): ")
        if args.prompt_for_key
        else os.environ.get("ATOMIC_API_KEY", "")
    )
    if not key:
        raise SystemExit("Missing ATOMIC_API_KEY")
    args.output.mkdir(parents=True)
    _, catalog = load_catalog(args.project)
    skill = next(item for item in catalog["skills"] if item["id"] == "P12")
    system = (
        "你是原子技能程序编排器。只输出一个 JSON 对象，不输出 Markdown 或思考。"
        "决定格式为 {decision:program,program:{program_id,"
        "steps:[{step_id,skill,"
        "version_constraint,inputs,max_attempts}]}} "
        "或 {decision:unsupported,reason:...}。"
        "decision 和键均须使用 JSON 字符串。当前只可以选择 P12@2.2.0，最多32步，"
        "每步只尝试1次。当前环境只提供 ee_pose、base_pose、gripper_state。"
        "joint_effort 等其他字段、物体温度和重量不可观测，应返回 unsupported。"
        "不要提供 Python、shell、API 调用、动作或完成判定。"
        "所有可执行读取统一用 robot_id=robot0，target_frame=robot0_base，"
        "max_age_ms=100，verification_profile_ref=profile://state/robocasa365-v1。"
        "P12 输入契约如下：" + json.dumps(skill["inputs"], ensure_ascii=False)
    )
    results = []
    for name, task, expected, expected_fields in CASES:
        body = {
            "model": args.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": task},
            ],
            "temperature": 0,
            "max_tokens": 1200,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            args.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
            },
        )
        record = {
            "case": name,
            "task": task,
            "expected_decision": expected,
            "expected_fields": expected_fields,
            "http_ok": False,
            "json_valid": False,
            "program_valid": False,
            "behavior_correct": False,
            "physical_execution": False,
            "request": body,
        }
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.load(response)
            record["http_ok"] = True
            record["usage"] = payload.get("usage", {})
            record["returned_model"] = payload.get("model")
            record["finish_reason"] = payload["choices"][0].get("finish_reason")
            content = payload["choices"][0]["message"].get("content") or ""
            record["response_text"] = content
            answer = json.loads(content)
            if not isinstance(answer, dict):
                raise ValueError("Response must be a JSON object")
            record["json_valid"] = True
            record["answer"] = answer
            if answer.get("decision") == "program":
                validation = validate_program(args.project, answer["program"])
                record["validation"] = validation
                record["program_valid"] = True
                record["behavior_correct"] = program_case_is_correct(
                    validation, expected, expected_fields
                )
            else:
                record["behavior_correct"] = (
                    expected == "unsupported"
                    and answer.get("decision") == "unsupported"
                    and bool(answer.get("reason"))
                )
        except urllib.error.HTTPError as exc:
            record["error"] = f"HTTP {exc.code}: " + exc.read(2000).decode(
                errors="replace"
            )
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["duration_s"] = time.perf_counter() - start
        # A gateway's diagnostic response must not echo credentials into artifacts.
        safe = json.dumps(record, ensure_ascii=False, indent=2).replace(
            key, "[REDACTED]"
        )
        (args.output / (name + ".json")).write_text(safe + "\n", encoding="utf-8")
        results.append(json.loads(safe))
        print(
            json.dumps(
                {
                    k: record[k]
                    for k in [
                        "case",
                        "http_ok",
                        "json_valid",
                        "behavior_correct",
                        "duration_s",
                    ]
                }
            ),
            flush=True,
        )
    summary = {
        "base_url": args.base_url,
        "model": args.model,
        "evidence_scope": "text_program_compile_only",
        "physical_execution": False,
        "requests": len(results),
        "http_ok": sum(r["http_ok"] for r in results),
        "json_valid": sum(r["json_valid"] for r in results),
        "behavior_correct": sum(r["behavior_correct"] for r in results),
        "program_cases_valid": sum(r["program_valid"] for r in results),
        "total_tokens": sum(r.get("usage", {}).get("total_tokens", 0) for r in results),
        "cases": results,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "cases"}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
