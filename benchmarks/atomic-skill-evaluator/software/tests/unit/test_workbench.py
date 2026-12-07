from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

import pytest

from atomic_skill_app.catalog import catalog_report, evidence_path, validate_program
from atomic_skill_app.demo import run_state_demo
from atomic_skill_app.replay import replay_program, summarize_trace

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def project_copy(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "catalogs", tmp_path / "catalogs")
    for path in (tmp_path / "catalogs").rglob("*.json"):
        path.chmod(path.stat().st_mode | 0o200)
    return tmp_path


def test_frozen_report_preserves_maturity_and_does_not_claim_live_bindings():
    report = catalog_report(ROOT)
    assert report["valid"] is True
    assert report["stage_counts"] == {
        "declared": 55,
        "backend_bound": 1,
        "verified": 8,
        "evolved": 0,
        "promoted": 0,
    }
    assert report["current_physical_bindings"] == 0
    assert report["evidence_scope"] == "historical_probe_evidence"
    p01 = next(row for row in report["skills"] if row["id"] == "P01")
    assert p01["runtime_attestation_gap"] is True
    assert p01["historical_runtime_status_counts"]["unverified"] > 0


def test_missing_evidence_is_reported_as_a_validation_failure(project_copy):
    report = catalog_report(project_copy)
    reference = next(row for row in report["skills"] if row["id"] == "P01")["evidence"][
        0
    ]["ref"]
    (project_copy / reference).unlink()
    updated = catalog_report(project_copy)
    assert updated["valid"] is False
    assert any(reference in issue for issue in updated["issues"])
    assert updated["stage_counts"]["verified"] == 8


def test_maturity_and_display_stage_cannot_silently_disagree(project_copy):
    path = project_copy / "catalogs/v2.3/atomic_skills.json"
    catalog = json.loads(path.read_text())
    catalog["skills"][0]["progress"]["stage"] = "declared"
    path.write_text(json.dumps(catalog))
    report = catalog_report(project_copy)
    assert report["valid"] is False
    assert any("differs from maturity" in issue for issue in report["issues"])


@pytest.mark.parametrize(
    "reference", ["/etc/passwd", "catalogs/v2.2/evidence/../../../../README.md"]
)
def test_evidence_viewer_rejects_paths_outside_the_evidence_tree(reference):
    with pytest.raises(ValueError):
        evidence_path(ROOT, reference)


def test_evidence_viewer_rejects_symlinks_to_private_files(tmp_path):
    evidence = tmp_path / "catalogs/v2.2/evidence"
    evidence.mkdir(parents=True)
    private = tmp_path / "private.txt"
    private.write_text("private")
    (evidence / "link.json").symlink_to(private)
    with pytest.raises(ValueError):
        evidence_path(tmp_path, "catalogs/v2.2/evidence/link.json")


def test_program_validation_is_compile_only_and_rejects_missing_inputs():
    payload = json.loads((ROOT / "examples/p01_program.json").read_text())
    result = validate_program(ROOT, payload)
    assert result["valid"] is True
    assert result["executed"] is False
    assert result["resolved_contracts"] == ["P01@2.3.0"]
    del payload["steps"][0]["inputs"]["frame_id"]
    with pytest.raises(ValueError, match="invalid inputs"):
        validate_program(ROOT, payload)


def test_wildcard_replay_is_pinned_to_the_resolved_catalog_version(tmp_path):
    program = json.loads((ROOT / "examples/p01_program.json").read_text())
    program["steps"][0]["version_constraint"] = "*"
    program_path = tmp_path / "program.json"
    program_path.write_text(json.dumps(program))
    trace_path = tmp_path / "trace.jsonl"
    trace_path.write_text(
        json.dumps({"skill_ref": "P01@2.1.0-draft.1", "status": "succeeded"}) + "\n"
    )
    with pytest.raises(ValueError, match="version mismatch"):
        replay_program(ROOT, program_path, trace_path)


def test_completed_replay_remains_offline_evidence(tmp_path):
    program_path = ROOT / "examples/p01_program.json"
    trace_path = tmp_path / "trace.jsonl"
    trace_path.write_text(
        json.dumps({"skill_ref": "P01@2.3.0", "status": "succeeded"}) + "\n"
    )
    result = replay_program(ROOT, program_path, trace_path)
    assert result["physical_execution"] is False
    assert result["evidence_scope"] == "offline_replay"
    assert result["remaining_records"] == 0
    assert result["result"]["steps"][0]["result"]["replayed"] is True


def test_unfinished_invocation_is_not_an_executable_replay_result(tmp_path):
    path = tmp_path / "trace.jsonl"
    path.write_text(
        json.dumps(
            {
                "event_type": "invocation_requested",
                "invocation_id": "one",
                "skill_ref": "P01",
            }
        )
        + "\n"
    )
    with pytest.raises(ValueError, match="without finalization"):
        summarize_trace(path)


def test_demo_runs_the_real_interface_but_keeps_synthetic_provenance(tmp_path):
    result = run_state_demo(ROOT, tmp_path)
    assert result["physical_execution"] is False
    assert result["evidence_scope"] == "synthetic_interface_demo"
    assert result["result"]["status"] == "unverified"
    assert result["result"]["verification"]["independent"] is False
    trace = summarize_trace(tmp_path / "runtime_events.jsonl")
    assert trace["invocation_count"] == 1
    assert trace["records"][0]["status"] == "unverified"



def test_independent_source_does_not_import_the_unified_agent():
    for path in [*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert all(not name.startswith("luban") for name in names), path
