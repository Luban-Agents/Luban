"""Compare bounded CF2x vertical-controller settings before skill admission."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from followup_support import save_json

from atomic_skill_backends.pyflyt_plant import PyFlytPlant


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    profiles = [
        ("cf2x_vertical_v1", [0.2, 0.05, 0.002]),
        ("cf2x_vertical_v2", [0.4, 0.1, 0.005]),
        ("cf2x_vertical_v3", [0.6, 0.2, 0.005]),
    ]
    criteria = {
        "max_position_error_m": 0.05,
        "max_acceleration_mps2": 4.0,
        "max_jerk_mps3": 300.0,
    }
    save_json(
        args.output / "protocol.json",
        {
            "profiles": profiles,
            "criteria": criteria,
            "seed": 32,
            "selection": "first predeclared profile passing all criteria",
        },
    )
    rows = []
    for name, gains in profiles:
        plant = PyFlytPlant()
        try:
            controller = plant.drone.z_PIDs[0]
            controller.kp[:], controller.ki[:], controller.kd[:] = gains
            plant.warm_hover(6.0)
            offset = len(plant.trace) - 1
            start = np.array(plant.current["position_m"])
            for i in range(240):
                plant.step(start + [0.04 * min((i + 1) / 120, 1), 0, 0], 0)
            states = plant.trace[offset:]
            velocity = np.array([r["raw_velocity_mps"] for r in states])
            acceleration = np.diff(velocity, axis=0) / plant.step_period
            jerk = np.diff(acceleration, axis=0) / plant.step_period
            row = {
                "profile": name,
                "gains": gains,
                "final_error_m": float(
                    np.linalg.norm(
                        np.array(states[-1]["raw_position_m"]) - start - [0.04, 0, 0]
                    )
                ),
                "initial_height_error_m": abs(float(start[2] - 1)),
                "peak_acceleration_mps2": float(
                    np.linalg.norm(acceleration, axis=1).max()
                ),
                "peak_jerk_mps3": float(np.linalg.norm(jerk, axis=1).max()),
            }
            row["eligible"] = (
                row["final_error_m"] <= criteria["max_position_error_m"]
                and row["initial_height_error_m"] <= 0.08
                and row["peak_acceleration_mps2"] <= criteria["max_acceleration_mps2"]
                and row["peak_jerk_mps3"] <= criteria["max_jerk_mps3"]
            )
            rows.append(row)
            save_json(
                args.output / f"{name}.json",
                {
                    "summary": row,
                    "states": plant.trace,
                    "commands": plant.command_trace,
                },
            )
            print(json.dumps(row), flush=True)
        finally:
            plant.close()
    save_json(
        args.output / "summary.json",
        {
            "profiles": rows,
            "selected": next((r for r in rows if r["eligible"]), None),
            "scope": "controller calibration, not catalog skill success",
        },
    )


if __name__ == "__main__":
    main()
