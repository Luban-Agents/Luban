from __future__ import annotations

import csv
import io
import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from atomic_skill_app.catalog import catalog_report, report_csv
from atomic_skill_app.project_status import STATUS_REF, artifact_path

ROOT = Path(__file__).resolve().parents[2]
needs_reviewed_status = pytest.mark.skipif(
    not (ROOT / STATUS_REF).is_file(),
    reason="reviewed experiment status file is not part of this distribution",
)


@pytest.fixture
def reviewed_project(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "catalogs", tmp_path / "catalogs")
    (tmp_path / "experiments").mkdir()
    shutil.copyfile(ROOT / STATUS_REF, tmp_path / STATUS_REF)
    return tmp_path


@needs_reviewed_status
def test_current_results_do_not_upgrade_frozen_catalog_maturity():
    report = catalog_report(ROOT)
    status = report["project_status"]
    assert status["summary"] == {
        "total_skills": 64,
        "reviewed_skills": 64,
        "controlled_passed_skills": 64,
        "unverified_skills": 0,
        "v23_replacement_added_skills": 2,
    }
    flight = next(row for row in report["skills"] if row["id"] == "F01")
    assert flight["stage"] == "declared"
    assert flight["latest_verification"]["status"] == "controlled_case_passed"
    calibration = next(row for row in report["skills"] if row["id"] == "G11")
    assert calibration["latest_verification"]["selected"] is not None
    assert calibration["latest_verification"]["selected"]["independent"] is True
    response = next(row for row in report["skills"] if row["id"] == "G12")
    assert response["latest_verification"]["status"] == "controlled_case_passed"
    assert report["current_physical_bindings"] == 0
    assert status["paired_evaluation"]["eligible"] is False
    assert status["runtime"]["strict_passed"] == 2


@needs_reviewed_status
@pytest.mark.parametrize(
    "change", ["version", "duplicate", "single_source", "excluded"]
)
def test_incompatible_or_unsupported_review_cannot_claim_controlled_pass(
    reviewed_project: Path, change: str
):
    path = reviewed_project / STATUS_REF
    status = json.loads(path.read_text())
    if change == "version":
        status["catalog_version"] = "2.1.0"
    elif change == "duplicate":
        status["skills"][-1] = status["skills"][0]
    elif change == "single_source":
        status["skills"][0]["selected"]["independent"] = False
    else:
        status["audit_excluded_invocation_ids"].append(
            status["skills"][0]["selected"]["invocation_id"]
        )
    path.write_text(json.dumps(status))
    with pytest.raises(ValueError):
        catalog_report(reviewed_project)


@needs_reviewed_status
def test_installation_without_reviewed_experiments_reports_unavailable(
    reviewed_project,
):
    (reviewed_project / STATUS_REF).unlink()
    report = catalog_report(reviewed_project)
    assert report["project_status"]["available"] is False
    assert report["stage_counts"]["verified"] == 8
    assert all(row["latest_verification"] is None for row in report["skills"])


def test_artifact_download_rejects_private_paths_and_symlinks(tmp_path):
    for ref in ["experiments/unregistered.json", "experiments/../README.md"]:
        with pytest.raises(ValueError):
            artifact_path(ROOT, ref)
    (tmp_path / "experiments").mkdir()
    private = tmp_path / "private.txt"
    private.write_text("private")
    (tmp_path / STATUS_REF).symlink_to(private)
    with pytest.raises(ValueError):
        artifact_path(tmp_path, STATUS_REF)


@needs_reviewed_status
def test_csv_keeps_latest_result_separate_from_historical_stage():
    rows = list(csv.DictReader(io.StringIO(report_csv(catalog_report(ROOT)))))
    flight = next(row for row in rows if row["ID"] == "F01")
    assert flight["目录阶段"] == "declared"
    assert flight["最新实验结果"] == "controlled_case_passed"
    assert "cf2x_full_envelope_r10" in flight["最新结果引用"]
    calibration = next(row for row in rows if row["ID"] == "G11")
    assert calibration["最新实验结果"] == "controlled_case_passed"
    assert "G11_result.json" in calibration["最新结果引用"]
