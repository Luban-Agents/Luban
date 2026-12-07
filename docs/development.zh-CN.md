[English](development.md) · [简体中文](development.zh-CN.md)

# 开发与测试

修改契约前先阅读下方的架构规则。源码分为 `src/luban` 与独立原子技能契约包
`src/omni_atomic_skills`；原子技能执行后端与评测器位于
[`benchmarks/atomic-skill-evaluator`](https://github.com/Luban-Agents/Luban/tree/main/benchmarks/atomic-skill-evaluator)。

```bash
uv sync --frozen --group dev --python 3.11
.venv/bin/python -m ruff check src tests scripts
.venv/bin/python -m ruff format --check src tests
.venv/bin/python -m mypy
.venv/bin/python -m pytest
.venv/bin/python scripts/validate_configs.py
uv build
```

`bash scripts/ci.sh` 执行同类检查并构建分发包。默认测试不使用付费 API、硬件或仿真资产下载。
部分可选协议测试在 SDK 缺失时跳过，安装对应 extra 后执行。耗时集成测试不进入默认快速测试集。

发布回归测试覆盖诊断凭据转义、YAML 默认值与路径归属、生命周期竞争更新、
有限 latent 序列、归档来源；入口为 `pytest tests/release`。
为真实行为修复增加小型回归，避免给纯排版写实现镜像测试。

`.github/workflows/ci.yml` 固定上游 Action commit，只有 contents read 权限。
新 Ubuntu runner 先装核心，再装全部客户端与 full-test，不依赖旧缓存；不会发布包、Pages 或 Release。
见[验证流程](validation.zh-CN.md)。

零跳过 CPU 覆盖：

```bash
uv sync --frozen --all-extras --group dev --group docs --group full-test --python 3.11
REQUIRE_NO_SKIPS=1 bash scripts/ci.sh
.venv/bin/mkdocs build --strict
.venv/bin/python scripts/check_distribution.py
```

测试组增加 HDF5 回放和 CPU tensor 存储。协议 extra 连接本地测试对端，不评估真实策略质量。
catalog／bundle 在临时副本运行契约样例，历史报告保持原样。见[新机器指南](new-machine.zh-CN.md)。

源码包包含配置、小型 catalog、脚本、文档、测试与 Chemistry 代码；wheel 包含包资源与离线模块。
改打包后分别验证；源码包解压后没有 `.git` 也必须能测试。提交 PR 前检查新文件中是否有
密钥、本机绝对路径、权重、数据或第三方限制。

## 架构规则

依赖方向：CLI／配置组合 → Runtime → Pipeline → Agent 契约／Environment 契约。
Agent Core → Planner／Verifier／Memory／SkillBackend／LLMBackend 契约。具体 benchmark
环境依赖 Environment 契约及各自可选 SDK；benchmark 评测器依赖 Runtime／Pipeline／Agent
与具体适配器。Core 不得 import ROS2、模拟器、评测或模型 SDK 实现；可选 SDK 在使用点导入。

| 模块 | 职责 |
| --- | --- |
| `agent_core/agents` | `BaseAgent` 管理组件和客户端生命周期。Pipeline 编排每一步中 Agent 调用和环境执行的顺序。`DefaultAgent` 按需调用已配置的 Planner、技能后端、Verifier 和 Memory。`SelfEvolvingAgent` 增加证据处理和任务图模块。 |
| `agent_core/planners` | 选择任务／技能／子任务，可选使用 LLM 与图。Planner 不能宣告 benchmark 成功。 |
| `backends/skills` | 生成开放的动作 payload，不执行动作。 |
| `environments` | `reset(task)`、`execute(action, execute_steps)`、`close()`。适配器在使用点校验 payload 并提供权威反馈。 |
| `agent_core/verifiers` | 解释动作、环境与视觉证据。 |
| `pipelines` | 调用组件并维护显式、确定性的转换状态，包括执行、尝试、预算、恢复与图状态。 |
| `runtimes` | 会话创建、限制、调度、trace、错误与清理；不包含规划策略。 |
| `observability` | 可选紧凑 trace、FFmpeg 视频与产物清单；记录器错误不会替代回合结果。 |
| `evals/benchmarks` | 任务枚举与汇总，独立于 core。 |

契约与数据边界：

- Payload 是普通 dict、字符串、数组或自定义对象，在使用点校验 key、shape、dtype、单位或协议。
  没有通用 Action 类或全局 verifier decision 枚举。开放 payload 不等于静默容错，失败必须显式返回或抛出。
- 每次动作后接收环境反馈并进入验证。benchmark 提供真实成功信号时优先采用，模型不能自行宣告成功。
  重试、重新规划、步数上限、超时与无效动作上限均可配置并写入 trace，每种退出路径都有明确终止原因。
- Runtime state 是可修改的普通 dict，只保证 `task`、`observation`、`step`。JSONL 只保存可序列化字段，
  数组、tensor 和图像保存摘要、独立产物或引用。
- Memory 保存事实与事件并提供显式上下文，不得暗中改变 planner 决策。
- Agent YAML 组合组件；Run YAML 选择 Agent、Pipeline、Runtime、Environment 与任务／评测器。
  组件通过显式 `class_path`／`init_args` 加载；稳定 backend 名称使用小型 registry，并保留
  `class_path` fallback。不引入自动发现、插件管理器或依赖注入框架。
- 凭据只从环境变量读取，不写入 YAML，不进入日志。benchmark 输出记录可复现配置与框架版本。
- 大型 SDK、ROS2、模拟器与模型运行时放在可选依赖组，依赖用 `uv`、`pyproject.toml`、`uv.lock` 管理。
  远程模型与策略服务由用户管理，框架只负责健康检查、客户端请求、重连与关闭客户端连接。

实现风格：用满足需求的最小改动；一次性逻辑保持内联；没有第二个具体用途时不新增 wrapper、
factory、manager 或 base class；修复 bug 时补充回归测试。契约与纯逻辑需要单元测试；
Pipeline 覆盖成功、执行失败、重试、超限与异常终止。需要付费 API 或完整模拟器的测试不进入默认测试集。

## 开发探针

`scripts/study/` 中的开发探针需要各自 SDK，不属于快速开始。
G0 使用 `LUBAN_SIM_PYTHON`（默认当前解释器）、同目录探针和
`LUBAN_PROBE_OUTPUT`（默认 `runs/g0`）。RoboCasa 使用 `LUBAN_ROBOCASA_ROOT`。
这些脚本可能启动多个 GPU 进程。XR-1 worker 要求 `XR1_PYTHON`、`XR1_MODEL_PATH`；
SAM3 要求 `SAM3_PYTHON`、`SAM3_CHECKPOINT`，还可设置 `LUBAN_PYTHON`、`SAM3_INPUT_IMAGE`。

历史 JSON 证据中的路径前缀写作 `<HISTORICAL_PROJECT_ROOT>`，该标记只用于诊断引用，
不是配置加载器读取的变量。catalog evidence index 标识随包夹具。
可选密钥文件启动器读取 `LUBAN_API_KEY_FILE`，默认用户 `.config/luban/api_key`；
普通 CLI 直接读取环境凭据。
