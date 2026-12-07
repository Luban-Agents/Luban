import copy
import threading
from pathlib import Path
from types import SimpleNamespace

import evaluate_all as evaluate
import pytest

PROJECT = Path(__file__).resolve().parents[2]
TARGETS = {
    x["id"]: x
    for x in evaluate.read(PROJECT / "catalogs/v2.5/atomic_skills.json")["skills"]
}
DEFINITIONS = evaluate.read(PROJECT / "catalogs/v2.5/composite_programs.json")[
    "programs"
]
VERSIONS = {x["id"] + "@" + x["version"]: x for x in TARGETS.values()}


def success(skill="P01", uid="unique"):
    return {
        "invocation_id": uid,
        "skill_ref": skill + "@" + TARGETS[skill]["version"],
        "status": "succeeded",
        "duration_s": 0.2,
        "verification": {"verdict": "passed", "independent": True},
        "observation": {"environment_executed": True},
        "outputs": {"value": 1},
    }


def test_queue_covers_current_64_and_25_without_old_color_replacement(tmp_path):
    config = {"native_python": "native", "sdk_python": "sdk"}
    jobs = evaluate.make_jobs(PROJECT, tmp_path, config, 2, 10000, 4, DEFINITIONS)
    ids = set().union(*(set(j["skills"]) for j in jobs))
    assert ids == set(TARGETS)
    assert {j["group"] for j in jobs if j["group"]} == {d["group"] for d in DEFINITIONS}
    assert len([j for j in jobs if j["name"].startswith("panda-")]) == 2
    assert all("run_registered_perception.py" not in str(j["command"]) for j in jobs)
    for name in ["attribute-capture", "images", "state", "attrs", "depth", "combo"]:
        cmd = next(j["command"] for j in jobs if j["name"] == name)
        assert cmd[cmd.index("--trials") + 1] == "2"


@pytest.mark.parametrize(
    "change",
    [
        {"verification": {"verdict": "passed", "independent": False}},
        {"observation": {"environment_executed": False}},
        {"outputs": {}},
        {"status": "failed"},
        {"duration_s": float("nan")},
        {"duration_s": True},
        {"duration_s": 10.01},
        {"skill_ref": "P01@2.4.0"},
    ],
)
def test_success_flag_cannot_override_missing_or_invalid_evidence(change):
    row = success()
    row.update(change)
    assert not evaluate.result_passed(row, TARGETS, VERSIONS)


def test_preserved_original_contract_accepts_real_result():
    assert evaluate.result_passed(success(), TARGETS, VERSIONS)
    versions = copy.deepcopy(VERSIONS)
    versions["P01@2.5.0"]["inputs"]["required"] = []
    assert not evaluate.result_passed(success(), TARGETS, versions)


def test_missing_records_remain_in_the_denominator(tmp_path):
    job = {
        "name": "missing-native",
        "output": str(tmp_path / "missing"),
        "phase": "native",
        "skills": ["P01"],
        "group": None,
    }
    s = evaluate.aggregate_round(
        tmp_path, [job], 1, {"P01": TARGETS["P01"]}, VERSIONS, []
    )
    assert s["skills"][0]["attempted"] == 1
    assert s["skills"][0]["executed"] == 0
    assert not s["skills"][0]["meets_target"]
    assert not s["all_thresholds_met"]
    assert not s["qualifies_for_acceptance"]


def test_duplicate_invocation_is_not_counted_twice(tmp_path):
    jobs = []
    for i in range(2):
        directory = tmp_path / str(i)
        directory.mkdir()
        evaluate.save(directory / "summary.json", {"records": [{"result": success()}]})
        jobs.append(
            {
                "name": str(i),
                "output": str(directory),
                "phase": "native",
                "skills": ["P01"],
                "group": None,
            }
        )
    s = evaluate.aggregate_round(
        tmp_path, jobs, 2, {"P01": TARGETS["P01"]}, VERSIONS, []
    )
    assert s["skills"][0]["passed"] == 1
    assert s["skills"][0]["records"][1]["duplicate"]


@pytest.mark.parametrize(
    "independent,reset,attempts,expected",
    [
        (True, False, 1, 1),
        (False, False, 1, 0),
        (True, True, 1, 0),
        (True, False, 2, 0),
    ],
)
def test_composite_needs_actual_sequence_and_independent_steps(
    tmp_path, independent, reset, attempts, expected
):
    directory = tmp_path / "combo"
    trial = directory / "trial-000"
    trial.mkdir(parents=True)
    second = success("P02", "second")
    second["verification"]["independent"] = independent
    evaluate.save(
        trial / "result.json",
        {
            "passed": True,
            "reset_between_steps": reset,
            "max_attempts_per_step": 1,
            "program_result": {
                "status": "succeeded",
                "steps": [
                    {"skill": "P01", "attempts": 1, "result": success()},
                    {"skill": "P02", "attempts": attempts, "result": second},
                ],
            },
        },
    )
    single = tmp_path / "single" / "trial-000"
    single.mkdir(parents=True)
    evaluate.save(
        single / "result.json",
        {
            "results": {
                "P01": success("P01", "single-1"),
                "P02": success("P02", "single-2"),
            }
        },
    )
    jobs = [
        {
            "name": "images",
            "output": str(single.parent),
            "phase": "vision",
            "skills": ["P01", "P02"],
            "group": None,
        },
        {
            "name": "combo",
            "output": str(directory),
            "phase": "vision",
            "skills": [],
            "group": "vision",
        },
    ]
    d = [{"id": "C13", "name": "vision", "group": "vision", "steps": ["P01", "P02"]}]
    s = evaluate.aggregate_round(
        tmp_path, jobs, 1, {key: TARGETS[key] for key in ["P01", "P02"]}, VERSIONS, d
    )
    assert s["combinations"][0]["passed"] == expected


def test_gpu_picker_excludes_existing_compute_processes(monkeypatch):
    responses = iter(
        [
            SimpleNamespace(
                stdout="0, gpu0, 48000, 0\n1, gpu1, 48000, 0\n2, gpu2, 48000, 0\n"
            ),
            SimpleNamespace(stdout="gpu0, 999\n"),
        ]
    )
    monkeypatch.setattr(evaluate.subprocess, "run", lambda *a, **kw: next(responses))
    assert evaluate.available_gpus() == [1, 2]


def test_failed_job_does_not_prevent_next_job(monkeypatch, tmp_path):
    (tmp_path / "logs").mkdir()
    codes = iter([1, 0])

    class Process:
        def __init__(self, *args, **kwargs):
            self.pid = 1
            self.code = next(codes)

        def wait(self, **kwargs):
            return self.code

        def poll(self):
            return self.code

    monkeypatch.setattr(evaluate.subprocess, "Popen", Process)
    jobs = [{"name": str(i), "command": ["dummy"]} for i in range(2)]
    evaluate.run_jobs(jobs, {}, 1, tmp_path, set(), threading.Lock(), threading.Event())
    assert evaluate.read(tmp_path / "jobs/0.json")["returncode"] == 1
    assert evaluate.read(tmp_path / "jobs/1.json")["returncode"] == 0


def test_physical_control_uses_its_verified_simulation_clock():
    row = success("F02")
    row["duration_s"] = 120
    row["verification"]["metrics"] = {"duration_s": 35}
    assert evaluate.result_passed(row, TARGETS, VERSIONS)
    row = success("P09")
    row["duration_s"] = 4.01
    assert not evaluate.result_passed(row, TARGETS, VERSIONS)


def test_corrupt_json_is_kept_as_a_failed_attempt(tmp_path):
    directory = tmp_path / "corrupt"
    directory.mkdir()
    (directory / "summary.json").write_text("{broken")
    job = {
        "name": "corrupt",
        "output": str(directory),
        "phase": "native",
        "skills": ["P01"],
        "group": None,
    }
    summary = evaluate.aggregate_round(
        tmp_path, [job], 1, {"P01": TARGETS["P01"]}, VERSIONS, []
    )
    assert summary["skills"][0]["passed"] == 0
    assert summary["skills"][0]["attempted"] == 1
    assert summary["evidence_errors"][0]["source"].endswith("summary.json")
    assert (tmp_path / "failures.jsonl").read_text()


@pytest.mark.parametrize(
    "atomic_passes,combo_passes,atomic_met,combo_met",
    [(45, 30, False, True), (46, 29, True, False), (46, 30, True, True)],
)
def test_formal_50_trial_threshold_boundaries(
    tmp_path, atomic_passes, combo_passes, atomic_met, combo_met
):
    for i in range(50):
        first = success("P01", f"single-{i}-1")
        second = success("P02", f"single-{i}-2")
        if i >= atomic_passes:
            first["status"] = "failed"
            first["verification"]["verdict"] = "failed"
        evaluate.save(
            tmp_path / f"single/trial-{i:03d}/result.json",
            {"results": {"P01": first, "P02": second}},
        )
        a, b = success("P01", f"combo-{i}-1"), success("P02", f"combo-{i}-2")
        good = i < combo_passes
        if not good:
            b["status"] = "failed"
            b["verification"]["verdict"] = "failed"
        evaluate.save(
            tmp_path / f"combo/trial-{i:03d}/result.json",
            {
                "passed": good,
                "reset_between_steps": False,
                "max_attempts_per_step": 1,
                "program_result": {
                    "status": "succeeded" if good else "failed",
                    "steps": [
                        {"skill": "P01", "attempts": 1, "result": a},
                        {"skill": "P02", "attempts": 1, "result": b},
                    ],
                },
            },
        )
    jobs = [
        {
            "name": "images",
            "output": str(tmp_path / "single"),
            "phase": "vision",
            "skills": ["P01", "P02"],
            "group": None,
        },
        {
            "name": "combo",
            "output": str(tmp_path / "combo"),
            "phase": "vision",
            "skills": [],
            "group": "vision",
        },
    ]
    definitions = [
        {"id": "C13", "name": "vision", "group": "vision", "steps": ["P01", "P02"]}
    ]
    summary = evaluate.aggregate_round(
        tmp_path,
        jobs,
        50,
        {k: TARGETS[k] for k in ["P01", "P02"]},
        VERSIONS,
        definitions,
    )
    assert summary["skills"][0]["passed"] == atomic_passes
    assert summary["skills"][0]["meets_target"] is atomic_met
    assert summary["combinations"][0]["passed"] == combo_passes
    assert summary["combinations"][0]["meets_target"] is combo_met


def test_gpu_whitelist_never_expands_to_other_idle_cards(monkeypatch):
    def query(command, **kwargs):
        if "--query-compute-apps=gpu_uuid,pid" in command:
            return SimpleNamespace(stdout="")
        return SimpleNamespace(
            stdout="\n".join(f"{i}, uuid-{i}, 48000, 0" for i in range(8))
        )

    monkeypatch.setattr(evaluate.subprocess, "run", query)
    monkeypatch.setenv("ATOMIC_ALLOWED_GPU_IDS", "0,1,2,3")
    assert evaluate.available_gpus() == [0, 1, 2, 3]
    with pytest.raises(ValueError, match="outside"):
        evaluate.available_gpus([4, 5])
    with pytest.raises(ValueError, match="two through four"):
        evaluate.available_gpus([0, 1, 2, 3, 4])


def test_gpu_transition_wait_keeps_the_same_requested_devices(monkeypatch):
    clock = [0.0]
    calls = []

    def query(requested):
        calls.append(list(requested))
        if len(calls) == 1:
            raise RuntimeError("Previous owned CUDA context is still releasing")
        return list(requested)

    monkeypatch.setattr(evaluate, "_available_gpus_now", query)
    monkeypatch.setattr(evaluate.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        evaluate.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    assert evaluate.available_gpus([0, 1, 2, 3], wait_seconds=5) == [0, 1, 2, 3]
    assert calls == [[0, 1, 2, 3], [0, 1, 2, 3]]
    assert clock[0] == 2


def test_gpu_wait_is_bounded_and_does_not_override_busy_jobs(monkeypatch):
    clock = [0.0]

    def busy(requested):
        raise RuntimeError("A requested GPU is busy")

    monkeypatch.setattr(evaluate, "_available_gpus_now", busy)
    monkeypatch.setattr(evaluate.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        evaluate.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    with pytest.raises(RuntimeError, match="busy"):
        evaluate.available_gpus([0, 1, 2, 3], wait_seconds=5)
    assert clock[0] == 5
