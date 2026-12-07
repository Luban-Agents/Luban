"""Registered prismatic articulation fitted from a real finite RGB-D window."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.optimize import least_squares

from omni_atomic_skills import (
    ExecutionObservation,
    VerificationResult,
    VerificationVerdict,
)


def fit_green_sphere(frame, radius):
    from .robustness import perturb_rgb

    rgb = perturb_rgb(np.asarray(Image.open(frame["rgb_path"]).convert("RGB"))).astype(
        float
    )
    depth = np.load(frame["depth_path"])
    green = (
        (rgb[:, :, 1] > 60)
        & (rgb[:, :, 1] > 1.4 * rgb[:, :, 0])
        & (rgb[:, :, 1] > 1.4 * rgb[:, :, 2])
    )
    mask = green & np.isfinite(depth) & (depth > 0.05) & (depth < 2)
    v, u = np.where(mask)
    if len(u) < 15:
        raise ValueError("Insufficient registered green-sphere pixels")
    height, width = depth.shape
    focal = height / (2 * np.tan(np.deg2rad(frame["fovy_deg"]) / 2))
    z = depth[v, u]
    local = np.column_stack(
        [(u + 0.5 - width / 2) * z / focal, (height / 2 - v - 0.5) * z / focal, -z]
    )
    camera = np.asarray(frame["camera_position_m"])
    points = local @ np.asarray(frame["camera_rotation_world"]).T + camera
    mean = points.mean(axis=0)
    direction = mean - camera
    initial = mean + direction / np.linalg.norm(direction) * radius * 0.6
    fit = least_squares(
        lambda center: np.linalg.norm(points - center, axis=1) - radius,
        initial,
        loss="soft_l1",
        f_scale=0.001,
        max_nfev=80,
    )
    residual = float(np.sqrt(np.mean(fit.fun**2)))
    return {
        "center_m": fit.x.tolist(),
        "residual_m": residual,
        "pixels": len(u),
        "captured_at_s": frame["captured_at_s"],
    }


class ArticulationEnvironment:
    simulation_time_applicability = "not_applicable"

    profile = "profile://catalog64/registered-sphere-prismatic-v1"
    object_id = "slider-32"

    def __init__(self, window_path, oracle_path, cad):
        self.window_path, self.oracle_path, self.cad = (
            Path(window_path),
            Path(oracle_path),
            cad,
        )

    def execute(self, invocation, context):
        inputs = invocation.inputs
        if (
            inputs["rgbd_ref"] != str(self.window_path)
            or inputs["object_id"] != self.object_id
            or inputs["verification_profile_ref"] != self.profile
        ):
            raise ValueError("Unregistered RGB-D articulation window")
        frames = json.loads(self.window_path.read_text())["frames"]
        fits = [
            fit_green_sphere(frame, self.cad["marker_radius_m"]) for frame in frames
        ]
        points = np.asarray([fit["center_m"] for fit in fits])
        centered = points - points.mean(axis=0)
        _, singular, vt = np.linalg.svd(centered, full_matrices=False)
        axis = vt[0]
        if axis @ self.cad["positive_axis"] < 0:
            axis = -axis
        projected = centered @ axis
        residual = float(
            np.linalg.norm(centered - projected[:, None] * axis, axis=1).max()
        )
        if np.ptp(projected) < 0.025 or singular[1] > singular[0] * 0.1:
            raise ValueError(
                "Window does not identify a sufficiently excited linear articulation"
            )
        self.fits, self.line_residual = fits, residual
        position = float((points[-1] - self.cad["joint_origin_m"]) @ axis)
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "object_id": self.object_id,
                "joint_type": "prismatic",
                "axis": axis.tolist(),
                "origin": self.cad["joint_origin_m"],
                "limits": self.cad["limits_m"],
                "position": position,
                "confidence": float(
                    np.exp(-200 * max(residual, max(f["residual_m"] for f in fits)))
                ),
                "frame_id": self.cad["frame_id"],
            },
            signals={
                "rgbd_sphere_fits": fits,
                "line_residual_m": residual,
                "known_geometry_prior": self.cad,
                "limits_source": ("registered CAD; hidden limits require this prior"),
            },
        )


class ArticulationVerifier:
    def __init__(self, environment):
        self.environment = environment

    def verify(self, contract, invocation, observation, context):
        env = self.environment
        oracle = json.loads(env.oracle_path.read_text())["frames"]
        errors = [
            float(
                np.linalg.norm(np.asarray(f["center_m"]) - r["raw_handle_position_m"])
            )
            for f, r in zip(env.fits, oracle, strict=True)
        ]
        axis_error = float(
            np.arccos(
                np.clip(
                    np.asarray(observation.outputs["axis"]) @ np.array([1, 0, 0]), -1, 1
                )
            )
        )
        position_error = abs(
            observation.outputs["position"] - oracle[-1]["encoder_position"]
        )
        span = env.fits[-1]["captured_at_s"] - env.fits[0]["captured_at_s"]
        problems = []
        if (
            max(errors) > 0.004
            or position_error > 0.004
            or axis_error > 0.05
            or env.line_residual > 0.002
        ):
            problems.append("rgbd_joint_geometry_accuracy")
        if span < invocation.inputs["observation_window_s"] - 0.025:
            problems.append("finite_visual_window_incomplete")
        if not np.allclose(observation.outputs["limits"], [0, 0.08]):
            problems.append("registered_limits")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or ("RGB-D sphere motion agrees with independent native body/joint states"),
            verifier_key="catalog64_registered_articulation_P08",
            independent=True,
            criteria={
                "reference_scope": (
                    "RGB-D geometric fitting and direct body/encoder oracle; "
                    "shared simulator"
                ),
                "limits_source": "registered CAD prior",
                "scope": "known colored sphere on a single prismatic fixture",
            },
            metrics={
                "max_marker_position_error_m": max(errors),
                "joint_position_error_m": position_error,
                "axis_error_rad": axis_error,
                "line_residual_m": env.line_residual,
                "live_window_s": span,
                "frames": len(env.fits),
            },
        )
