import numpy as np
import pytest

from atomic_skill_backends.robustness import (
    apply_bullet_dynamics,
    perturb_box,
    perturb_rgb,
    profile,
)


class BulletFixture:
    def __init__(self):
        self.values = {-1: [0.5, 0.8, (0.1, 0.1, 0.1)], 0: [0.0, 0.4, (0.0, 0.0, 0.0)]}
        self.changes = []

    def getNumBodies(self):
        return 1

    def getBodyUniqueId(self, index):
        return 0

    def getNumJoints(self, body):
        return 1

    def getDynamicsInfo(self, body, link):
        return tuple(self.values[link])

    def changeDynamics(self, body, link, **values):
        self.changes.append((body, link, values))
        self.values[link][1] = values["lateralFriction"]
        if "mass" in values:
            self.values[link][0] = values["mass"]
            self.values[link][2] = tuple(values["localInertiaDiagonal"])


def test_clean_profile_does_not_modify_physics_or_pixels(monkeypatch):
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "clean")
    p = BulletFixture()
    result = apply_bullet_dynamics(p, "fixture", 8)
    assert not result["applied"] and not p.changes
    rgb = np.full((16, 16, 3), 120, dtype=np.uint8)
    assert np.array_equal(rgb, perturb_rgb(rgb))


@pytest.mark.parametrize("name,bound", [("mild", 0.1), ("moderate", 0.25)])
def test_physical_mass_change_is_real_bounded_and_repeatable(monkeypatch, name, bound):
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", name)
    monkeypatch.setenv("ATOMIC_TRIAL_SEED", "1234")
    left, right = BulletFixture(), BulletFixture()
    a = apply_bullet_dynamics(left, "fixture", 88)
    b = apply_bullet_dynamics(right, "fixture", 88)
    assert left.values == right.values
    assert left.values[-1][0] != 0.5
    assert left.values[0][0] == 0.0
    assert 1 - bound <= a["mass_scale"] <= 1 + bound
    assert a["mass_scale"] == b["mass_scale"]
    assert a["bodies"][0]["mass_after_kg"] == left.values[-1][0]


def test_observation_noise_is_reproducible_and_does_not_change_source(monkeypatch):
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "moderate")
    rgb = np.full((32, 32, 3), 120, dtype=np.uint8)
    before = rgb.copy()
    a, b = perturb_rgb(rgb), perturb_rgb(rgb)
    assert np.array_equal(rgb, before)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, rgb)
    assert a.dtype == np.uint8


def test_box_noise_preserves_valid_image_bounds(monkeypatch):
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "moderate")
    box = [0.0, 2.0, 30.0, 32.0]
    result = perturb_box(box, (32, 32, 3))
    assert box == [0.0, 2.0, 30.0, 32.0]
    assert 0 <= result[0] < result[2] <= 32
    assert 0 <= result[1] < result[3] <= 32


def test_unknown_profile_is_rejected(monkeypatch):
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "invented")
    with pytest.raises(ValueError):
        profile()


def test_mujoco_disturbance_preserves_initial_state(monkeypatch):
    mujoco = pytest.importorskip("mujoco")
    from atomic_skill_backends.robustness import apply_mujoco_dynamics

    model = mujoco.MjModel.from_xml_string(
        "<mujoco><worldbody><body><freejoint/>"
        '<geom type="sphere" size=".1"/></body></worldbody></mujoco>'
    )
    data = mujoco.MjData(model)
    data.qpos[:3] = [0.1, 0.2, 0.7]
    data.qvel[:] = 0.2
    data.time = 5
    before = data.qpos.copy(), data.qvel.copy(), data.time
    mass = model.body_mass.copy()
    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", "mild")
    receipt = apply_mujoco_dynamics(model, data, "fixture", 8)
    assert np.array_equal(data.qpos, before[0])
    assert np.array_equal(data.qvel, before[1])
    assert data.time == before[2]
    assert np.allclose(model.body_mass, mass * receipt["mass_scale"])


@pytest.mark.parametrize("name", ["mild", "moderate"])
def test_dosing_keeps_attainable_quantity_and_scale_tare(monkeypatch, tmp_path, name):
    pytest.importorskip("mujoco")
    from atomic_skill_backends.mujoco_tool_backend import ToolPlant

    monkeypatch.setenv("ATOMIC_ROBUSTNESS_PROFILE", name)
    monkeypatch.setenv("ATOMIC_TRIAL_SEED", "73300001")
    plant = ToolPlant("dose", tmp_path)
    masses = [
        float(plant.model.body_mass[plant.model.body(n).id]) for n in plant.grain_names
    ]
    assert masses == pytest.approx([0.001] * 8)
    assert sum(masses[:4]) * 1000 == pytest.approx(4.0)
    assert plant.model.body_mass[plant.model.body("scale").id] == pytest.approx(0.02)
    assert len(plant.perturbation["preserved_calibration_bodies"]) == 9
    assert plant.model.body_mass[plant.model.body("gate").id] == pytest.approx(
        0.004 * plant.perturbation["mass_scale"]
    )
    assert plant.perturbation["friction_scale"] != 1.0
    assert plant.perturbation["damping_scale"] != 1.0
    plant.close()
