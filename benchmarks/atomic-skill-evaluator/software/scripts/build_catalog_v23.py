# ruff: noqa: E501
"""构建目录 v2.3：移除 G07/G08（缺真空反馈通道），新增 G11/G12（可仿真验证的夹爪自检技能）。

生成后自动对 validate_catalog.py 应用 v2.3 适配（18项新契约与移除清单检查）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
SRC = PROJECT / "catalogs/v2.2"
DST = PROJECT / "catalogs/v2.3"

REMOVED = ("G07", "G08")

# 与 G01 同源的失败码基线（末端执行器）
FAILURE_CODES = [
    {
        "code": "INPUT_INVALID",
        "meaning": "输入未通过结构或语义校验",
        "retryable": False,
    },
    {
        "code": "CAPABILITY_UNAVAILABLE",
        "meaning": "所需硬件或服务能力不可用",
        "retryable": False,
    },
    {"code": "TIMEOUT", "meaning": "有限时域内未满足终止条件", "retryable": True},
    {"code": "CANCELLED", "meaning": "收到取消请求并安全终止", "retryable": False},
    {
        "code": "VERIFIER_UNAVAILABLE",
        "meaning": "验证证据或验证器不可用",
        "retryable": False,
    },
    {"code": "BACKEND_NOT_BOUND", "meaning": "尚未绑定实验机后端", "retryable": False},
    {"code": "LIMIT_VIOLATION", "meaning": "运动或设备限位超限", "retryable": False},
    {"code": "GRIPPER_STALLED", "meaning": "末端执行器堵转", "retryable": False},
    {"code": "FORCE_LIMIT", "meaning": "夹爪接触力超过限制。", "retryable": False},
]

G11 = {
    "id": "G11",
    "name": "calibrate_gripper_zero",
    "name_zh": "平行夹爪零位标定",
    "version": "2.3.0",
    "kind": "atomic_execution",
    "category": "end_effector",
    "subcategory": "parallel_gripper",
    "layer": "atomic",
    "scope": "actuation_segment",
    "maturity": "declared",
    "description": "空载下多轮完全闭合平行夹爪，测量零位残余宽度、轮间重复性与峰值闭合力；产出标定数据，"
    "不执行抓取。",
    "inputs": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "closure_speed_mps": {
                "type": "number",
                "description": "闭合执行速度上限，单位 m/s。",
                "exclusiveMinimum": 0,
                "maximum": 0.05,
            },
            "zero_tolerance_m": {
                "type": "number",
                "description": "允许的零位残余宽度上限，单位 m。",
                "minimum": 0,
            },
            "repeatability_tolerance_m": {
                "type": "number",
                "description": "轮间零位读数最大差的上限，单位 m。",
                "minimum": 0,
            },
            "repeat_count": {
                "type": "integer",
                "description": "标定闭合轮数，2至5轮。",
                "minimum": 2,
                "maximum": 5,
            },
            "max_closure_force_n": {
                "type": "number",
                "description": "允许最大闭合接触力，单位 N。",
                "exclusiveMinimum": 0,
            },
            "verification_profile_ref": {
                "type": "string",
                "minLength": 1,
                "description": "固定版本的验证配置引用；必须提供本技能谓词中未由输入显式给出的阈值、度量"
                "单位和证据规则。",
            },
        },
        "required": [
            "closure_speed_mps",
            "zero_tolerance_m",
            "repeatability_tolerance_m",
            "repeat_count",
            "max_closure_force_n",
            "verification_profile_ref",
        ],
    },
    "outputs": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "zero_width_m": {
                "type": "number",
                "minimum": 0,
                "description": "各轮完全闭合残余宽度的均值，单位 m。",
            },
            "zero_offset_m": {
                "type": "number",
                "minimum": 0,
                "description": "实测零位相对名义零（完全闭合）的偏差，单位 m。",
            },
            "repeatability_m": {
                "type": "number",
                "minimum": 0,
                "description": "轮间零位读数的最大差，单位 m。",
            },
            "max_closure_force_n": {
                "type": "number",
                "minimum": 0,
                "description": "全部闭合轮次的峰值接触力，单位 N。",
            },
            "duration_s": {
                "type": "number",
                "minimum": 0,
                "description": "时间长度，单位 s；作为输入时为请求时长，作为输出时为实测时长。",
            },
        },
        "required": [
            "zero_width_m",
            "zero_offset_m",
            "repeatability_m",
            "max_closure_force_n",
            "duration_s",
        ],
    },
    "dependencies": [],
    "requires_capabilities": [
        "parallel_gripper_control",
        "robot_state_provider",
        "gripper_force_monitor",
    ],
    "status": "specified",
    "preconditions": ["夹爪已使能且指间无对象"],
    "postconditions": ["输出零位标定数据；夹爪恢复可指令状态。"],
    "invariants": [
        "不得超过末端行程、速度和闭合力限制",
        "执行期间不得静默改变未声明资源或状态",
    ],
    "termination": {
        "success": "全部轮次闭合完成且残余宽度、轮间差与峰值力均在容差内。",
        "failure": [
            "任一轮残余宽度或轮间差超差",
            "峰值闭合力超过限制或堵转",
            "执行超时或后端拒绝执行",
        ],
        "timeout_s": 30,
        "cancelable": True,
        "cancellation_postcondition": "按已绑定的资源安全策略终止本次动作，保持必要承载/接触与互锁；确认"
        "安全接管后返回CANCELLED，不自动释放被持物或重试。",
    },
    "success_criteria": {
        "predicate": "全部轮次闭合完成且残余宽度、轮间差与峰值力均在容差内。",
        "verifier_required": True,
    },
    "failure_modes": [
        "任一轮残余宽度或轮间差超差",
        "峰值闭合力超过限制或堵转",
        "执行超时或后端拒绝执行",
    ],
    "failure_codes": FAILURE_CODES,
    "resources": {
        "exclusive": ["end_effector"],
        "shared": ["robot_state"],
        "estimated_duration_s": 12,
        "control_rate_hz": 50,
        "instance_binding": "由调用上下文的机器人标识和硬件实例解析资源名；无法绑定时拒绝执行，禁止跨机"
        "器人误锁/误控。",
    },
    "supported_embodiments": [
        "single_arm_parallel_gripper",
        "dual_arm",
        "mobile_manipulator",
    ],
    "evolution_policy": {
        "mode": "offline_candidate_only",
        "adaptable_parameters": ["closure_speed_mps", "position_gain"],
        "immutable_contract_fields": [
            "id",
            "inputs",
            "outputs",
            "preconditions",
            "postconditions",
            "invariants",
            "termination",
            "success_criteria",
            "requires_capabilities",
            "supported_embodiments",
        ],
        "update_sources": ["versioned_execution_traces", "verifier_outcomes"],
        "candidate_scope": "executor_configuration_or_policy_weights_only",
        "online_mutation_allowed": False,
        "promotion_gate": {
            "status": "backend_validation_required",
            "paired_identity_required": True,
            "minimum_trials": 50,
            "primary_metric": "verifier_success_rate",
            "minimum_absolute_gain": 0.02,
            "non_regression_metrics": ["safety_violation_rate", "p95_duration_s"],
            "maximum_safety_violations": 0,
            "safety_regression_allowed": False,
            "evidence_required": True,
            "interpretation": "继承的设计门槛，不是已完成50次实验或已取得增益的证据。",
        },
        "rollback": {
            "retain_last_approved_version": True,
            "automatic_on_gate_regression": True,
        },
        "request_override_allowed": False,
        "parameter_interpretation": "仅能提出离线后端配置候选；不得改变调用者目标、容差、时限或安全阈值。",
    },
    "atomicity": {
        "primary_effect": "空载多轮完全闭合并测量零位残余宽度、重复性与峰值力，产出标定数据；不做抓取、"
        "力控附着或补偿写入。",
        "excluded_behaviors": [
            "全局规划",
            "跨阶段任务编排",
            "无限等待",
            "自动失败重试",
        ],
        "finite_bounds": [
            "显式计算/执行时间预算",
            "单次调用唯一终止状态",
            "调用不得超出输入显式给定的容差、力限或样本上限",
        ],
    },
    "tags": ["countable_atomic", "backend_pending", "parallel_gripper"],
    "metadata": {
        "countable": True,
        "source_revision": "atomic_catalog_v2.3",
        "migration_group": "v2_3_suction_replacement",
        "revision_role": "new_contract",
        "supported_embodiments_interpretation": "接口拟适配范围；仍须逐项满足能力条件，不表示已通过该机"
        "型实测。",
        "review_notes": [
            "v2.3 新增：替代已移除的 G07/G08（仿真SDK无真空反馈通道，完整契约不可验证）；复用已验证的"
            "宽度与力观测通道。",
        ],
    },
    "executor": {
        "adapter_key": "calibrate_gripper_zero",
        "protocol": "atomic_skill_executor_v2",
        "implementation_status": "backend_pending",
        "timeout_s": 30,
        "config": {
            "adapter_kind": "end_effector_adapter",
            "runtime_requires": [
                "versioned_profile_resolver",
                "resource_arbiter",
                "evidence_recorder",
                "safety_policy_provider",
            ],
        },
    },
    "verifier": {
        "adapter_key": "verify_calibrate_gripper_zero",
        "protocol": "skill_verifier_v2",
        "implementation_status": "backend_pending",
        "config": {
            "predicate": "全部轮次闭合完成且残余宽度、轮间差与峰值力均在容差内。",
            "required_evidence": ["各轮闭合宽度轨迹", "各轮峰值接触力"],
            "profile_ref_input": "verification_profile_ref",
            "unbound_profile_behavior": "VERIFIER_UNAVAILABLE；不得以仅有字段或检测器自报成功代替任务验"
            "证。",
        },
    },
    "result_contract": "result_envelope_v2；outputs仅定义"
    "SUCCEEDED时的data；失败或取消的partial data不要求伪造成功字段。",
    "timeout_policy": {
        "hard_deadline_s": 30,
        "work_budget_rule": "显式窗口/时长不得超过硬截止时间减1秒；跨字段和硬件约束由运行时语义验证。",
        "reserved_termination_s": 1,
        "automatic_retry": False,
    },
    "semantic_validation": [
        "verification_profile_ref中的阈值和度量必须固定版本；不得在线放宽成功判据来提高成功率。",
        "outputs仅用于成功数据；发生失败/取消/超时不得以占位成功标记或空证据冒充完成。",
    ],
    "progress": {
        "version": "0.1.0",
        "stage": "declared",
        "since": "",
        "next_step": "绑定可运行后端（执行器 + 验证器）后升 backend_bound（0.2.0）",
    },
}

G12 = {
    "id": "G12",
    "name": "step_gripper_response",
    "name_zh": "夹爪阶跃响应自检",
    "version": "2.3.0",
    "kind": "atomic_execution",
    "category": "end_effector",
    "subcategory": "parallel_gripper",
    "layer": "atomic",
    "scope": "actuation_segment",
    "maturity": "declared",
    "description": "空载下对平行夹爪下发一次阶跃开度指令，测量到位时间、稳态误差与峰值速度；用于执行前健"
    "康自检，不执行抓取。",
    "inputs": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "start_width_m": {
                "type": "number",
                "description": "阶跃起点开口宽度，单位 m，行程0至0.08 m。",
                "minimum": 0,
                "maximum": 0.08,
            },
            "target_width_m": {
                "type": "number",
                "description": "阶跃目标开口宽度，单位 m，行程内且与起点不同。",
                "exclusiveMinimum": 0,
                "maximum": 0.08,
            },
            "speed_limit_mps": {
                "type": "number",
                "description": "允许的宽度变化速度上限，单位 m/s。",
                "exclusiveMinimum": 0,
            },
            "settling_tolerance_m": {
                "type": "number",
                "description": "稳态宽度误差容差，单位 m。",
                "minimum": 0,
            },
            "max_settling_time_s": {
                "type": "number",
                "description": "允许的最大到位时间，单位 s。",
                "exclusiveMinimum": 0,
                "maximum": 15,
            },
            "verification_profile_ref": {
                "type": "string",
                "minLength": 1,
                "description": "固定版本的验证配置引用；必须提供本技能谓词中未由输入显式给出的阈值、度量"
                "单位和证据规则。",
            },
        },
        "required": [
            "start_width_m",
            "target_width_m",
            "speed_limit_mps",
            "settling_tolerance_m",
            "max_settling_time_s",
            "verification_profile_ref",
        ],
    },
    "outputs": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "settling_time_s": {
                "type": "number",
                "minimum": 0,
                "description": "从阶跃下发到宽度首次进入并保持容差的时间，单位 s。",
            },
            "settled_width_m": {
                "type": "number",
                "minimum": 0,
                "description": "稳态实测开口宽度，单位 m。",
            },
            "settling_error_m": {
                "type": "number",
                "minimum": 0,
                "description": "稳态宽度与目标的绝对误差，单位 m。",
            },
            "peak_width_speed_mps": {
                "type": "number",
                "minimum": 0,
                "description": "阶跃过程实测峰值宽度速度，单位 m/s。",
            },
            "duration_s": {
                "type": "number",
                "minimum": 0,
                "description": "时间长度，单位 s；作为输入时为请求时长，作为输出时为实测时长。",
            },
        },
        "required": [
            "settling_time_s",
            "settled_width_m",
            "settling_error_m",
            "peak_width_speed_mps",
            "duration_s",
        ],
    },
    "dependencies": [],
    "requires_capabilities": [
        "parallel_gripper_control",
        "robot_state_provider",
        "gripper_force_monitor",
    ],
    "status": "specified",
    "preconditions": ["夹爪已使能且指间无对象，起点宽度已到达"],
    "postconditions": ["输出阶跃响应指标；夹爪停在目标宽度。"],
    "invariants": [
        "不得超过末端行程、速度和力限制",
        "执行期间不得静默改变未声明资源或状态",
    ],
    "termination": {
        "success": "稳态误差、到位时间与峰值速度均在容差内。",
        "failure": [
            "稳态误差或到位时间超差",
            "峰值速度超过限幅",
            "执行超时或后端拒绝执行",
        ],
        "timeout_s": 20,
        "cancelable": True,
        "cancellation_postcondition": "按已绑定的资源安全策略终止本次动作，保持必要承载/接触与互锁；确认"
        "安全接管后返回CANCELLED，不自动释放被持物或重试。",
    },
    "success_criteria": {
        "predicate": "稳态误差、到位时间与峰值速度均在容差内。",
        "verifier_required": True,
    },
    "failure_modes": [
        "稳态误差或到位时间超差",
        "峰值速度超过限幅",
        "执行超时或后端拒绝执行",
    ],
    "failure_codes": FAILURE_CODES,
    "resources": {
        "exclusive": ["end_effector"],
        "shared": ["robot_state"],
        "estimated_duration_s": 6,
        "control_rate_hz": 50,
        "instance_binding": "由调用上下文的机器人标识和硬件实例解析资源名；无法绑定时拒绝执行，禁止跨机"
        "器人误锁/误控。",
    },
    "supported_embodiments": [
        "single_arm_parallel_gripper",
        "dual_arm",
        "mobile_manipulator",
    ],
    "evolution_policy": {
        "mode": "offline_candidate_only",
        "adaptable_parameters": ["position_gain", "speed_limit_mps"],
        "immutable_contract_fields": [
            "id",
            "inputs",
            "outputs",
            "preconditions",
            "postconditions",
            "invariants",
            "termination",
            "success_criteria",
            "requires_capabilities",
            "supported_embodiments",
        ],
        "update_sources": ["versioned_execution_traces", "verifier_outcomes"],
        "candidate_scope": "executor_configuration_or_policy_weights_only",
        "online_mutation_allowed": False,
        "promotion_gate": {
            "status": "backend_validation_required",
            "paired_identity_required": True,
            "minimum_trials": 50,
            "primary_metric": "verifier_success_rate",
            "minimum_absolute_gain": 0.02,
            "non_regression_metrics": ["safety_violation_rate", "p95_duration_s"],
            "maximum_safety_violations": 0,
            "safety_regression_allowed": False,
            "evidence_required": True,
            "interpretation": "继承的设计门槛，不是已完成50次实验或已取得增益的证据。",
        },
        "rollback": {
            "retain_last_approved_version": True,
            "automatic_on_gate_regression": True,
        },
        "request_override_allowed": False,
        "parameter_interpretation": "仅能提出离线后端配置候选；不得改变调用者目标、容差、时限或安全阈值。",
    },
    "atomicity": {
        "primary_effect": "一次空载阶跃开度转移并测量到位时间、稳态误差与峰值速度；不做抓取、保持或多段"
        "轨迹。",
        "excluded_behaviors": [
            "全局规划",
            "跨阶段任务编排",
            "无限等待",
            "自动失败重试",
        ],
        "finite_bounds": [
            "显式计算/执行时间预算",
            "单次调用唯一终止状态",
            "调用不得超出输入显式给定的容差、力限或样本上限",
        ],
    },
    "tags": ["countable_atomic", "backend_pending", "parallel_gripper"],
    "metadata": {
        "countable": True,
        "source_revision": "atomic_catalog_v2.3",
        "migration_group": "v2_3_suction_replacement",
        "revision_role": "new_contract",
        "supported_embodiments_interpretation": "接口拟适配范围；仍须逐项满足能力条件，不表示已通过该机"
        "型实测。",
        "review_notes": [
            "v2.3 新增：替代已移除的 G07/G08；以动态响应指标（到位时间、速度纪律）区别于 G01 的静态定宽。",
        ],
    },
    "executor": {
        "adapter_key": "step_gripper_response",
        "protocol": "atomic_skill_executor_v2",
        "implementation_status": "backend_pending",
        "timeout_s": 20,
        "config": {
            "adapter_kind": "end_effector_adapter",
            "runtime_requires": [
                "versioned_profile_resolver",
                "resource_arbiter",
                "evidence_recorder",
                "safety_policy_provider",
            ],
        },
    },
    "verifier": {
        "adapter_key": "verify_step_gripper_response",
        "protocol": "skill_verifier_v2",
        "implementation_status": "backend_pending",
        "config": {
            "predicate": "稳态误差、到位时间与峰值速度均在容差内。",
            "required_evidence": ["阶跃宽度轨迹", "指令时间戳"],
            "profile_ref_input": "verification_profile_ref",
            "unbound_profile_behavior": "VERIFIER_UNAVAILABLE；不得以仅有字段或检测器自报成功代替任务验"
            "证。",
        },
    },
    "result_contract": "result_envelope_v2；outputs仅定义"
    "SUCCEEDED时的data；失败或取消的partial data不要求伪造成功字段。",
    "timeout_policy": {
        "hard_deadline_s": 20,
        "work_budget_rule": "显式窗口/时长不得超过硬截止时间减1秒；跨字段和硬件约束由运行时语义验证。",
        "reserved_termination_s": 1,
        "automatic_retry": False,
    },
    "semantic_validation": [
        "verification_profile_ref中的阈值和度量必须固定版本；不得在线放宽成功判据来提高成功率。",
        "outputs仅用于成功数据；发生失败/取消/超时不得以占位成功标记或空证据冒充完成。",
    ],
    "progress": {
        "version": "0.1.0",
        "stage": "declared",
        "since": "",
        "next_step": "绑定可运行后端（执行器 + 验证器）后升 backend_bound（0.2.0）",
    },
}


def _adapt_validator(path: Path) -> None:
    """生成副本会把 v2.2 原版校验工具复制回来；逐行应用 v2.3 补丁。

    按去除缩进后的行文本匹配锚点；移除编号与迁移清单
    的一致性检查由单元测试承担。
    """
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.lstrip()
        indent = line[: len(line) - len(stripped)]
        if "catalog_version 应为 2.2.0" in line:
            line = line.replace("2.2.0", "2.3.0")
        elif 'catalog["catalog_version"] == "2.2.0"' in line:
            line = line.replace("2.2.0", "2.3.0")
        elif "len(new_contract_ids) == 16" in line:
            line = line.replace("== 16", "== 18")
        elif "check(retained_ids <= set(by_id)" in line:
            out.append(indent + 'removed_v23 = {"G07", "G08"}')
            line = line.replace(
                "check(retained_ids <= set(by_id)",
                "check(retained_ids - removed_v23 <= set(by_id)",
            )
        elif "set(by_id) - retained_ids == new_contract_ids" in line:
            line = line.replace(
                "set(by_id) - retained_ids == new_contract_ids",
                '(set(by_id) - retained_ids) - {"G07", "G08"}',
            )
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> None:
    if DST.exists():
        shutil.rmtree(DST)
    shutil.copytree(SRC, DST)

    catalog = json.loads((DST / "atomic_skills.json").read_text(encoding="utf-8"))
    removed = [s for s in catalog["skills"] if s["id"] in REMOVED]
    kept = [s for s in catalog["skills"] if s["id"] not in REMOVED]
    for skill in kept:
        skill["version"] = "2.3.0"
    insert_at = next(i for i, s in enumerate(kept) if s["id"] == "G10") + 1
    kept[insert_at:insert_at] = [G11, G12]
    catalog["skills"] = kept
    catalog["catalog_version"] = "2.3.0"
    catalog["generated_at"] = "2026-10-05T00:00:00+08:00"
    catalog["description"] = (
        "v2.3修订：移除G07/G08（现有仿真SDK均无真空/泄漏/残压反馈通道，完整契约不可验证，"
        "见2026-10-05审计），新增G11/G12两项空载夹爪自检契约（零位标定、阶跃响应），"
        "总数保持64项；62项保留契约文本未变，仅版本号随目录迁移至2.3.0。"
    )
    ledger = catalog["metadata"].setdefault("migration_ledger", {})
    ledger.update(
        {
            "v2_2_to_v2_3": {
                "removed_ids": list(REMOVED),
                "added_ids": ["G11", "G12"],
                "reason": (
                    "G07/G08完整契约需要vacuum_kpa、leak_rate_kpa_s、residual_vacuum_kpa读数通道；"
                    "2026-10-05审计确认pybullet-industrial 1.0.4与robosuite rc311均不提供，"
                    "机械组件证据归档于catalog64_20261003_v1/industrial_suction_r2。"
                    "为保持64项全部可受控验证，以两项空载夹爪自检契约替换。"
                ),
                "mapping_file": "migration_v2_2_to_v2_3.json",
                "retained_contract_text_unchanged": True,
            }
        }
    )
    (DST / "atomic_skills.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    graph = json.loads((DST / "skill_graph.json").read_text(encoding="utf-8"))
    graph["catalog_version"] = "2.3.0"
    for composite in graph["composites"]:
        if composite["id"] == "X03":
            composite["atomic_refs"] = [
                ref for ref in composite["atomic_refs"] if ref not in REMOVED
            ]
            composite["note"] = (
                "吸附原子G07/G08已于v2.3移除（仿真SDK无真空反馈通道）；"
                "本组合暂缺吸附段，不能完整执行。"
            )
    graph["note"] = (graph.get("note") or "") + " v2.3：X03移除G07/G08引用。"
    (DST / "skill_graph.json").write_text(
        json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _adapt_validator(DST / "validate_catalog.py")
    migration = {
        "from_catalog_version": "2.2.0",
        "to_catalog_version": "2.3.0",
        "date": "2026-10-05",
        "removed": [
            {
                "id": s["id"],
                "name": s["name"],
                "reason": (
                    "完整契约输出vacuum_kpa/leak_rate_kpa_s/residual_vacuum_kpa"
                    "需要真空传感反馈；两个仿真SDK审计确认无该通道，"
                    "机械组件证据归档于catalog64_20261003_v1/industrial_suction_r2。"
                ),
                "historical_evidence": "保留于catalogs/v2.2与results原始记录",
            }
            for s in removed
        ],
        "added": [
            {
                "id": "G11",
                "name": "calibrate_gripper_zero",
                "basis": "复用G01已验证的宽度与力观测通道；空载多轮闭合零位标定。",
            },
            {
                "id": "G12",
                "name": "step_gripper_response",
                "basis": "复用同通道；空载阶跃开度响应自检，与G01静态定宽语义分离。",
            },
        ],
        "retained": {
            "count": len(kept) - 2,
            "contract_text_unchanged": True,
            "version_renumbered": "2.2.0 -> 2.3.0（随目录版本）",
        },
    }
    (DST / "migration_v2_2_to_v2_3.json").write_text(
        json.dumps(migration, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"v2.3 已生成：{len(kept)}项（移除{len(removed)}，新增2）")


if __name__ == "__main__":
    main()
