"""Capture real camera observations during fresh SDK skill executions."""

import argparse
import json
from pathlib import Path

import numpy as np
from atomic_skill_backends.sdk_control_extensions import (
    ExtensionBackend,
    ExtensionEnvironment,
    ExtensionVerifier,
)
from atomic_skill_backends.timed_sensing_backend import (
    TimedSensingBackend,
    TimedSensingEnvironment,
    TimedSensingVerifier,
)
from followup_support import (
    CAPABILITIES,
    ProbeSession,
    motion_inputs,
    save_json,
    state_inputs,
)
from PIL import Image
from run_catalog_sensing import NativeSensorIO
from showcase_media import overlay, save_gif

from omni_atomic_skills import ExecutionContext


class CameraSession(ProbeSession):
    def __init__(self, *args, **kwargs):
        self.gif_frames = []
        self.recording = False
        self.gif_step = 0
        super().__init__(*args, **kwargs)

    def step(self, action):
        obs = super().step(action)
        if self.recording:
            self.gif_step += 1
            if self.gif_step % 3 == 0:
                self.gif_frames.append(self.camera_frame())
        return obs

    def camera_frame(self):
        frames = []
        for key in ["video.robot0_agentview_left", "video.robot0_eye_in_hand"]:
            im = np.asarray(self.observation[key])
            im = im[-1] if im.ndim == 4 else im
            frames.append(Image.fromarray(im).resize((256, 256)))
        out = Image.new("RGB", (512, 256))
        out.paste(frames[0], (0, 0))
        out.paste(frames[1], (256, 0))
        return out

    def begin_record(self):
        self.gif_frames = [self.camera_frame()]
        self.recording = True
        self.gif_step = 0

    def end_record(self):
        self.recording = False
        self.gif_frames.append(self.camera_frame())
        return self.gif_frames


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    r = a.root
    project = r / "source"
    a.output.mkdir(parents=True, exist_ok=True)
    catalog = {
        x["id"]: x
        for x in json.loads((project / "catalogs/v2.4/atomic_skills.json").read_text())[
            "skills"
        ]
    }
    run = r / "showcase_sdk_calls"
    run.mkdir(exist_ok=False)
    budget = run / "skill_budget.json"
    save_json(budget, {"limit": 1000, "used": 0})
    s = CameraSession(
        project,
        run / "motion",
        budget,
        seed=500,
        max_steps=240,
        hold_position_during_rotation=True,
        deterministic_initialization=True,
    )
    records = []
    try:
        for skill, spec in [
            ("P12", {}),
            ("M01", {"distance": 0.03}),
            ("M02", {}),
            ("M03", {"angle": 0.15}),
            ("M04", {"angle": 0.15, "delta": [0.02, 0.01, 0]}),
        ]:
            s.step(s.zero_action)
            inputs = (
                state_inputs()
                if skill == "P12"
                else motion_inputs({"skill": skill, **spec}, s.reference)
            )
            s.begin_record()
            result = s.execute(skill, inputs)
            images = s.end_record()
            row = {"skill": skill, "result": result.to_dict()}
            records.append(row)
            save_json(run / (skill + "_result.json"), row)
            if not result.success:
                raise RuntimeError(skill + ": " + result.verification.reason)
            if skill == "P12":
                images = [
                    overlay(images[0], ["Robot state sensor input"]),
                    overlay(
                        images[-1],
                        [
                            f"ee_pose: {str(result.outputs.get('ee_pose'))[:65]}",
                            f"base_pose: {str(result.outputs.get('base_pose'))[:65]}",
                            "Verified against raw MuJoCo state",
                        ],
                    ),
                ]
            save_gif(
                images,
                skill,
                catalog[skill]["name"],
                a.output,
                run / (skill + "_result.json"),
                "Fresh native simulator camera capture",
            )
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": result.status.value,
                        "frames": len(images),
                    }
                ),
                flush=True,
            )
        io = NativeSensorIO(s)
        io.calibrate()
        env = TimedSensingEnvironment(io)
        s.runtime.register_environment("sensing", env)
        common = {"verification_profile_ref": "profile://catalog64/native-ft-v1"}
        for skill, inputs in [
            (
                "P10",
                dict(
                    sensor_id=io.sensor_id,
                    target_frame=io.sensor_frame,
                    max_age_ms=1000,
                ),
            ),
            (
                "P11",
                dict(
                    sensor_stream_ref=io.stream_ref,
                    window_ms=1000,
                    force_threshold_n=1.0,
                    link_filter=[io.sensor_link],
                ),
            ),
            (
                "M06",
                dict(
                    duration_s=2.0,
                    position_tolerance_m=0.004,
                    orientation_tolerance_rad=0.04,
                    max_external_force_n=15.0,
                    max_state_age_ms=1000,
                ),
            ),
        ]:
            c = s.runtime.registry.resolve(skill)
            s.runtime.register_backend(c.executor.adapter_key, TimedSensingBackend())
            s.runtime.register_verifier(
                c.verifier.adapter_key, TimedSensingVerifier(io)
            )
            s.begin_record()
            result = s.runtime.execute(
                skill,
                {**common, **inputs},
                environment_key="sensing",
                context=ExecutionContext(
                    episode_id=s.episode_id,
                    capabilities=CAPABILITIES
                    | {"force_torque_sensor", "contact_detector"},
                ),
            )
            images = s.end_record()
            row = {"skill": skill, "result": result.to_dict()}
            records.append(row)
            save_json(run / (skill + "_result.json"), row)
            if not result.success:
                raise RuntimeError(skill + ": " + result.verification.reason)
            if skill in {"P10", "P11"}:
                images = [
                    overlay(im, [f"{skill} outputs", str(dict(result.outputs))[:74]])
                    for im in images
                ]
            save_gif(
                images,
                skill,
                catalog[skill]["name"],
                a.output,
                run / (skill + "_result.json"),
                "Fresh native simulator sensor capture",
            )
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": result.status.value,
                        "frames": len(images),
                    }
                ),
                flush=True,
            )
    finally:
        s.close()
    for skill in ["M09", "M12"]:
        s = CameraSession(
            project,
            run / skill,
            budget,
            seed=32,
            max_steps=240,
            deterministic_initialization=True,
        )
        try:
            env = ExtensionEnvironment(s)
            c = s.runtime.registry.resolve(skill)
            s.runtime.register_backend(c.executor.adapter_key, ExtensionBackend())
            s.runtime.register_verifier(c.verifier.adapter_key, ExtensionVerifier(env))
            s.runtime.register_environment("extension", env)
            inputs = {"verification_profile_ref": env.profile_ref}
            inputs.update(
                dict(
                    angle_rad=0.15,
                    angular_speed_radps=0.15,
                    angle_tolerance_rad=0.015,
                    translation_tolerance_m=0.008,
                )
                if skill == "M09"
                else dict(
                    target_stream_ref="stream://catalog64/finite-moving-ee-v1",
                    target_frame="robot0_base",
                    max_steps=180,
                    max_duration_s=9,
                    position_tolerance_m=0.004,
                    orientation_tolerance_rad=0.04,
                )
            )
            s.begin_record()
            result = s.runtime.execute(
                skill,
                inputs,
                environment_key="extension",
                context=ExecutionContext(
                    episode_id=s.episode_id,
                    capabilities=frozenset(c.requires_capabilities),
                ),
            )
            images = s.end_record()
            row = {"skill": skill, "result": result.to_dict()}
            records.append(row)
            save_json(run / (skill + "_result.json"), row)
            if not result.success:
                raise RuntimeError(skill + ": " + result.verification.reason)
            save_gif(
                images,
                skill,
                catalog[skill]["name"],
                a.output,
                run / (skill + "_result.json"),
                "Fresh native simulator camera capture",
            )
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": result.status.value,
                        "frames": len(images),
                    }
                ),
                flush=True,
            )
        finally:
            s.close()
    save_json(run / "summary.json", {"records": records})


if __name__ == "__main__":
    main()
