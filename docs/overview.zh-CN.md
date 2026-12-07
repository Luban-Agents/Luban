<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/liutong-wordmark-dark.svg">
    <img src="assets/liutong-wordmark.svg" width="540" alt="六通智能体，具身任务闭环执行">
  </picture>
  <p><a href="https://github.com/Luban-Agents/Luban/blob/main/README.md">English</a> · <a href="overview.zh-CN.md">简体中文</a></p>
  <p><strong>跨任务、跨环境、跨本体的具身智能体框架</strong></p>
  <p><picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/luban-pillars-dark.svg">
    <img src="assets/luban-pillars.svg" width="560" alt="Plan · Execute · Verify · Memory">
  </picture></p>
  <!-- project-links:start -->
  <p>
    <a href="https://liutong-luban-project.netlify.app/"><img src="https://raw.githubusercontent.com/Luban-Agents/Luban/refs/heads/main/docs/assets/badges/project-zh.svg" width="99" height="32" alt="项目页"></a>&nbsp;<a href="https://github.com/Luban-Agents/Luban/blob/main/docs/project-page.zh-CN.md#arxiv"><img src="https://raw.githubusercontent.com/Luban-Agents/Luban/refs/heads/main/docs/assets/badges/arxiv.svg" width="93" height="32" alt="arXiv"></a>
    <a href="https://github.com/Luban-Agents/Luban/blob/main/docs/atomic-skills.zh-CN.md"><img src="https://raw.githubusercontent.com/Luban-Agents/Luban/refs/heads/main/docs/assets/badges/skills-zh.svg" width="114" height="32" alt="原子技能"></a>&nbsp;<a href="https://github.com/Luban-Agents/Luban/blob/main/docs/README.zh-CN.md"><img src="https://raw.githubusercontent.com/Luban-Agents/Luban/refs/heads/main/docs/assets/badges/docs-zh.svg" width="114" height="32" alt="使用指南"></a>
  </p>
  <!-- project-links:end -->
</div>

## 摘要

六通智能体（Luban）以任务图连接规划、原子技能执行、独立验证、记忆与自进化。系统依据任务指令、多视图观测和可用技能，为每个节点定义目标、依赖与完成条件，再由动作策略执行、验证器核对环境反馈。遇到局部失败时，通过重试、节点内重规划或分支修订接续已有进展。多尺度记忆保留观测、空间关系和节点完成事实。自进化模块可根据提供的配对评测记录审核候选经验。框架按任务、技能与本体能力检索适用经验，支撑厨房、桌面、双臂、实验室和导航任务。

## 主要能力

| 能力 | 作用 |
| --- | --- |
| 智能体装配 | 依据机器人、传感器、环境和可用技能组合 Planner、Policy、Verifier 与 Memory。 |
| 任务图与节点规划 | 从目标生成带依赖和完成判据的任务图，结合当前观测与记忆选择节点指令。 |
| 原子技能调用 | 以参数、能力要求、前置条件、预算和执行反馈组织技能，按任务组合与复用。 |
| 独立验证与恢复 | 动作后检查完成条件，按失败范围执行重试、节点内重规划或受阻分支修订。 |
| 节点与空间记忆 | 跨节点保留已验证进度，将场景实体、位置和空间关系提供给后续规划。 |
| 经验自进化 | 从执行中提取候选经验，根据提供的配对评测记录判断是否达到审核门槛，检索适用经验并根据执行反馈更新。 |
| 多环境评测 | 连接 RoboCasa365、RoboTwin、LIBERO、RoboSynChallenge 与 Chemistry 等环境和策略接口。 |

## 原子技能

Planner 从 64 项原子技能中选择可用操作并设置参数。每项技能都有明确的输入和执行边界，Verifier 根据观测和环境状态判断它是否完成。

[查看 64 项原子技能清单](atomic-skills.zh-CN.md)

## 跨任务、跨环境、跨本体演示

点击预览可打开完整录像。[更多真机与仿真演示](demo-gallery.zh-CN.md)。

<table>
<tr><td width="50%" valign="top"><strong>M20 室内导航</strong><br><br><a href="assets/demos/m20-indoor-zh.mp4"><img src="assets/demos/m20-indoor.gif" width="400" alt="M20 室内导航"></a><br>真机轨迹可视化回放，展示探索、记忆与目标到达。<br><a href="assets/demos/m20-indoor-zh.mp4">观看完整视频</a></td><td width="50%" valign="top"><strong>M20 室外导航</strong><br><br><a href="assets/demos/m20-outdoor-zh.mp4"><img src="assets/demos/m20-outdoor.gif" width="400" alt="M20 室外导航"></a><br>真机轨迹可视化回放，展示沿路行进与场景观察。<br><a href="assets/demos/m20-outdoor-zh.mp4">观看完整视频</a></td></tr>
<tr><td width="50%" valign="top"><strong>RoboTwin 双臂交接</strong><br><br><a href="assets/demos/robotwin_handover_mic.mp4"><img src="assets/demos/robotwin_handover_mic.gif" width="400" alt="RoboTwin 双臂交接"></a><br>双臂仿真，先建立接握，再释放供给侧夹爪。<br><a href="assets/demos/robotwin_handover_mic.mp4">观看完整视频</a></td><td width="50%" valign="top"><strong>化学滴定仿真</strong><br><br><a href="assets/demos/chemistry-titration.mp4"><img src="assets/demos/chemistry-titration.gif" width="400" alt="化学滴定仿真"></a><br>Isaac Sim 预设流程，取瓶、倾倒、观察显色并归位。<br><a href="assets/demos/chemistry-titration.mp4">观看完整视频</a></td></tr>
</table>

## 节点经验复用

在 StirVegetables 配对演示中，Planner 检索与西兰花入锅节点相关的经验，用于选择后续动作。[观看对比演示](assets/demos/self-evolution-comparison.mp4)

## 系统架构

[![六通智能体架构](assets/liutong-framework.svg)](assets/liutong-framework.svg)

## CPU 安装与首次运行

需要 Python **3.11** 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。
已验证 Ubuntu 22.04.5。

```bash
git clone https://github.com/Luban-Agents/Luban.git
cd Luban
uv sync --frozen --no-dev --python 3.11
uv run --frozen --no-dev python -m luban.examples.offline
uv run --frozen --no-dev luban run --config configs/runs/offline.yaml
```

两条命令分别将本地日志写入
`runs/offline_demo/<session_id>/` 与 `runs/offline_config/<session_id>/`。
这是 mock 计数环境，只验证安装与软件流程，不是模型或机器人评测。

其他安装方式、分发包和外部资源见[安装说明](installation.zh-CN.md)。锁文件根据
项目实际要求维护。

## 在新机器上完整验证

完整 CPU 检查包含可选客户端、Dashboard、HDF5 和 CPU tensor 存储。视频测试需要
FFmpeg/ffprobe，但不需要 GPU 或 API 凭据。Torch 仅在可选 `full-test` 组中，
Linux/Windows 使用 CPU wheel。

```bash
uv sync --frozen --all-extras --group dev --group docs --group full-test --python 3.11
REQUIRE_NO_SKIPS=1 bash scripts/ci.sh
.venv/bin/mkdocs build --strict
.venv/bin/python scripts/check_distribution.py
```

[新机器指南](new-machine.zh-CN.md)包含系统工具、预期输出，以及软件
检查与真实仿真的区别。[CI workflow](https://github.com/Luban-Agents/Luban/blob/main/.github/workflows/ci.yml)在全新 Ubuntu runner
上执行，只具有仓库读取权限，不使用模型密钥或外部服务。

## GPU 仿真与策略运行

先按[安装说明](installation.zh-CN.md)准备模拟器、授权资产和独立策略服务，再按
[回合指南](episodes.zh-CN.md)运行。将 `SIM_PYTHON` 和
`LUBAN_ROBOCASA_ROOT` 设置为你实际安装的位置：

```bash
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl
export CUDA_VISIBLE_DEVICES=0 MUJOCO_EGL_DEVICE_ID=0
"$SIM_PYTHON" -m luban health --agent-config configs/agents/xr1_simple.yaml
"$SIM_PYTHON" -m luban run --config configs/runs/robocasa_simple.yaml
```

策略服务使用 `127.0.0.1:18400`，配置为 `planner_subtask` / `episode_step` 模式。
示例固定 `CloseBlenderLid`、target split、index 0、seed 7，最多 600 个环境步、
38 个动作块、600 秒 Runtime 预算。确定性规划器选择原生任务指令，XR-1 产生真实
动作；这个示例不调用 LLM 规划器。

运行后查看 `result.json` 中的任务状态和终止原因。

已有组合任务目录中的 `ScrubCuttingBoard` 提供了可选的
[多模态任务图示例](advanced-episode.zh-CN.md)，说明任务图、模型接口与回合配置。

## 配置与输出

| 位置 | 用途 |
| --- | --- |
| [`configs/agents/`](https://github.com/Luban-Agents/Luban/tree/main/configs/agents) | 智能体组件、后端与记忆 |
| [`configs/runs/`](https://github.com/Luban-Agents/Luban/tree/main/configs/runs) | 环境、任务、Pipeline、预算与记录器 |
| [`catalogs/`](https://github.com/Luban-Agents/Luban/tree/main/catalogs) | 原子技能契约与配套示例 |
| `runs/<experiment>/<session_id>/` | 新结果、trace 和可选视频；Git 忽略此目录 |

YAML 的 `class_path` / `init_args` 对应真实构造函数。加载时支持 `${NAME}` 和
`${NAME:-default}` 展开。`.env` 不自动加载，需要显式 export；HTTP 后端从环境
读取 `OPENAI_API_KEY`。[配置说明](configuration.zh-CN.md)列出默认值和路径规则；
[模型与策略](models.zh-CN.md)说明观测、动作要求与可选真实模型计数示例。

## 文档导航

[快速开始](quickstart.zh-CN.md) · [完整文档](README.zh-CN.md)

## 开源许可证

六通智能体采用 [Apache-2.0 许可证](https://github.com/Luban-Agents/Luban/blob/main/LICENSE)。
