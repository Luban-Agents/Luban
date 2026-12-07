from __future__ import annotations

import importlib
import json
from pathlib import Path


def test_progress_deduplicates_and_excludes_rejected_original_pass(
    monkeypatch, tmp_path
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = importlib.import_module("summarize_catalog_progress")
    root = tmp_path / "batch"
    case = root / "case"
    case.mkdir(parents=True)
    result = {
        "invocation_id": "a05-speed-case",
        "skill_ref": {"skill_id": "A05", "version": "2.2.0"},
        "status": "succeeded",
        "observation": {"environment_executed": True},
        "verification": {
            "verdict": "passed",
            "independent": True,
            "reason": "original weaker verifier",
        },
    }
    (case / "result.json").write_text(json.dumps({"result": result}))
    (case / "summary.json").write_text(json.dumps({"records": [{"result": result}]}))
    (case / "strict_verification_audit.json").write_text(
        json.dumps(
            {
                "excluded_invocations": {
                    result["invocation_id"]: {
                        "reason": "Actual speed exceeded supplied limit"
                    }
                }
            }
        )
    )
    requirements = tmp_path / "requirements.json"
    requirements.write_text(
        json.dumps(
            {
                "catalog_version": "2.2.0",
                "skills": [{"id": "A05", "name": "set_discrete_switch"}],
            }
        )
    )
    output = tmp_path / "report"
    monkeypatch.setattr(
        "sys.argv",
        [
            "summarize_catalog_progress.py",
            "--requirements",
            str(requirements),
            "--root",
            str(root),
            "--output",
            str(output),
        ],
    )
    module.main()
    report = json.loads((output / "progress_64.json").read_text())
    assert report["unique_runtime_invocations"] == 1
    assert report["audit_excluded_runtime_invocations"] == 1
    assert report["skills_with_independently_passed_case"] == 0
    assert report["rows"][0]["status"] == "attempted_without_verified_case"
    assert "Actual speed exceeded supplied limit" in report["rows"][0]["reasons"]
    assert (
        json.loads((case / "result.json").read_text())["result"]["status"]
        == "succeeded"
    )


ROOT = Path(__file__).resolve().parents[2]


def test_v23_replacement_catalog_consistency():
    catalog = json.loads(
        (ROOT / "catalogs/v2.3/atomic_skills.json").read_text(encoding="utf-8")
    )
    ids = {s["id"] for s in catalog["skills"]}
    migration = json.loads(
        (ROOT / "catalogs/v2.3/migration_v2_2_to_v2_3.json").read_text(encoding="utf-8")
    )
    removed = {r["id"] for r in migration["removed"]}
    added = {a["id"] for a in migration["added"]}
    assert removed == {"G07", "G08"}
    assert removed.isdisjoint(ids)
    assert added == {"G11", "G12"}
    assert added <= ids
    assert all(s["version"] == "2.3.0" for s in catalog["skills"])
    assert len(catalog["skills"]) == 64
