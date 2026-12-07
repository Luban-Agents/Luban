"""Recorded, seeded observation and physics changes for robustness trials."""

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import numpy as np

PROFILE_VERSION = "calibrated-material-v2"

PROFILES = {
    "clean": {
        "mass": 0.0,
        "friction": 0.0,
        "damping": 0.0,
        "brightness": 0.0,
        "gamma": 0.0,
        "noise_std": 0.0,
        "box_jitter": 0.0,
        "camera_offset_m": 0.0,
    },
    "mild": {
        "mass": 0.10,
        "friction": 0.15,
        "damping": 0.10,
        "brightness": 0.10,
        "gamma": 0.05,
        "noise_std": 2.0,
        "box_jitter": 0.03,
        "camera_offset_m": 0.025,
    },
    "moderate": {
        "mass": 0.25,
        "friction": 0.30,
        "damping": 0.20,
        "brightness": 0.25,
        "gamma": 0.10,
        "noise_std": 5.0,
        "box_jitter": 0.08,
        "camera_offset_m": 0.06,
    },
}
_COUNTS = Counter()


def profile():
    name = os.environ.get("ATOMIC_ROBUSTNESS_PROFILE", "clean")
    if name not in PROFILES:
        raise ValueError(f"Unknown robustness profile: {name}")
    return {"name": name, **PROFILES[name]}


def _case(kind, key=None):
    p = profile()
    trial_seed = int(os.environ.get("ATOMIC_TRIAL_SEED", "0"))
    ordinal = _COUNTS[kind]
    _COUNTS[kind] += 1
    identity = key if key is not None else ordinal
    seed = int.from_bytes(
        hashlib.sha256(f"{trial_seed}:{kind}:{identity}".encode()).digest()[:8], "big"
    )
    return (
        p,
        np.random.default_rng(seed),
        {
            "profile": p["name"],
            "profile_version": PROFILE_VERSION,
            "kind": kind,
            "trial_seed": trial_seed,
            "case_seed": seed,
            "ordinal": ordinal,
        },
    )


def _record(record):
    root = os.environ.get("ATOMIC_PERTURBATION_DIR")
    if root:
        path = Path(root)
        path.mkdir(parents=True, exist_ok=True)
        name = f"{os.getpid()}-{record['kind']}-{record['ordinal']:06d}.json"
        (path / name).write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n"
        )
    return record


def apply_bullet_dynamics(sim, kind, seed=None):
    p, rng, record = _case(kind, seed)
    mass_scale = 1 + rng.uniform(-p["mass"], p["mass"])
    friction_scale = 1 + rng.uniform(-p["friction"], p["friction"])
    record.update(mass_scale=mass_scale, friction_scale=friction_scale, bodies=[])
    if p["name"] != "clean":
        for index in range(sim.getNumBodies()):
            body = sim.getBodyUniqueId(index)
            for link in range(-1, sim.getNumJoints(body)):
                before = sim.getDynamicsInfo(body, link)
                changes = {"lateralFriction": max(0.0, before[1] * friction_scale)}
                if before[0] > 0:
                    changes.update(
                        mass=before[0] * mass_scale,
                        localInertiaDiagonal=[x * mass_scale for x in before[2]],
                    )
                sim.changeDynamics(body, link, **changes)
                after = sim.getDynamicsInfo(body, link)
                record["bodies"].append(
                    {
                        "body": body,
                        "link": link,
                        "mass_before_kg": before[0],
                        "mass_after_kg": after[0],
                        "friction_before": before[1],
                        "friction_after": after[1],
                    }
                )
    record["applied"] = p["name"] != "clean"
    return _record(record)


def apply_mujoco_dynamics(model, data, kind, seed=None, *, preserve_mass_bodies=()):
    p, rng, record = _case(kind, seed)
    mass_scale = 1 + rng.uniform(-p["mass"], p["mass"])
    friction_scale = 1 + rng.uniform(-p["friction"], p["friction"])
    damping_scale = 1 + rng.uniform(-p["damping"], p["damping"])
    native_model = getattr(model, "_model", model)
    protected_ids = [native_model.body(name).id for name in preserve_mass_bodies]
    protected_mass = np.asarray(model.body_mass)[protected_ids].copy()
    protected_inertia = np.asarray(model.body_inertia)[protected_ids].copy()
    record.update(
        mass_scale=mass_scale,
        friction_scale=friction_scale,
        damping_scale=damping_scale,
        total_mass_before_kg=float(np.asarray(model.body_mass).sum()),
    )
    if p["name"] != "clean":
        model.body_mass[:] *= mass_scale
        model.body_inertia[:] *= mass_scale
        model.body_mass[protected_ids] = protected_mass
        model.body_inertia[protected_ids] = protected_inertia
        model.geom_friction[:, 0] *= friction_scale
        model.dof_damping[:] *= damping_scale
        import mujoco

        native_data = getattr(data, "_data", data)
        # mj_setConst uses qpos0 and overwrites qpos as a side effect.
        # Restore the sampled initial state before any task executes.
        initial_qpos = native_data.qpos.copy()
        mujoco.mj_setConst(native_model, native_data)
        native_data.qpos[:] = initial_qpos
        mujoco.mj_forward(native_model, native_data)
    record.update(
        total_mass_after_kg=float(np.asarray(model.body_mass).sum()),
        applied=p["name"] != "clean",
        preserved_calibration_bodies=[
            {
                "name": name,
                "mass_before_kg": float(before),
                "mass_after_kg": float(model.body_mass[body_id]),
            }
            for name, body_id, before in zip(
                preserve_mass_bodies, protected_ids, protected_mass, strict=True
            )
        ],
    )
    return _record(record)


def perturb_rgb(rgb):
    p = profile()
    if p["name"] == "clean":
        return rgb
    key = hashlib.sha256(np.asarray(rgb).tobytes()).hexdigest()
    p, rng, record = _case("rgb", key)
    gain = 1 + rng.uniform(-p["brightness"], p["brightness"])
    gamma = 1 + rng.uniform(-p["gamma"], p["gamma"])
    noise = rng.normal(0, p["noise_std"], np.asarray(rgb).shape)
    result = np.clip(
        255 * (np.asarray(rgb, dtype=float) / 255) ** gamma * gain + noise, 0, 255
    ).astype(np.uint8)
    _record(
        {
            **record,
            "source_rgb_sha256": key,
            "brightness_gain": gain,
            "gamma": gamma,
            "noise_std_pixels": p["noise_std"],
            "result_rgb_sha256": hashlib.sha256(result.tobytes()).hexdigest(),
        }
    )
    return result


def perturb_box(box, image_shape):
    p = profile()
    if p["name"] == "clean":
        return list(box)
    p, rng, record = _case("box", json.dumps(list(box)))
    h, w = image_shape[:2]
    x1, y1, x2, y2 = map(float, box)
    dx = rng.uniform(-p["box_jitter"], p["box_jitter"]) * (x2 - x1)
    dy = rng.uniform(-p["box_jitter"], p["box_jitter"]) * (y2 - y1)
    result = [
        max(0.0, min(w - 1.0, x1 + dx)),
        max(0.0, min(h - 1.0, y1 + dy)),
        max(1.0, min(float(w), x2 + dx)),
        max(1.0, min(float(h), y2 + dy)),
    ]
    _record(
        {
            **record,
            "original_box": list(box),
            "observed_box": result,
            "fraction_limit": p["box_jitter"],
        }
    )
    return result


def perturb_camera(eye, target, seed):
    p, rng, record = _case("camera", seed)
    offset = rng.uniform(-p["camera_offset_m"], p["camera_offset_m"], 3)
    result = np.asarray(eye, dtype=float) + offset
    _record(
        {
            **record,
            "original_eye": list(eye),
            "eye": result.tolist(),
            "target": list(target),
            "offset_m": offset.tolist(),
        }
    )
    return result
