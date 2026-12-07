"""Summarize preserved invocation wall time without inventing simulator time."""

import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def summarize(values):
    values = sorted(values)
    if not values:
        return {
            key: None
            for key in ["mean_s", "median_s", "p95_s", "min_s", "max_s", "sum_s"]
        }
    return {
        "mean_s": statistics.fmean(values),
        "median_s": statistics.median(values),
        "p95_s": values[math.ceil(0.95 * len(values)) - 1],
        "min_s": values[0],
        "max_s": values[-1],
        "sum_s": sum(values),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    names = {
        x["id"]: x["name"]
        for x in json.loads((args.evidence / "summary.json").read_text())["skills"]
    }
    by_skill, by_round = defaultdict(list), defaultdict(list)
    invocations = set()
    composite_missing = 0
    for file in sorted(args.evidence.glob("evaluation-*/attempts.jsonl")):
        rows = [
            json.loads(line) for line in file.read_text().splitlines() if line.strip()
        ]
        atomic = [row for row in rows if row["kind"] == "atomic"]
        assert len(atomic) == 3200
        assert Counter(row["id"] for row in atomic) == {key: 50 for key in names}
        for row in atomic:
            duration = row["duration_s"]
            assert (
                isinstance(duration, (int, float))
                and math.isfinite(duration)
                and duration >= 0
            )
            assert row["invocation_id"] not in invocations
            invocations.add(row["invocation_id"])
            by_skill[row["id"]].append(row)
            by_round[(file.parent.name, row["id"])].append(row)
        composite_missing += sum(
            row["kind"] == "composite" and "duration_s" not in row for row in rows
        )

    def aggregate(skill, rows, round_name="all"):
        result = {
            "round": round_name,
            "skill_id": skill,
            "name": names[skill],
            "attempted": len(rows),
            "passed": sum(row["passed"] for row in rows),
            "wall_time_samples": len(rows),
            "wall_time_basis": (
                "SkillRuntime monotonic invocation duration; "
                "preparation, execution and verification included"
            ),
            "simulation_time_samples": 0,
            "simulation_mean_s": None,
            "simulation_time_status": (
                "not present in preserved attempts; requires original backend outputs"
            ),
        }
        result.update(
            {
                "wall_" + key: value
                for key, value in summarize([row["duration_s"] for row in rows]).items()
            }
        )
        successful = [row["duration_s"] for row in rows if row["passed"]]
        result["successful_wall_mean_s"] = (
            statistics.fmean(successful) if successful else None
        )
        return result

    totals = [aggregate(skill, rows) for skill, rows in sorted(by_skill.items())]
    rounds = [
        aggregate(skill, rows, round_name)
        for (round_name, skill), rows in sorted(by_round.items())
    ]
    for name, rows in [
        ("skill_timing.tsv", totals),
        ("round_skill_timing.tsv", rounds),
    ]:
        with (args.output / name).open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
    summary = {
        "atomic_invocations": len(invocations),
        "skills": len(totals),
        "rounds": len({key[0] for key in by_round}),
        "wall_time_samples": len(invocations),
        "atomic_passed": sum(row["passed"] for row in totals),
        "simulation_time_samples_in_attempts": 0,
        "composite_attempts_without_duration": composite_missing,
        "source": str(args.evidence.resolve()),
        "timing": totals,
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    text = [
        "# 历史64项技能实际耗时",
        "",
        f"已核对{summary['rounds']}轮、64项技能，共{len(invocations)}次独立调用。每项每轮50次，累计每项150次，实际耗时记录完整。",
        "",
        "duration_s由SkillRuntime使用单调时钟测量，包含调用内准备、执行与验证，不包含外层场景创建和模型服务启动。该值为实际耗时，不能解释为仿真时间。各调用可能并发，其耗时之和也不是整批评测的实际历时。",
        "",
        "保留的attempts.jsonl没有仿真时间字段，表中以缺失标记，未用输入的计划时长代替。原始后端输出和轨迹仍保存在41852主机的证据归档，必要时可以补提取。组合尝试汇总也没有独立时长字段。",
        "",
        "|编号|技能|调用数|平均实际耗时/秒|中位数/秒|P95/秒|最大值/秒|",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in totals:
        text.append(
            f"|{row['skill_id']}|{row['name']}|{row['attempted']}|{row['wall_mean_s']:.6f}|{row['wall_median_s']:.6f}|{row['wall_p95_s']:.6f}|{row['wall_max_s']:.6f}|"
        )
    (args.output / "report.md").write_text("\n".join(text) + "\n")
    print(
        json.dumps(
            {
                key: summary[key]
                for key in [
                    "atomic_invocations",
                    "skills",
                    "rounds",
                    "wall_time_samples",
                    "atomic_passed",
                ]
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
