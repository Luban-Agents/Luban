"""Check SDK reset repeatability before spending the paired execution budget."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from followup_support import ProbeSession, motion_inputs, save_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for seed in [10, 15]:
        pair = []
        shared_initial = None
        for repeat in [1, 2]:
            session = ProbeSession(
                args.project,
                args.output / f"seed-{seed}-repeat-{repeat}",
                args.budget,
                seed=seed,
                deterministic_initialization=True,
            )
            try:
                if shared_initial is None:
                    offset = [0.02, 0.01, 0] if seed % 2 == 0 else [-0.02, 0.015, 0.01]
                    setup = session.execute(
                        "M01",
                        motion_inputs(
                            {
                                "skill": "M01",
                                "direction": offset,
                                "distance": float(np.linalg.norm(offset)),
                            },
                            session.reference,
                        ),
                    )
                    if not setup.success:
                        raise ValueError("Initial setup did not verify")
                    shared_initial = session.export_initial_snapshot(
                        args.output / "shared_inputs", f"seed-{seed}"
                    )
                session.restore_initial_snapshot(shared_initial)
                state = session.physics_snapshot()
                session.step(session.zero_action)
                after_zero = session.physics_snapshot()
                result = session.execute(
                    "M03",
                    motion_inputs(
                        {"skill": "M03", "axis": [0, 0, 1], "angle": 0.5},
                        session.reference,
                    ),
                )
                row = {
                    "seed": seed,
                    "repeat": repeat,
                    "motion_success": result.success,
                    "state": state,
                    "state_after_zero": after_zero,
                    "terminal_state": session.physics_snapshot(),
                    "reference": session.reference,
                }
                save_json(session.output / "pair_initial_state.json", row)
                pair.append(row)
            finally:
                session.close()
        records.append(
            {
                "seed": seed,
                "same_state": pair[0]["state"]["state_sha256"]
                == pair[1]["state"]["state_sha256"],
                "same_after_zero": pair[0]["state_after_zero"]["state_sha256"]
                == pair[1]["state_after_zero"]["state_sha256"],
                "same_terminal_state": pair[0]["terminal_state"]["state_sha256"]
                == pair[1]["terminal_state"]["state_sha256"],
                "motion_passed": all(r["motion_success"] for r in pair),
                "records": pair,
            }
        )
        print(
            json.dumps({k: v for k, v in records[-1].items() if k != "records"}),
            flush=True,
        )
    save_json(
        args.output / "summary.json",
        {
            "records": records,
            "strategy": "shared_snapshot",
            "source_hashes": {
                name: sha256((args.project / name).read_bytes()).hexdigest()
                for name in [
                    "scripts/followup_support.py",
                    "scripts/probe_pair_initial_state.py",
                    "src/atomic_skill_backends/ee_motion_backend.py",
                ]
            },
            "passed": all(
                r["same_state"]
                and r["same_after_zero"]
                and r["same_terminal_state"]
                and r["motion_passed"]
                for r in records
            ),
        },
    )

    return (
        0
        if all(
            r["same_state"]
            and r["same_after_zero"]
            and r["same_terminal_state"]
            and r["motion_passed"]
            for r in records
        )
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
