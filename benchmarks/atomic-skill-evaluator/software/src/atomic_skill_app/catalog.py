"""Read frozen contracts and report evidence without upgrading their maturity."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from omni_atomic_skills import AtomicProgram, AtomicProgramExecutor, SkillRegistry

from . import SOFTWARE_NAME, __version__
from .project_status import project_status

CATALOG_REF = "catalogs/v2.3/atomic_skills.json"
STAGES = ("declared", "backend_bound", "verified", "evolved", "promoted")


def evidence_path(project: Path, reference: str) -> Path:
    """Only frozen catalog evidence can be exposed by the web application."""
    if not reference.startswith("catalogs/v2.2/evidence/"):
        raise ValueError("Only catalog evidence references are allowed")
    base = (project / "catalogs/v2.2/evidence").resolve()
    path = (project / reference).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError(
            "Evidence does not exist within the catalog evidence directory"
        )
    return path


def load_catalog(project: Path) -> tuple[SkillRegistry, dict[str, Any]]:
    path = project / CATALOG_REF
    registry = SkillRegistry.load_json_files([path])
    return registry, json.loads(path.read_text(encoding="utf-8"))


def catalog_report(project: Path) -> dict[str, Any]:
    registry, catalog = load_catalog(project)
    current = project_status(project, catalog)
    latest = {row["skill_id"]: row for row in current["skills"]}
    issues: list[str] = []
    rows = []
    references: set[str] = set()
    for skill in catalog["skills"]:
        progress = skill.get("progress", {})
        stage = progress.get("stage", skill.get("maturity", "declared"))
        if stage not in STAGES:
            issues.append(f"{skill['id']}: unknown progress stage {stage!r}")
        if progress.get("stage") and progress["stage"] != skill.get("maturity"):
            issues.append(f"{skill['id']}: progress stage differs from maturity")
        evidence = progress.get("evidence", [])
        if stage != "declared" and not evidence:
            issues.append(f"{skill['id']}: advanced stage has no evidence references")
        evidence_rows = []
        runtime_counts: Counter[str] = Counter()
        for reference in evidence:
            references.add(reference)
            try:
                path = evidence_path(project, reference)
                present = True
                size = path.stat().st_size
                if path.suffix == ".jsonl":
                    events = [
                        json.loads(line)
                        for line in path.read_text(encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                    runtime_counts.update(
                        str(event.get("data", {}).get("status", "missing"))
                        for event in events
                        if event.get("event_type") == "invocation_finalized"
                        and str(event.get("skill_ref", "")).split("@")[0] == skill["id"]
                    )
            except ValueError:
                present = False
                size = 0
                issues.append(f"{skill['id']}: missing or invalid evidence {reference}")
            evidence_rows.append({"ref": reference, "present": present, "bytes": size})
        rows.append(
            {
                "id": skill["id"],
                "name": skill["name"],
                "name_zh": skill.get("name_zh", ""),
                "category": skill["category"],
                "stage": stage,
                "contract_version": skill["version"],
                "progress_version": progress.get("version", ""),
                "description": skill.get("description", ""),
                "required_capabilities": skill.get("requires_capabilities", []),
                "measured": progress.get("measured", ""),
                "measurement_note": (
                    "旧运动证据中的路径和速度曾使用 commanded delta；"
                    "实际观测差分统计已在独立短实验中修复，不用旧速度字段证明实际限速。"
                    if skill["id"] in {"M01", "M02", "M03", "M04"}
                    else ""
                ),
                "next_step": progress.get("next_step", ""),
                "evidence": evidence_rows,
                "historical_runtime_status_counts": dict(runtime_counts),
                "runtime_attestation_gap": stage == "verified"
                and runtime_counts.get("succeeded", 0) == 0,
                "contract": skill,
                "latest_verification": latest.get(skill["id"]),
            }
        )
    return {
        "software_name": SOFTWARE_NAME,
        "software_version": __version__,
        "generated_at": datetime.now(UTC).isoformat(),
        "catalog_version": catalog["catalog_version"],
        "upstream_commit": "bc37672c7baa68c50effdb464ee56e2746bd9dae",
        "valid": not issues,
        "issues": issues,
        "summary": registry.summary(),
        "stage_counts": {
            stage: sum(row["stage"] == stage for row in rows) for stage in STAGES
        },
        "category_counts": dict(Counter(row["category"] for row in rows)),
        "evidence_file_count": len(references),
        "current_physical_bindings": 0,
        "evidence_scope": "historical_probe_evidence",
        "project_status": current,
        "notes": [
            "verified 表示冻结目录中的历史探针状态，不代表本次重新执行或全部能力验证。",
            "本界面当前没有接通 GPU 模型服务或机器人控制，不能直接执行物理技能。",
            "最新受控实验与冻结目录阶段分别展示；通过范围以逐项复核记录为准。",
            "目录 v2.3 移除 G07/G08（仿真SDK无真空反馈通道，审计留档）并新增 G11/G12；"
            "62 项保留契约文本未变、版本号随目录迁移至 2.3.0。",
            "离线回放只重现控制流，不产生新的机器人成功或进化晋级证据。",
        ],
        "skills": rows,
    }


def report_csv(report: dict[str, Any]) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "ID",
            "名称",
            "类别",
            "契约版本",
            "目录阶段",
            "证据文件数",
            "验证范围",
            "下一步",
            "最新实验结果",
            "最新验证范围",
            "最新结果引用",
        ]
    )
    for row in report["skills"]:
        latest = row.get("latest_verification") or {}
        writer.writerow(
            [
                row["id"],
                row["name_zh"],
                row["category"],
                row["contract_version"],
                row["stage"],
                len(row["evidence"]),
                row["measured"]
                + ("；" + row["measurement_note"] if row["measurement_note"] else ""),
                row["next_step"],
                latest.get("status", "not_loaded"),
                latest.get("scope_note", ""),
                (latest.get("selected") or {}).get("evidence_ref", ""),
            ]
        )
    return stream.getvalue()


class _CompileOnlyRunner:
    def run(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("compile-only operation cannot execute a skill")


def validate_program(project: Path, payload: dict[str, Any]) -> dict[str, Any]:
    registry, _ = load_catalog(project)
    program = AtomicProgram.from_dict(payload)
    compiled = AtomicProgramExecutor(registry, _CompileOnlyRunner()).compile(program)
    return {
        "valid": True,
        "executed": False,
        "program": program.to_dict(),
        "resolved_contracts": [str(contract.ref) for contract in compiled.contracts],
        "note": "静态契约校验通过；运行时引用、当前能力和真实验证仍需执行阶段检查。",
    }
