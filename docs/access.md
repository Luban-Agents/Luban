[English](access.md) · [简体中文](access.zh-CN.md)

# Getting the source and editing

The repository is [`Luban-Agents/Luban`](https://github.com/Luban-Agents/Luban) and
is public; cloning needs no GitHub account or token.

```bash
git clone https://github.com/Luban-Agents/Luban.git
cd Luban
uv sync --frozen --no-dev --python 3.11
uv run --frozen --no-dev python -m luban.examples.offline
```

| Edit goal | Entry |
| --- | --- |
| English / Chinese homepage | [README](https://github.com/Luban-Agents/Luban/blob/main/README.md) / [中文首页](overview.zh-CN.md) |
| First run | [Quickstart](quickstart.md) |
| Task, seed, budgets and output | `configs/runs/robocasa_simple.yaml` |
| XR-1 endpoint and components | `configs/agents/xr1_simple.yaml` |
| Multimodal graph | `configs/agents/xr1_graph_simple.yaml` |
| Command handling | `src/luban/cli.py` |
| Atomic-skill backends and evaluator | `benchmarks/atomic-skill-evaluator/` |

To contribute, fork the repository, create a branch and open a pull request; see
[CONTRIBUTING](CONTRIBUTING.md). Read [development](development.md) before
changing contracts. Put model credentials in environment variables as described in
[configuration](configuration.md); never put a token in a URL, YAML or documentation.
