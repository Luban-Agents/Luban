"""Read reviewed experiment results for the workbench."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

STATUS_REF = "experiments/workbench_status.json"
ARTIFACT_REFS = (
    STATUS_REF,
    "experiments/reports/原子技能六十四项实验验证报告20261003.docx",
)
def artifact_path(project: Path, reference: str) -> Path:
    if reference not in ARTIFACT_REFS:
        raise ValueError("Only reviewed project artifacts are allowed")
    path = project.resolve() / reference
    if path.resolve() != path or not path.is_file():
        raise ValueError("Artifact is missing or resolves outside its registered path")
    return path


def project_status(project: Path, catalog: dict[str, Any]) -> dict[str, Any]:
    path = project / STATUS_REF
    if not path.is_file():
        return {"available": False, "skills": []}
    status = json.loads(path.read_text(encoding="utf-8"))
    if status["catalog_version"] != catalog["catalog_version"]:
        raise ValueError("Reviewed experiment catalog version does not match")
    versions = {skill["id"]: skill["version"] for skill in catalog["skills"]}
    rows = status["skills"]
    if len(rows) != len(versions) or {row["skill_id"] for row in rows} != set(versions):
        raise ValueError(
            "Reviewed experiments must cover every catalog ID exactly once"
        )
    excluded = set(status["audit_excluded_invocation_ids"])
    for row in rows:
        if row["contract_version"] != versions[row["skill_id"]]:
            raise ValueError(f"Reviewed contract version mismatch: {row['skill_id']}")
        if row["status"] == "controlled_case_passed":
            selected = row["selected"]
            if not (
                selected["status"] == "succeeded"
                and selected["verdict"] == "passed"
                and selected["independent"] is True
                and selected["environment_executed"] is True
                and selected["invocation_id"] not in excluded
            ):
                raise ValueError(f"Unsupported controlled pass: {row['skill_id']}")
        elif row["status"] != "unverified_missing_vacuum_feedback":
            raise ValueError(f"Unknown reviewed experiment status: {row['status']}")
    passed = sum(row["status"] == "controlled_case_passed" for row in rows)
    summary = {
        "total_skills": len(rows),
        "reviewed_skills": len(rows),
        "controlled_passed_skills": passed,
        "unverified_skills": len(rows) - passed,
    }
    if isinstance(status.get("summary"), dict) and isinstance(
        status["summary"].get("v23_replacement_added_skills"), int
    ):
        summary["v23_replacement_added_skills"] = status["summary"][
            "v23_replacement_added_skills"
        ]
    return {
        **status,
        "available": True,
        "summary": summary,
        "artifacts": [
            {"ref": ref, "present": (project / ref).is_file()}
            for ref in ARTIFACT_REFS
        ],
    }
