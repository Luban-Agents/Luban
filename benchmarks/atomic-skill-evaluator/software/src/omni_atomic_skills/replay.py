"""Conversion helpers for replaying recorded atomic-skill runtime events."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any


class ReplayConversionError(ValueError):
    """Runtime events do not contain a complete, ordered invocation record."""


def runtime_events_to_replay(
    events: Iterable[Mapping[str, Any]], *, strict: bool = True
) -> list[dict[str, Any]]:
    """Collapse runtime lifecycle events into replay records.

    Only ``invocation_finalized`` is emitted as an executable replay outcome.
    Earlier lifecycle events remain evidence in the source trace and are not
    treated as success.  In strict mode every requested invocation must have a
    matching finalization event.
    """

    requested: list[str] = []
    finalized: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for index, event in enumerate(events, start=1):
        if not isinstance(event, Mapping):
            raise ReplayConversionError(f"event {index} must be a mapping")
        event_type = event.get("event_type")
        invocation_id = event.get("invocation_id")
        skill_ref = event.get("skill_ref")
        if not isinstance(event_type, str) or not isinstance(invocation_id, str):
            raise ReplayConversionError(
                f"event {index} has invalid event_type/invocation_id"
            )
        if event_type == "invocation_requested":
            requested.append(invocation_id)
            continue
        if event_type != "invocation_finalized":
            continue
        if not isinstance(skill_ref, str) or not skill_ref.strip():
            raise ReplayConversionError(f"event {index} has no skill_ref")
        data = event.get("data", {})
        if not isinstance(data, Mapping) or not isinstance(data.get("status"), str):
            raise ReplayConversionError(f"event {index} has no finalized status")
        if invocation_id in finalized:
            raise ReplayConversionError(
                f"invocation {invocation_id!r} has duplicate finalization events"
            )
        finalized[invocation_id] = {
            "skill_ref": skill_ref.strip(),
            "status": str(data["status"]),
            "invocation_id": invocation_id,
            "timestamp": event.get("occurred_at"),
            "source_event_type": event_type,
        }
        order.append(invocation_id)
    missing = [
        invocation_id for invocation_id in requested if invocation_id not in finalized
    ]
    if strict and missing:
        raise ReplayConversionError(
            "requested invocations without finalization: " + ", ".join(missing)
        )
    return [deepcopy(finalized[invocation_id]) for invocation_id in order]


def convert_runtime_events_file(
    source: str | Path,
    destination: str | Path,
    *,
    strict: bool = True,
) -> int:
    """Convert one runtime-events JSONL file and return emitted record count."""

    source_path = Path(source).expanduser()
    destination_path = Path(destination).expanduser()
    if not source_path.is_file():
        raise FileNotFoundError(f"runtime events file does not exist: {source_path}")
    events: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        source_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReplayConversionError(
                f"invalid runtime event JSON at line {line_number}: {exc}"
            ) from exc
        if not isinstance(value, Mapping):
            raise ReplayConversionError(
                f"runtime event line {line_number} must be a mapping"
            )
        events.append(dict(value))
    records = runtime_events_to_replay(events, strict=strict)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    with destination_path.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(
                json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            )
    return len(records)


__all__ = [
    "ReplayConversionError",
    "convert_runtime_events_file",
    "runtime_events_to_replay",
]
