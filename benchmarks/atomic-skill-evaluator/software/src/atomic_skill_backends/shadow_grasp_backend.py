"""Native multi-finger closure with target-associated tactile verification."""

from __future__ import annotations

import numpy as np

from atomic_skill_backends.dexterous_hand_backend import HandJointEnvironment
from omni_atomic_skills import (
    ExecutionObservation,
    VerificationResult,
    VerificationVerdict,
)


def finger_name(body_name):
    suffix = (body_name or "").split(":")[-1]
    return next(
        (
            name
            for name in ("FF", "MF", "RF", "LF", "TH")
            if suffix.startswith(name.lower())
        ),
        None,
    )


def inside_site(model, data, site, point):
    local = (np.asarray(point) - data.site_xpos[site]) @ data.site_xmat[site].reshape(
        3, 3
    )
    size = model.site_size[site]
    kind = int(model.site_type[site])
    if kind == 6:
        return bool(np.all(np.abs(local) <= size + 1e-6))
    if kind == 2:
        return bool(np.linalg.norm(local) <= size[0] + 1e-6)
    if kind == 4:
        return bool(np.sum((local / np.maximum(size, 1e-9)) ** 2) <= 1 + 1e-6)
    return False


class ShadowGraspEnvironment(HandJointEnvironment):
    profile_ref = "profile://catalog64/shadow-power-grasp-v1"
    grasp_profile_ref = "grasp://catalog64/shadow-four-fingers-v1"
    object_id = "shadow-block-32"

    def grasp_sample(self):
        import mujoco

        _, row = self.sample()
        e = self.env
        contacts = []
        for i in range(e.data.ncon):
            c = e.data.contact[i]
            body_ids = [int(e.model.geom_bodyid[g]) for g in (c.geom1, c.geom2)]
            names = [e.model.body(b).name for b in body_ids]
            force = np.zeros(6)
            mujoco.mj_contactForce(e.model, e.data, i, force)
            contacts.append(
                {
                    "body_ids": body_ids,
                    "bodies": names,
                    "position_m": c.pos.tolist(),
                    "normal_world": c.frame[:3].tolist(),
                    "normal_force_n": float(abs(force[0])),
                    "force_n": float(np.linalg.norm(force[:3])),
                    "is_target": any(name == "object" for name in names),
                }
            )
        selected = []
        for i in range(e.model.nsensor):
            if e.model.sensor_type[i] != 0:
                continue
            site = int(e.model.sensor_objid[i])
            body = int(e.model.site_bodyid[site])
            if finger_name(e.model.body(body).name) not in self.fingers:
                continue
            local = [
                c
                for c in contacts
                if body in c["body_ids"]
                and inside_site(e.model, e.data, site, c["position_m"])
            ]
            if any(c["is_target"] for c in local) and not any(
                not c["is_target"] and c["normal_force_n"] > 1e-5 for c in local
            ):
                selected.append(
                    {
                        "sensor": e.model.sensor(i).name,
                        "force_n": float(e.data.sensordata[e.model.sensor_adr[i]]),
                    }
                )
        object_body = e.model.body("object").id
        palm = e.model.body("robot0:palm").id
        object_pose = e._utils.get_joint_qpos(e.model, e.data, "object:joint").tolist()
        palm_matrix = e.data.xmat[palm].reshape(3, 3)
        row.update(
            object_pose=object_pose,
            raw_object_position_m=e.data.xpos[object_body].tolist(),
            palm_position_m=e.data.xpos[palm].tolist(),
            palm_rotation=palm_matrix.tolist(),
            relative_position_m=(
                palm_matrix.T @ (np.asarray(object_pose[:3]) - e.data.xpos[palm])
            ).tolist(),
            raw_relative_position_m=(
                palm_matrix.T @ (e.data.xpos[object_body] - e.data.xpos[palm])
            ).tolist(),
            associated_tactile_force_n=sum(x["force_n"] for x in selected),
            selected_tactile_channels=selected,
            native_contacts=contacts,
        )
        row["contact_fingers"] = sorted(
            {
                finger_name(name)
                for c in contacts
                if c["is_target"] and c["normal_force_n"] > 0.005
                for name in c["bodies"]
                if finger_name(name) in self.fingers
            }
        )
        row["raw_finger_force_n"] = sum(
            c["normal_force_n"]
            for c in contacts
            if c["is_target"]
            and any(finger_name(name) in self.fingers for name in c["bodies"])
        )
        return row

    def warm_pregrasp(self):
        self.fingers = ["MF", "RF", "LF", "TH"]
        targets = self.env.data.actuator_length.copy()
        for _ in range(100):
            self.step_targets(targets)
        self.grasp_sample()
        self.initial_targets = targets

    def execute(self, invocation, context):
        inputs = invocation.inputs
        if (
            inputs["object_id"] != self.object_id
            or inputs["verification_profile_ref"] != self.profile_ref
            or inputs["grasp_profile_ref"] != self.grasp_profile_ref
            or inputs["grasp_mode"] != "power"
            or set(inputs["finger_ids"]) != set(self.fingers)
        ):
            raise ValueError("Unregistered native hand/object/power profile")
        e = self.env
        self.references = []
        first = self.grasp_sample()
        start = first["time_s"]
        initial = self.initial_targets.copy()
        targets = initial.copy()
        ranges = e.model.actuator_ctrlrange
        flex = [
            i
            for i, n in enumerate(self.actuator_joint_names)
            if any(
                s in n
                for s in (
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
            )
        ]
        self.hold_start = None
        while e.data.time - start < 8:
            phase = min((e.data.time - start) / 1.0, 1.0)
            for i in flex:
                targets[i] = initial[i] + inputs["closure_scale"] * phase * (
                    ranges[i, 1] - initial[i]
                )
            self.step_targets(targets)
            row = self.grasp_sample()
            if row["raw_finger_force_n"] > 5:
                raise RuntimeError("HAND_GRASP_FORCE_STOP")
            good = (
                phase >= 1
                and set(row["contact_fingers"]) == set(self.fingers)
                and abs(row["associated_tactile_force_n"] - inputs["target_force_n"])
                <= inputs["force_tolerance_n"]
            )
            if good:
                self.hold_start = (
                    row["time_s"] if self.hold_start is None else self.hold_start
                )
                if row["time_s"] - self.hold_start >= 0.5:
                    break
            else:
                self.hold_start = None
        self.grasp_rows = [r for r in self.references if "relative_position_m" in r]
        held = [
            r
            for r in self.grasp_rows
            if self.hold_start is not None and r["time_s"] >= self.hold_start
        ]
        score = 1.0
        if held:
            points = np.asarray([r["relative_position_m"] for r in held])
            score = float(
                np.clip(np.linalg.norm(points - points[0], axis=1).max() / 0.005, 0, 1)
            )
        self.attachment_established = (
            self.hold_start is not None and score <= inputs["max_slip_score"]
        )
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "attachment_id": "attachment://catalog64/shadow-contact-32"
                if self.attachment_established
                else "",
                "final_force_n": row["associated_tactile_force_n"],
                "slip_score": score,
                "duration_s": row["time_s"] - start,
                "contact_fingers": row["contact_fingers"],
            },
            signals={
                "grasp_trace": self.grasp_rows,
                "attachment_established": self.attachment_established,
                "stable_hold_start_s": self.hold_start,
                "slip_scale": "peak post-closure palm-relative displacement / 5mm",
                "touch_filter": (
                    "native tactile cells with target contacts; "
                    "self-contact-contaminated cells excluded"
                ),
            },
        )


class ShadowGraspVerifier:
    def __init__(self, env):
        self.env = env

    def verify(self, contract, invocation, observation, context):
        rows = self.env.grasp_rows
        inputs = invocation.inputs
        last = rows[-1]
        problems = []
        if not self.env.attachment_established or set(last["contact_fingers"]) != set(
            inputs["finger_ids"]
        ):
            problems.append("native_attachment_or_finger_topology")
        if (
            abs(last["raw_finger_force_n"] - inputs["target_force_n"])
            > inputs["force_tolerance_n"]
            or abs(last["raw_finger_force_n"] - last["associated_tactile_force_n"])
            > 0.2
        ):
            problems.append("independent_finger_force")
        held = [
            r
            for r in rows
            if self.env.hold_start is not None and r["time_s"] >= self.env.hold_start
        ]
        raw_slip = 1.0
        if held:
            points = np.asarray([r["raw_relative_position_m"] for r in held])
            raw_slip = float(
                np.clip(np.linalg.norm(points - points[0], axis=1).max() / 0.005, 0, 1)
            )
        if (
            raw_slip > inputs["max_slip_score"]
            or not held
            or held[-1]["time_s"] - held[0]["time_s"] < 0.5
        ):
            problems.append("native_grasp_slip_or_hold_window")
        return VerificationResult(
            verdict=VerificationVerdict.FAILED
            if problems
            else VerificationVerdict.PASSED,
            reason="; ".join(problems)
            or (
                "Four real finger contacts, tactile force and free-body stability agree"
            ),
            verifier_key="catalog64_shadow_G05",
            independent=True,
            criteria={
                "reference_scope": (
                    "target-associated native tactile cells and contact/body oracle; "
                    "shared MuJoCo world"
                ),
                "physical_robot": False,
                "object_welded": False,
            },
            metrics={
                "raw_final_finger_force_n": last["raw_finger_force_n"],
                "tactile_force_n": last["associated_tactile_force_n"],
                "raw_slip_score": raw_slip,
                "contact_fingers": last["contact_fingers"],
                "raw_peak_force_n": max(r["raw_finger_force_n"] for r in rows),
            },
        )


class ShadowContactEnvironment:
    """Read one native tactile cell on a physically contacted finger link."""

    def simulation_time_s(self):
        return float(self.grasp.env.data.time)

    def __init__(self, grasp):
        self.grasp = grasp
        model = grasp.env.model
        first = grasp.grasp_sample()["selected_tactile_channels"][0]
        self.sensor = model.sensor(first["sensor"]).id
        self.site = int(model.sensor_objid[self.sensor])
        self.body = int(model.site_bodyid[self.site])
        self.link = model.body(self.body).name
        self.stream = "stream://catalog64/shadow-tactile/" + first["sensor"]
        self.profile = "profile://catalog64/shadow-contact-v1"

    def read(self):
        grasp = self.grasp
        row = grasp.grasp_sample()
        contacts = [
            c
            for c in row["native_contacts"]
            if c["is_target"]
            and self.body in c["body_ids"]
            and inside_site(grasp.env.model, grasp.env.data, self.site, c["position_m"])
        ]
        return {
            "time_s": row["time_s"],
            "captured_at_s": row["captured_at_s"],
            "tactile_force_n": float(
                grasp.env.data.sensordata[grasp.env.model.sensor_adr[self.sensor]]
            ),
            "raw_force_n": sum(c["normal_force_n"] for c in contacts),
            "raw_contacts": contacts,
            "normal": contacts[0]["normal_world"] if contacts else None,
        }

    def execute(self, invocation, context):
        inputs = invocation.inputs
        if (
            inputs["verification_profile_ref"] != self.profile
            or inputs["sensor_stream_ref"] != self.stream
            or inputs["link_filter"] != [self.link]
        ):
            raise ValueError("Unregistered tactile stream, profile or finger link")
        self.rows = [self.read()]
        start = self.rows[0]["time_s"]
        targets = self.grasp.env.data.ctrl.copy()
        while self.rows[-1]["time_s"] - start < inputs["window_ms"] / 1000 - 1e-9:
            self.grasp.step_targets(targets)
            self.rows.append(self.read())
        peak = max(self.rows, key=lambda r: r["tactile_force_n"])
        contact = peak["tactile_force_n"] >= inputs["force_threshold_n"]
        return ExecutionObservation(
            environment_executed=True,
            outputs={
                "in_contact": bool(contact),
                "contact_link": self.link if contact else None,
                "normal": peak["normal"] if contact else None,
                "peak_force_n": peak["tactile_force_n"],
                "confidence": 1.0,
            },
            signals={
                "tactile_window": self.rows,
                "confidence_scope": "deterministic native tactile/contact agreement",
            },
        )


class ShadowContactVerifier:
    def __init__(self, env):
        self.env = env

    def verify(self, contract, invocation, observation, context):
        rows, inputs, outputs = self.env.rows, invocation.inputs, observation.outputs
        peak = max(r["raw_force_n"] for r in rows)
        duration = rows[-1]["time_s"] - rows[0]["time_s"]
        error = max(abs(r["raw_force_n"] - r["tactile_force_n"]) for r in rows)
        valid = (
            duration >= inputs["window_ms"] / 1000 - 1e-9
            and error < 1e-6
            and peak >= inputs["force_threshold_n"]
            and outputs["in_contact"]
            and outputs["contact_link"] == self.env.link
            and all(r["raw_contacts"] for r in rows)
        )
        return VerificationResult(
            verdict=VerificationVerdict.PASSED if valid else VerificationVerdict.FAILED,
            reason="Native tactile window agrees with real target contact forces"
            if valid
            else "tactile_window_contact_force_or_link_mismatch",
            verifier_key="catalog64_shadow_P11",
            independent=True,
            criteria={
                "reference_scope": "tactile cell vs contact solver; shared MuJoCo",
                "physical_hardware": False,
            },
            metrics={
                "raw_peak_force_n": peak,
                "sensor_reference_error_n": error,
                "window_s": duration,
                "samples": len(rows),
                "link": self.env.link,
            },
        )
