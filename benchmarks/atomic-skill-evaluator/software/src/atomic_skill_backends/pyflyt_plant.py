"""Owned CF2x rotor plant with observed state and explicit resource accounting."""

from __future__ import annotations

import itertools
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from atomic_skill_backends.robustness import apply_bullet_dynamics


def cf2x_envelope():
    """Bound the installed CAD and all swept propellers in the body frame."""
    from hashlib import sha256

    import PyFlyt

    directory = Path(PyFlyt.__file__).parent / "models/vehicles/cf2x"
    mesh = directory / "cf2.dae"
    root = ET.parse(mesh).getroot()
    ns = {"c": "http://www.collada.org/2005/11/COLLADASchema"}
    unit = float(root.find("c:asset/c:unit", ns).get("meter"))
    geometry = {}
    for geom in root.findall("c:library_geometries/c:geometry", ns):
        input_node = geom.find("c:mesh/c:vertices/c:input[@semantic='POSITION']", ns)
        source_id = input_node.get("source").lstrip("#")
        source = geom.find(f"c:mesh/c:source[@id='{source_id}']", ns)
        stride = int(source.find("c:technique_common/c:accessor", ns).get("stride"))
        geometry[geom.get("id")] = np.fromstring(
            source.find("c:float_array", ns).text, sep=" "
        ).reshape(-1, stride)[:, :3]
    points, props = [], []

    def visit(node, parent, prop=False):
        transform = parent.copy()
        for matrix in node.findall("c:matrix", ns):
            transform = transform @ np.fromstring(matrix.text, sep=" ").reshape(4, 4)
        prop = prop or "propeller" in node.get("name", "").lower()
        for instance in node.findall("c:instance_geometry", ns):
            xyz = geometry[instance.get("url").lstrip("#")]
            transformed = (xyz @ transform[:3, :3].T + transform[:3, 3]) * unit
            points.append(transformed)
            if prop:
                props.append(transformed)
        for child in node.findall("c:node", ns):
            visit(child, transform, prop)

    for node in root.findall("c:library_visual_scenes/c:visual_scene/c:node", ns):
        visit(node, np.eye(4))
    if len(props) != 4 or not points:
        raise ValueError("Installed CF2x CAD does not expose four propeller meshes")
    xyz = np.vstack(points)
    lower, upper = (
        np.minimum(xyz.min(axis=0), [-0.045, -0.045, -0.01]),
        np.maximum(xyz.max(axis=0), [0.045, 0.045, 0.01]),
    )
    urdf_path = directory / "cf2x.urdf"
    tree = ET.parse(urdf_path).getroot()
    centres = np.array(
        [
            list(map(float, link.find("inertial/origin").get("xyz").split()))
            for link in tree.findall("link")
            if link.get("name").startswith("prop")
        ]
    )
    swept = []
    for prop in props:
        centre = centres[
            np.linalg.norm(centres[:, :2] - prop.mean(axis=0)[:2], axis=1).argmin()
        ]
        radius = np.linalg.norm(prop[:, :2] - centre[:2], axis=1).max()
        lower[:2] = np.minimum(lower[:2], centre[:2] - radius)
        upper[:2] = np.maximum(upper[:2], centre[:2] + radius)
        swept.append({"centre_m": centre.tolist(), "radius_m": float(radius)})
    corners = np.array(list(itertools.product(*zip(lower, upper, strict=True))))
    return corners, {
        "scope": "installed visual CAD, URDF collision box and swept propeller disks",
        "local_bounds_m": [lower.tolist(), upper.tolist()],
        "rotors": swept,
        "cad_sha256": sha256(mesh.read_bytes()).hexdigest(),
        "urdf_sha256": sha256(urdf_path.read_bytes()).hexdigest(),
        "not_an_airframe_collision_mesh": True,
    }


class VerticalPIDWitness:
    """Observe the native cascade target without changing its calculations."""

    def __init__(self, controller):
        self.controller = controller
        self.last_velocity_target = None
        self.last_output = None

    def __getattr__(self, name):
        return getattr(self.controller, name)

    def step(self, state, target):
        self.last_velocity_target = float(np.asarray(target).reshape(-1)[0])
        output = self.controller.step(state, target)
        self.last_output = float(np.asarray(output).reshape(-1)[0])
        return output


class PyFlytPlant:
    """All position changes come from rotor forces through PyBullet dynamics."""

    def __init__(self, *, seed=32, start_position=(0, 0, 1), camera=False):
        from PyFlyt.core import Aviary

        self.env = Aviary(
            start_pos=np.asarray([start_position], dtype=float),
            start_orn=np.zeros((1, 3)),
            drone_type="quadx",
            render=False,
            seed=seed,
            drone_options={
                "control_hz": 120,
                "drone_model": "cf2x",
                "use_camera": camera,
                "camera_fps": 20,
                "camera_resolution": (128, 128),
            },
        )
        self.drone = self.env.drones[0]
        self.envelope_corners, self.envelope_profile = cf2x_envelope()
        self.env.set_mode(7)
        self.vertical_controller_profile = "cf2x_vertical_v2"
        self.vertical_controller_gains = [0.4, 0.1, 0.005]
        controller = self.drone.z_PIDs[0]
        controller.kp[:], controller.ki[:], controller.kd[:] = (
            self.vertical_controller_gains
        )
        self.vertical_pid_witness = VerticalPIDWitness(controller)
        self.drone.z_PIDs[0] = self.vertical_pid_witness
        self.step_period = self.env.step_period
        self.lease_owner = f"catalog64-cf2x-{seed}"
        self.energy_budget_j = 3000.0
        self.energy_used_j = 0.0
        self.electrical_efficiency = 0.7
        self.integral_correction = np.zeros(3)
        self.trace = []
        self.command_trace = []
        self.deadline = time.monotonic() + 300
        self.last_control_wall_time = time.time()
        self.native_control_ticks = 0
        original_update = self.drone.update_control

        def witnessed_control(physics_step):
            original_update(physics_step)
            if physics_step % self.drone.physics_control_ratio == 0:
                self.native_control_ticks += 1
                self.last_control_wall_time = time.time()

        # Instrument only this owned instance; the SDK source remains read-only.
        self.drone.update_control = witnessed_control
        self.terrain_trace = []
        self.ramp = None
        self.perturbation = apply_bullet_dynamics(self.env, "flight", seed)
        self.capture()

    def capture(self):
        self.drone.update_state()
        state = self.env.state(0).copy()
        position, quaternion = self.env.getBasePositionAndOrientation(self.drone.Id)
        linear, angular = self.env.getBaseVelocity(self.drone.Id)
        rotation = np.asarray(self.env.getMatrixFromQuaternion(quaternion)).reshape(
            3, 3
        )
        envelope = self.envelope_corners @ rotation.T + np.asarray(position)
        motors = self.drone.motors
        rpm = (
            np.asarray(motors.throttle).flatten() * np.asarray(motors.max_rpm).flatten()
        )
        clearances = []
        for body_index in range(self.env.getNumBodies()):
            other = self.env.getBodyUniqueId(body_index)
            if other == self.drone.Id:
                continue
            points = self.env.getClosestPoints(self.drone.Id, other, 3.0)
            if points:
                clearances.append(min(float(point[8]) for point in points))
        row = {
            "time_s": float(self.env.elapsed_time),
            "captured_at_s": time.time(),
            "position_m": state[3].tolist(),
            "rpy_rad": state[1].tolist(),
            "body_velocity_mps": state[2].tolist(),
            "raw_position_m": list(position),
            "raw_quaternion_xyzw": list(quaternion),
            "full_envelope_bounds_m": [
                envelope.min(axis=0).tolist(),
                envelope.max(axis=0).tolist(),
            ],
            "raw_velocity_mps": list(linear),
            "raw_angular_velocity_radps": list(angular),
            "rotor_rpm": rpm.tolist(),
            "contacts": [
                list(c[:10]) for c in self.env.getContactPoints(bodyA=self.drone.Id)
            ],
            "controller_mode": int(self.drone.mode),
            "native_vertical_velocity_target_mps": (
                self.vertical_pid_witness.last_velocity_target
            ),
            "native_control_ticks": self.native_control_ticks,
            "armed": self.drone in self.env.armed_drones,
            "control_heartbeat_at_s": self.last_control_wall_time,
            "energy_used_j": self.energy_used_j,
            "energy_reserve_fraction": 1 - self.energy_used_j / self.energy_budget_j,
            "observed_clearance_m": min(clearances) if clearances else 3.0,
        }
        self.trace.append(row)
        return row

    @property
    def current(self):
        return self.trace[-1]

    def step(self, position, yaw):
        if time.monotonic() > self.deadline:
            raise TimeoutError("Flight episode exceeded its five-minute budget")
        if self.energy_used_j >= self.energy_budget_j * 0.8:
            raise ValueError("Declared simulation energy reserve limit reached")
        error = np.asarray(position) - np.asarray(self.current["position_m"])
        self.integral_correction = np.clip(
            self.integral_correction + 0.25 * error * self.step_period, -0.15, 0.15
        )
        target = np.asarray(position) + self.integral_correction
        setpoint = np.array([target[0], target[1], yaw, target[2]])
        self.env.set_setpoint(0, setpoint)
        self.command_trace.append(
            {
                "time_s": self.env.elapsed_time,
                "reference_position_m": np.asarray(position).tolist(),
                "setpoint": setpoint.tolist(),
            }
        )
        return self.advance_native()

    def advance_native(self):
        """Advance existing native control without issuing a new outer command."""
        if time.monotonic() > self.deadline:
            raise TimeoutError("Flight episode exceeded its five-minute budget")
        self.env.step()
        motors = self.drone.motors
        rpm = (
            np.asarray(motors.throttle).flatten() * np.asarray(motors.max_rpm).flatten()
        )
        torque = np.abs(np.asarray(motors.torque_coef).flatten()) * rpm**2
        mechanical_power = float(np.sum(torque * np.abs(rpm) * 2 * np.pi / 60))
        if self.drone in self.env.armed_drones:
            self.energy_used_j += (
                mechanical_power * self.step_period / self.electrical_efficiency
            )
        return self.capture()

    def begin_velocity_landing(self):
        # Preserve the running integrators at this bumpless native mode change.
        vertical = self.drone.z_PIDs
        self.env.set_mode(6)
        # Mode 6 uses two-axis attitude arrays; only the scalar vertical chain
        # can carry its state across this SDK mode transition.
        self.drone.z_PIDs = vertical
        self.drone.z_PIDs[0].kd[:] = 0.0
        # The position cascade still carries a velocity error after warm-up.
        # Match measured velocity and transfer the actual PWM into the integral
        # term so removing that cascade error does not remove gravity support.
        current_velocity = float(self.current["body_velocity_mps"][2])
        controller = self.vertical_pid_witness.controller
        controller._integral[:] = np.clip(
            self.vertical_pid_witness.last_output, -controller.limits, controller.limits
        )
        controller._prev_error[:] = 0.0
        self.vertical_controller_gains = [0.4, 0.1, 0.0]
        self.vertical_controller_profile = "cf2x_vertical_v3_no_derivative"
        self.landing_profile = "native_mode6_velocity_v4_matched_pwm_and_velocity"
        return current_velocity

    def prepare_soft_landing_surface(self):
        # Explicit finite foam-pad model: real contact compliance, unchanged
        # acceleration/jerk acceptance limits. No body pose or force is reset.
        self.env.changeDynamics(
            self.drone.Id, -1, contactStiffness=60, contactDamping=1.0, restitution=0
        )
        for index in range(self.env.getNumBodies()):
            body = self.env.getBodyUniqueId(index)
            if body != self.drone.Id:
                self.env.changeDynamics(
                    body, -1, contactStiffness=60, contactDamping=1.0, restitution=0
                )
        self.soft_landing_profile = {
            "type": "finite compliant foam pad",
            "each_surface_stiffness_npm": 60,
            "each_surface_damping_ns_per_m": 1.0,
            "restitution": 0.0,
        }
        self.mass_kg = sum(
            self.env.getDynamicsInfo(self.drone.Id, link)[0]
            for link in range(-1, self.env.getNumJoints(self.drone.Id))
        )

    def begin_ground_unload(self):
        if (
            not self.current["contacts"]
            or np.linalg.norm(self.current["raw_velocity_mps"]) > 0.02
        ):
            raise RuntimeError("Ground unloading requires stationary physical contact")
        self.ground_pwm = np.asarray(self.drone.pwm).copy()
        self.env.set_mode(-1)

    def step_ground_unload(self):
        if not self.current["contacts"]:
            raise RuntimeError("GROUND_CONTACT_LOST: ground motor ramp stopped")
        self.ground_pwm = np.maximum(0.0, self.ground_pwm - 0.1 * self.step_period)
        self.env.set_setpoint(0, self.ground_pwm.copy())
        self.command_trace.append(
            {
                "time_s": self.env.elapsed_time,
                "mode": -1,
                "ground_pwm": self.ground_pwm.tolist(),
                "physical_contact_interlock": True,
            }
        )
        return self.advance_native()

    def step_velocity(self, xy_velocity, yaw_rate, vertical_velocity):
        setpoint = np.array([*xy_velocity, yaw_rate, vertical_velocity], dtype=float)
        self.env.set_setpoint(0, setpoint)
        self.command_trace.append(
            {"time_s": self.env.elapsed_time, "setpoint": setpoint.tolist(), "mode": 6}
        )
        return self.advance_native()

    def add_ramp(self):
        """A stationary sloped physical surface, not a commanded height oracle."""
        shape = self.env.createCollisionShape(3, halfExtents=[1, 1, 0.03])
        orientation = self.env.getQuaternionFromEuler([0, -0.08, 0])
        self.ramp = self.env.createMultiBody(
            baseMass=0,
            baseCollisionShapeIndex=shape,
            basePosition=[0.2, 0, 0.15],
            baseOrientation=orientation,
        )

    def terrain_sample(self, xy):
        start, end = [*map(float, xy), 1.9], [*map(float, xy), -0.1]
        ray = self.env.rayTest(start, end)[0]
        if ray[0] == self.drone.Id:
            # The downward sensor sits below the aircraft's collision envelope.
            start[2] = self.current["raw_position_m"][2] - 0.08
            ray = self.env.rayTest(start, end)[0]
        if ray[0] < 0 or ray[0] == self.drone.Id:
            raise ValueError("Terrain ray has no valid surface or hits the aircraft")
        row = {
            "captured_at_s": time.time(),
            "time_s": self.env.elapsed_time,
            "xy_m": list(map(float, xy)),
            "height_m": float(ray[3][2]),
            "normal": list(ray[4]),
            "body_id": ray[0],
            "ray_start_m": start,
            "confidence": 1.0,
            "confidence_kind": "exact simulator ray coverage, no uncertainty model",
        }
        self.terrain_trace.append(row)
        return row

    def terrain_height_oracle(self, xy):
        if self.ramp is None:
            return 0.0
        position, quaternion = self.env.getBasePositionAndOrientation(self.ramp)
        normal = np.asarray(self.env.getMatrixFromQuaternion(quaternion)).reshape(3, 3)[
            :, 2
        ]
        top = np.asarray(position) + 0.03 * normal
        return float(top[2] - np.dot(normal[:2], np.asarray(xy) - top[:2]) / normal[2])

    def warm_hover(self, seconds=6.0):
        position = np.asarray(self.current["position_m"])
        yaw = self.current["rpy_rad"][2]
        start = self.current["time_s"]
        while self.current["time_s"] - start < seconds - 1e-9:
            self.step(position, yaw)
        return self.current

    def follow_reference(self, target, yaw, *, speed=0.12, duration_limit=20.0):
        reference = np.asarray(self.current["position_m"])
        target = np.asarray(target)
        start = self.current["time_s"]
        while self.current["time_s"] - start < duration_limit:
            delta = target - reference
            distance = float(np.linalg.norm(delta))
            if distance > speed * self.step_period:
                delta *= speed * self.step_period / distance
            reference += delta
            row = self.step(reference, yaw)
            error = float(np.linalg.norm(np.asarray(row["position_m"]) - target))
            if error < 0.03 and np.linalg.norm(row["raw_velocity_mps"]) < 0.03:
                break
        return self.current

    def model_identity(self):
        import inspect
        from hashlib import sha256

        from PyFlyt.core.drones import QuadX

        source = Path(inspect.getfile(QuadX))
        return {
            "plant": "PyFlyt cf2x rotor dynamics",
            "source_path": str(source),
            "source_sha256": sha256(source.read_bytes()).hexdigest(),
            "energy_model": {
                "type": "declared simulation resource reservoir",
                "capacity_j": self.energy_budget_j,
                "mechanical_power": "sum(abs(torque_coef) * rpm^2 * abs(rpm) * 2pi/60)",
                "electrical_efficiency": self.electrical_efficiency,
                "hardware_battery_calibrated": False,
            },
            "physics_hz": self.env.physics_hz,
            "control_hz": 1 / self.step_period,
            "lease_owner": self.lease_owner,
            "vertical_controller_profile": self.vertical_controller_profile,
            "vertical_controller_gains": self.vertical_controller_gains,
            "controller_calibration": (
                "cf2x_controller_cal_r1/summary.json"
                if self.vertical_controller_profile == "cf2x_vertical_v2"
                else "v3 no-derivative profile evaluated in the current finite protocol"
            ),
            "landing_profile": getattr(self, "landing_profile", None),
            "landing_surface": getattr(self, "soft_landing_profile", None),
            "airframe_envelope": self.envelope_profile,
        }

    def close(self):
        self.env.disconnect()
