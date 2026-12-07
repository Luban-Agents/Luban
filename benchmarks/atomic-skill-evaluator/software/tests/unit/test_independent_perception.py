from __future__ import annotations

import base64
import io
import json

import numpy as np
import pytest

from atomic_skill_backends.perception_client import (
    LocalPerceptionClient,
    decode_molmo_points,
)
from scripts.serve_independent_perception import parse_points, reserve_model_call


def test_rgb_client_transmits_pixels_and_checks_provider(monkeypatch):
    requests = []

    def respond(request, **kwargs):
        requests.append(json.loads(request.data))
        return io.BytesIO(json.dumps({"provider": "sam3", "entities": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", respond)
    client = LocalPerceptionClient("sam3", 18901)
    client.analyze(
        {"video.robot0_agentview_left": np.zeros((3, 4, 3), dtype=np.uint8)},
        queries=["bowl"],
        session_id="probe",
        frame_index=4,
    )
    payload = requests[0]
    assert payload["session_id"] == "probe"
    assert payload["frame_index"] == 4
    assert base64.b64decode(
        payload["frames"]["video.robot0_agentview_left"]
    ).startswith(b"\x89PNG")


def test_client_cannot_accept_another_provider_response(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: io.BytesIO(
            json.dumps({"provider": "molmo2", "entities": []}).encode()
        ),
    )
    with pytest.raises(ValueError, match="Invalid model response"):
        LocalPerceptionClient("sam3", 18901).analyze(
            {"camera": np.zeros((2, 2, 3), dtype=np.uint8)},
            queries=["bowl"],
            session_id="probe",
            frame_index=0,
        )


def test_point_decoding_preserves_normalized_coordinates_and_rejects_invalid():
    assert parse_points('<points coords="1 0 1000 2 500 250"/>', 101, 201) == [
        [0, 200],
        [50, 50],
    ]
    assert parse_points('<points coords="1 -1 300"/>', 101, 201) == []
    assert parse_points("No object is visible", 101, 201) == []


def test_model_budget_is_shared_between_providers(tmp_path):
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"limit": 2, "used": 0}))
    assert reserve_model_call(path, "sam3") == 1
    assert reserve_model_call(path, "molmo2") == 2
    with pytest.raises(ValueError, match="budget exhausted"):
        reserve_model_call(path, "sam3")
    assert json.loads(path.read_text())["used"] == 2


def test_molmo_native_image_and_point_indices_do_not_become_pixel_coordinates():
    assert decode_molmo_points('<points coords="1 1 643 598"/>', 256, 256) == [
        [pytest.approx(164.608), pytest.approx(153.088)]
    ]
    assert decode_molmo_points(
        '<points coords="1 1 500 500 1 2 0 1000"/>', 101, 101
    ) == [[50.5, 50.5], [0, 101]]
    assert decode_molmo_points('<points coords="1 500 500 2 0 1000"/>', 101, 101) == [
        [50.5, 50.5],
        [0, 101],
    ]
    assert decode_molmo_points('<points coords="1 1 500 500 2 0 1000"/>', 100, 100) == [
        [50, 50],
        [0, 100],
    ]
