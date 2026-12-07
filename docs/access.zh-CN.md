[English](access.md) · [简体中文](access.zh-CN.md)

# 获取源码与编辑

仓库为 [`Luban-Agents/Luban`](https://github.com/Luban-Agents/Luban)，公开可见，clone 无需 GitHub 账号或 token。

```bash
git clone https://github.com/Luban-Agents/Luban.git
cd Luban
uv sync --frozen --no-dev --python 3.11
uv run --frozen --no-dev python -m luban.examples.offline
```

| 修改目标 | 入口 |
| --- | --- |
| 英文／中文首页 | [README](https://github.com/Luban-Agents/Luban/blob/main/README.md)／[中文首页](overview.zh-CN.md) |
| 首次运行 | [快速开始](quickstart.zh-CN.md) |
| task、seed、预算与输出 | `configs/runs/robocasa_simple.yaml` |
| XR-1 服务与组件 | `configs/agents/xr1_simple.yaml` |
| 多模态任务图 | `configs/agents/xr1_graph_simple.yaml` |
| 命令处理 | `src/luban/cli.py` |
| 原子技能后端与评测器 | `benchmarks/atomic-skill-evaluator/` |

参与贡献请 fork 仓库、新建分支并提交 Pull Request，见[贡献指南](CONTRIBUTING.zh-CN.md)。
修改契约前阅读[开发指南](development.zh-CN.md)。模型凭据使用环境变量，见[配置](configuration.zh-CN.md)；
不要把 token 写入 URL、YAML 或文档。
