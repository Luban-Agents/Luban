from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "configured_experiments", ROOT / "scripts/run_configured_experiment.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def configured_api(tmp_path, monkeypatch, key_file):
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "output_root": str(tmp_path / "results"),
                "api": {
                    "base_url": "https://example.invalid/v1",
                    "model": "test-model",
                    "key_file": str(key_file),
                    "timeout_seconds": 30,
                },
            }
        )
    )
    monkeypatch.delenv("ATOMIC_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["runner", "api", "--config", str(config)])


def test_private_key_is_passed_only_in_child_environment(tmp_path, monkeypatch, capsys):
    key = tmp_path / "api.key"
    secret = "unit-test-secret"
    key.write_text(secret)
    key.chmod(0o600)
    configured_api(tmp_path, monkeypatch, key)
    calls = []
    monkeypatch.setattr(
        runner.subprocess,
        "run",
        lambda command, **kwargs: (
            calls.append((command, kwargs)) or SimpleNamespace(returncode=0)
        ),
    )
    assert runner.main() == 0
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert kwargs["env"]["ATOMIC_API_KEY"] == secret
    assert secret not in " ".join(command)
    assert secret not in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["public", "symlink"])
def test_public_or_symlink_credentials_are_rejected(tmp_path, monkeypatch, kind):
    key = tmp_path / "api.key"
    key.write_text("unit-test-secret")
    key.chmod(0o644 if kind == "public" else 0o600)
    if kind == "symlink":
        alias = tmp_path / "alias"
        alias.symlink_to(key)
        key = alias
    configured_api(tmp_path, monkeypatch, key)
    with pytest.raises(ValueError, match="0600"):
        runner.main()
