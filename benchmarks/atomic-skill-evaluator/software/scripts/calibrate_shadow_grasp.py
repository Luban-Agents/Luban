"""Four finite native hand closure probes; no atomic success is claimed."""

from __future__ import annotations

import argparse
from pathlib import Path

import gymnasium as gym
import gymnasium_robotics
import mujoco
import numpy as np
from followup_support import reserve_skill_call, save_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    gym.register_envs(gymnasium_robotics)
    env = gym.make(
        "HandManipulateBlock_ContinuousTouchSensors-v1", relative_control=False
    )
    e = env.unwrapped
    records = []
    try:
        for scale in (0.0, 0.25, 0.5, 0.75):
            call = reserve_skill_call(args.budget)
            env.reset(seed=32)
            names = [e.model.joint(int(j)).name for j in e.model.actuator_trnid[:, 0]]
            targets = e.data.actuator_length.copy()
            ranges = e.model.actuator_ctrlrange
            initial = targets.copy()
            for i, name in enumerate(names):
                if any(
                    suffix in name
                    for suffix in (
                        "FFJ1",
                        "FFJ2",
                        "MFJ1",
                        "MFJ2",
                        "RFJ1",
                        "RFJ2",
                        "LFJ1",
                        "LFJ2",
                        "THJ1",
                    )
                ):
                    targets[i] += scale * (ranges[i, 1] - targets[i])
            action = np.clip(
                (targets - ranges.mean(1)) / ((ranges[:, 1] - ranges[:, 0]) / 2), -1, 1
            )
            rows = []
            for _ in range(150):
                env.step(action)
                contacts = []
                for i in range(e.data.ncon):
                    contact = e.data.contact[i]
                    bodies = [
                        e.model.body(int(e.model.geom_bodyid[g])).name
                        for g in (contact.geom1, contact.geom2)
                    ]
                    if any("object" in (name or "") for name in bodies):
                        force = np.zeros(6)
                        mujoco.mj_contactForce(e.model, e.data, i, force)
                        contacts.append(
                            {
                                "bodies": bodies,
                                "force_n": float(np.linalg.norm(force[:3])),
                            }
                        )
                touches = {}
                for i in range(e.model.nsensor):
                    if e.model.sensor_type[i] == 0:
                        body = e.model.body(
                            int(e.model.site_bodyid[e.model.sensor_objid[i]])
                        ).name
                        value = float(e.data.sensordata[e.model.sensor_adr[i]])
                        if value > 0:
                            touches[body] = touches.get(body, 0) + value
                rows.append(
                    {
                        "t": float(e.data.time),
                        "object_joint": e.data.joint("object:joint").qpos.tolist(),
                        "contacts": contacts,
                        "touches": touches,
                    }
                )
            row = {
                "scale": scale,
                "call_id": call,
                "targets": targets.tolist(),
                "initial": initial.tolist(),
                "actuator_names": names,
                "ranges": ranges.tolist(),
                "states": rows,
            }
            records.append(row)
            save_json(args.output / (str(scale) + ".json"), row)
            print({"scale": scale, "last": rows[-1]}, flush=True)
        save_json(
            args.output / "summary.json",
            {"records": records, "scope": "native calibration, not atomic success"},
        )
    finally:
        env.close()


if __name__ == "__main__":
    main()
