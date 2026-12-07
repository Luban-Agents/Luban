"""Real SDK attach/release probe; unavailable vacuum feedback stays unavailable."""

from __future__ import annotations

import argparse
import inspect
import json
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import numpy as np
from followup_support import reserve_skill_call, save_json

from atomic_skill_backends.guards import AtomicSemanticGuard
from omni_atomic_skills import (
    ExecutionContext,
    ExecutionObservation,
    JsonlEventSink,
    PreparedCommand,
    RuntimeExecutionError,
    SkillRegistry,
    SkillRuntime,
    VerificationResult,
    VerificationVerdict,
)


class MissingVacuumBackend:
    def prepare(self, contract, inputs, context):
        return PreparedCommand(
            command=dict(inputs), metadata={"success_claimed": False}
        )


class MissingVacuumEnvironment:
    def execute(self, invocation, context):
        return ExecutionObservation(
            environment_executed=False,
            error_code="CAPABILITY_UNAVAILABLE",
            error_message=(
                "SDK has no vacuum/leak/residual sensor; mechanical probe saved"
            ),
        )


class MissingVacuumVerifier:
    def verify(self, contract, invocation, observation, context):
        return VerificationResult(
            verdict=VerificationVerdict.INCONCLUSIVE,
            reason="No independent vacuum pressure/leak/residual feedback",
            verifier_key="industrial_missing_vacuum",
            independent=False,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    import pybullet as p
    import pybullet_industrial as industrial

    robot_xml = """<robot name="registered_vertical_mount"><link name="base">
    <inertial><mass value="0.001"/><inertia ixx="0.000001" iyy="0.000001"
    izz="0.000001" ixy="0" ixz="0" iyz="0"/></inertial></link>
    <link name="mount"><inertial><mass value="0.02"/><inertia ixx="0.001"
    iyy="0.001" izz="0.001" ixy="0" ixz="0" iyz="0"/></inertial></link>
    <joint name="lift" type="prismatic"><parent link="base"/><child link="mount"/>
    <axis xyz="0 0 1"/><limit lower="0" upper="0.1" effort="3" velocity="0.05"/>
    </joint></robot>"""
    cup_xml = """<robot name="registered_suction_tool"><link name="base">
    <inertial><mass value="0.001"/><inertia ixx="0.000001" iyy="0.000001"
    izz="0.000001" ixy="0" ixz="0" iyz="0"/></inertial></link>
    <link name="cup_face"><inertial><mass value="0.01"/><inertia ixx="0.0001"
    iyy="0.0001" izz="0.0001" ixy="0" ixz="0" iyz="0"/></inertial>
    <collision><geometry><cylinder radius="0.012" length="0.02"/></geometry></collision>
    <visual><geometry><cylinder radius="0.012" length="0.02"/></geometry></visual>
    </link><joint name="fixed_face" type="fixed"><parent link="base"/>
    <child link="cup_face"/></joint></robot>"""
    robot_file = args.output / "mount.urdf"
    robot_file.write_text(robot_xml)
    cup_file = args.output / "cup.urdf"
    cup_file.write_text(cup_xml)
    p.connect(p.DIRECT)
    p.setGravity(0, 0, -9.81)
    p.setTimeStep(1 / 240)
    registry = SkillRegistry.load_json_files(
        [args.project / "catalogs/v2.2/atomic_skills.json"]
    )
    rt = SkillRuntime(
        registry, event_sink=JsonlEventSink(args.output / "runtime_events.jsonl")
    )
    rt.register_guard("default", AtomicSemanticGuard())
    rt.register_environment("suction", MissingVacuumEnvironment())
    records = []
    states = []
    try:
        robot = industrial.RobotBase(
            str(robot_file),
            np.array([0, 0, 0.15]),
            np.array([0, 0, 0, 1]),
            default_endeffector="mount",
        )
        tool = industrial.SuctionGripper(
            str(cup_file),
            np.array([0, 0, 0.15]),
            np.array([0, 0, 0, 1]),
            coupled_robots=robot,
            tcp_frame="cup_face",
            suction_links=["cup_face"],
        )
        table = p.createCollisionShape(p.GEOM_BOX, halfExtents=[0.1, 0.1, 0.01])
        p.createMultiBody(
            baseMass=0, baseCollisionShapeIndex=table, basePosition=[0, 0, 0.11]
        )
        cube = p.createCollisionShape(p.GEOM_BOX, halfExtents=[0.01] * 3)
        obj = p.createMultiBody(
            baseMass=0.03, baseCollisionShapeIndex=cube, basePosition=[0, 0, 0.13]
        )

        def advance(steps, phase):
            for _ in range(steps):
                p.stepSimulation()
                states.append(
                    {
                        "time_s": len(states) / 240,
                        "phase": phase,
                        "object_pose": [
                            *p.getBasePositionAndOrientation(obj)[0],
                            *p.getBasePositionAndOrientation(obj)[1],
                        ],
                        "mount_position_m": float(p.getJointState(robot.urdf, 0)[0]),
                        "contacts": [
                            list(c[:10]) for c in p.getContactPoints(bodyA=tool.urdf)
                        ],
                        "constraints": [
                            p.getConstraintUniqueId(i)
                            for i in range(p.getNumConstraints())
                        ],
                    }
                )

        p.setJointMotorControl2(
            robot.urdf,
            0,
            p.POSITION_CONTROL,
            targetPosition=0,
            force=3,
            maxVelocity=0.05,
        )
        advance(240, "precontact")
        source = Path(inspect.getfile(industrial.SuctionGripper))
        identity = {
            "package": "pybullet-industrial",
            "version": version("pybullet-industrial"),
            "source_sha256": sha256(source.read_bytes()).hexdigest(),
            "feedback_fields": [
                name
                for name in dir(tool)
                if any(
                    s in name.lower() for s in ("pressure", "vacuum", "leak", "vent")
                )
            ],
            "source_file": str(source),
            "official_docs": "https://pybullet-industrial.readthedocs.io/en/stable/how_to_use.html",
            "vacuum_sensor_available": False,
        }
        save_json(args.output / "sdk_identity.json", identity)
        activation_call = reserve_skill_call(args.budget)
        initial_z = p.getBasePositionAndOrientation(obj)[0][2]
        activated = tool.activate()
        advance(120, "G07_component_activate")
        save_json(
            args.output / "G07_mechanical_probe.json",
            {
                "call_id": activation_call,
                "actual_sdk_method": "SuctionGripper.activate",
                "coupled_bodies": activated,
                "target_body": obj,
                "constraints": list(tool.suction_constraints),
                "arm_target_unchanged": True,
                "vacuum_kpa": None,
                "leak_rate_kpa_s": None,
                "full_contract_verified": False,
            },
        )
        # Separate upstream motion proves mechanical retention, not vacuum feedback.
        p.setJointMotorControl2(
            robot.urdf,
            0,
            p.POSITION_CONTROL,
            targetPosition=0.03,
            force=3,
            maxVelocity=0.05,
        )
        advance(480, "separate_mechanical_retention_check")
        lifted_z = p.getBasePositionAndOrientation(obj)[0][2]
        release_call = reserve_skill_call(args.budget)
        constraints_before = list(tool.suction_constraints)
        tool.deactivate()
        advance(240, "G08_component_release")
        live = [p.getConstraintUniqueId(i) for i in range(p.getNumConstraints())]
        released_z = p.getBasePositionAndOrientation(obj)[0][2]
        save_json(
            args.output / "G08_mechanical_probe.json",
            {
                "call_id": release_call,
                "actual_sdk_method": "SuctionGripper.deactivate",
                "constraint_ids_removed": all(
                    i not in live for i in constraints_before
                ),
                "sdk_stale_constraint_list": list(tool.suction_constraints),
                "native_live_constraints": live,
                "mount_target_unchanged_during_release": True,
                "initial_object_z_m": initial_z,
                "retained_object_z_m": lifted_z,
                "released_object_z_m": released_z,
                "mechanical_lifted_then_released": lifted_z - initial_z > 0.02
                and lifted_z - released_z > 0.02,
                "residual_vacuum_kpa": None,
                "full_contract_verified": False,
            },
        )
        for skill, call in [("G07", activation_call), ("G08", release_call)]:
            c = registry.resolve(skill)
            rt.register_backend(c.executor.adapter_key, MissingVacuumBackend())
            rt.register_verifier(c.verifier.adapter_key, MissingVacuumVerifier())
            inputs = (
                {
                    "object_id": "suction-coupon-32",
                    "vacuum_target_kpa": 40,
                    "seal_timeout_s": 2,
                    "leak_rate_limit_kpa_s": 0.2,
                    "verification_profile_ref": "profile://catalog64/industrial-suction-feedback-v1",
                }
                if skill == "G07"
                else {
                    "attachment_id": "component-attachment://native-ideal-constraint",
                    "vent_duration_s": 1,
                    "residual_vacuum_limit_kpa": 2,
                    "verification_profile_ref": "profile://catalog64/industrial-suction-feedback-v1",
                }
            )
            save_json(
                args.output / (skill + "_protocol.json"),
                {
                    "inputs": inputs,
                    "sdk": identity,
                    "available_capabilities": [
                        "suction_control",
                        "attachment_estimator",
                    ],
                    "missing_capability": "vacuum_sensor",
                    "component_actuation_attempted": True,
                },
            )
            try:
                result = rt.execute(
                    skill,
                    inputs,
                    context=ExecutionContext(
                        episode_id=args.output.name + ":" + skill,
                        capabilities=frozenset(
                            ["suction_control", "attachment_estimator"]
                        ),
                    ),
                    version_constraint="==2.2.0",
                    environment_key="suction",
                )
                result_data = result.to_dict()
                status = result.status.value
            except RuntimeExecutionError as error:
                result_data = {
                    "error_code": error.code,
                    "error_message": str(error),
                    "events": [event.to_dict() for event in error.events],
                }
                status = "rejected_missing_vacuum_feedback"
            row = {
                "skill": skill,
                "call_id": call,
                "status": status,
                "result": result_data,
                "genuine_feedback_limit": [
                    "vacuum_kpa",
                    "leak_rate_kpa_s",
                    "residual_vacuum_kpa",
                ],
            }
            records.append(row)
            save_json(args.output / (skill + "_result.json"), row)
            print(
                json.dumps(
                    {
                        "skill": skill,
                        "status": row["status"],
                        "reason": row["result"].get("error_message"),
                    }
                ),
                flush=True,
            )
        save_json(
            args.output / "summary.json",
            {
                "records": records,
                "mechanical_components_executed": True,
                "full_suction_contract_success": False,
            },
        )
    finally:
        save_json(args.output / "physics_trajectory.json", {"states": states})
        p.disconnect()


if __name__ == "__main__":
    main()
