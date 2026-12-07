"""Create a deduplicated, explicitly incomplete 64-row evidence progress matrix."""

from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path


def runtime_results(value):
    if isinstance(value, dict):
        if {"invocation_id", "skill_ref", "verification", "status"} <= value.keys():
            yield value
        else:
            for item in value.values():
                yield from runtime_results(item)
    elif isinstance(value, list):
        for item in value:
            yield from runtime_results(item)


def skill_id(result):
    ref = result["skill_ref"]
    if isinstance(ref, dict):
        return ref.get("skill_id", ref.get("id"))
    return str(ref).split("@")[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    requirements = json.loads(args.requirements.read_text())
    records = {}
    excluded = {}
    for path in sorted(args.root.rglob("*verification_audit.json")):
        audit = json.loads(path.read_text())
        for invocation_id, detail in audit.get("excluded_invocations", {}).items():
            excluded[invocation_id] = {**detail, "audit_path": str(path)}
    files = sorted(
        [*args.root.glob("*/summary.json"), *args.root.rglob("*result.json")]
    )
    for path in files:
        if any(part in {"tmp", "cache"} for part in path.relative_to(args.root).parts):
            continue
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for result in runtime_results(raw):
            ref = skill_id(result)
            if ref is None:
                continue
            item = {"skill": ref, "source_result": str(path), "result": result}
            key = result["invocation_id"]
            if key not in records or path.name.endswith("result.json"):
                records[key] = item
    rows = []
    for specification in requirements["skills"]:
        cases = [v for v in records.values() if v["skill"] == specification["id"]]
        passed = [
            v
            for v in cases
            if v["result"]["verification"]["verdict"] == "passed"
            and v["result"]["verification"]["independent"]
            and v["result"]["status"] == "succeeded"
            and bool((v["result"].get("observation") or {}).get("environment_executed"))
            and v["result"]["invocation_id"] not in excluded
        ]
        excluded_cases = [
            excluded[v["result"]["invocation_id"]]
            for v in cases
            if v["result"]["invocation_id"] in excluded
        ]
        rows.append(
            {
                "skill_id": specification["id"],
                "name": specification["name"],
                "current_batch_runtime_invocations": len(cases),
                "independently_passed_invocations": len(passed),
                "audit_excluded_invocations": len(excluded_cases),
                "audit_evidence": list(
                    dict.fromkeys(v["audit_path"] for v in excluded_cases)
                ),
                "status": "has_verified_case"
                if passed
                else "attempted_without_verified_case"
                if cases
                else "pending_or_infrastructure_only",
                "evidence": [v["source_result"] for v in cases],
                "reasons": list(
                    dict.fromkeys(
                        [
                            v["result"]["verification"]["reason"]
                            for v in cases
                            if v["result"]["verification"]["verdict"] != "passed"
                        ]
                        + [v["reason"] for v in excluded_cases]
                    )
                ),
            }
        )
    summary = {
        "generated_at_s": time.time(),
        "scope": (
            "current batch only; prior followup results not included; "
            "not a final conclusion"
        ),
        "catalog_version": requirements["catalog_version"],
        "unique_runtime_invocations": len(records),
        "audit_excluded_runtime_invocations": len(set(records) & set(excluded)),
        "skills_with_any_runtime_invocation": sum(
            bool(r["current_batch_runtime_invocations"]) for r in rows
        ),
        "skills_with_independently_passed_case": sum(
            bool(r["independently_passed_invocations"]) for r in rows
        ),
        "rows": rows,
    }
    (args.output / "progress_64.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    with (args.output / "progress_64.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "skill_id",
                "name",
                "status",
                "current_batch_runtime_invocations",
                "independently_passed_invocations",
                "audit_excluded_invocations",
                "audit_evidence",
                "evidence",
                "reasons",
            ],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **row,
                    "evidence": " | ".join(row["evidence"]),
                    "reasons": " | ".join(row["reasons"]),
                    "audit_evidence": " | ".join(row["audit_evidence"]),
                }
            )
    print(
        json.dumps(
            {
                k: summary[k]
                for k in [
                    "unique_runtime_invocations",
                    "skills_with_any_runtime_invocation",
                    "skills_with_independently_passed_case",
                ]
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
