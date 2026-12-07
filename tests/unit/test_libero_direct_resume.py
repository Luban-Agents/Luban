from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts/eval_libero_pi05_subtasks_direct.py"
)


def argv(output: Path, *flags: str) -> list[str]:
    return [
        str(SCRIPT),
        "--output",
        str(output),
        "--checkpoint",
        "checkpoint",
        "--task-indices",
        "0",
        "--config",
        "config",
        "--dataset-root",
        "dataset",
        "--tokenizer",
        "tokenizer",
        *flags,
    ]


def test_fresh_run_refuses_an_existing_log(tmp_path, monkeypatch) -> None:
    log = tmp_path / "episodes.jsonl"
    episode = {"global_task_index": 0, "episode_index": 0, "success": False}
    log.write_text(json.dumps(episode) + "\n")
    monkeypatch.setattr(sys, "argv", argv(tmp_path))

    with pytest.raises(SystemExit, match="Use --resume"):
        runpy.run_path(str(SCRIPT), run_name="__main__")

    assert log.read_text().splitlines() == [json.dumps(episode)]


def test_resume_counts_the_first_outcome_and_runs_only_new_episodes(
    tmp_path, monkeypatch
) -> None:
    import luban.backends.skills.pi05_libero as backend_module
    import luban.environments.benchmarks.libero as env_module

    class Backend:
        def __init__(self, **kwargs):
            pass

        def predict(self, inputs):
            return inputs

        def close(self):
            pass

    resets = []

    class Environment:
        def __init__(self, **kwargs):
            pass

        def resolve_suite(self, suite):
            if suite == "libero_10":
                return [
                    {
                        "instruction": "pick the mug",
                        "task_id": 0,
                        "name": "mug",
                        "init_state_count": 2,
                    }
                ]
            return []

        def reset(self, task):
            resets.append(task["episode_index"])
            return {}

        def execute(self, action, execute_steps):
            return {"observation": {}, "task_success": True}

        def close(self):
            pass

    monkeypatch.setattr(backend_module, "LiberoPi05PolicyBackend", Backend)
    monkeypatch.setattr(env_module, "LiberoEnvironment", Environment)
    monkeypatch.setattr(
        sys, "argv", argv(tmp_path, "--resume", "--episodes-per-task", "2")
    )
    script = runpy.run_path(str(SCRIPT))
    main = script["main"]
    monkeypatch.setitem(
        main.__globals__, "load_prompts", lambda root: {0: "pick the mug"}
    )

    episode = {"global_task_index": 0, "episode_index": 0, "success": False}
    log = tmp_path / "episodes.jsonl"
    log.write_text(
        json.dumps(episode) + "\n" + json.dumps({**episode, "success": True}) + "\n"
    )
    main()

    summary = json.loads((tmp_path / "summary.json").read_text())
    assert resets == [1]
    assert summary["episodes"] == 2
    assert summary["successes"] == 1
    assert summary["results"][0] == episode
    assert len(log.read_text().splitlines()) == 3
