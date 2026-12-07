<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/luban-wordmark-dark.svg">
    <img src="docs/assets/luban-wordmark.svg" width="540" alt="Luban — embodied agents, closed loop">
  </picture>
  <p><a href="README.md">English</a> · <a href="docs/overview.zh-CN.md">简体中文</a></p>
  <p><strong>An embodied-agent framework across tasks, environments and robot embodiments</strong></p>
  <p><picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/luban-pillars-dark.svg">
    <img src="docs/assets/luban-pillars.svg" width="560" alt="Plan · Execute · Verify · Memory">
  </picture></p>
  <!-- project-links:start -->
  <p>
    <a href="https://liutong-luban-project.netlify.app/"><img src="docs/assets/badges/project-en.svg" width="107" height="32" alt="Project"></a>&nbsp;<a href="docs/project-page.md#arxiv"><img src="docs/assets/badges/arxiv.svg" width="93" height="32" alt="arXiv"></a>
    <a href="docs/atomic-skills.md"><img src="docs/assets/badges/skills-en.svg" width="95" height="32" alt="Skills"></a>&nbsp;<a href="docs/README.md"><img src="docs/assets/badges/docs-en.svg" width="89" height="32" alt="Docs"></a>
  </p>
  <!-- project-links:end -->
</div>

## Abstract

Luban connects planning, atomic-skill execution, independent verification, memory and experience updates through a task graph. Instructions, multiview observations and available skills define each node's goal, dependencies and completion criteria. Policies produce actions, and a verifier checks subsequent observations and environment feedback. Retries, replanning within a node and selective branch revision preserve progress after local failures. Multiscale memory retains observations, spatial relations and completed-node facts. The evolution module can screen candidate experience using supplied paired evaluation records. Luban retrieves applicable experience by task, skill and embodiment conditions, supporting kitchen, tabletop, dual-arm, laboratory and navigation tasks.

## Main capabilities

| Capability | Role |
| --- | --- |
| Agent assembly | Compose Planner, Policy, Verifier and Memory for the robot, sensors, environment and available skills. |
| Task graphs and node planning | Generate dependencies and completion criteria, then select node instructions from current observations and memory. |
| Atomic-skill calls | Organize reusable operations through parameters, capability requirements, preconditions, budgets and execution feedback. |
| Verification and recovery | Check post-action conditions and recover through retries, node replanning or revision of the blocked branch. |
| Node and spatial memory | Preserve verified progress and expose entities, locations and spatial relations to subsequent planning. |
| Experience evolution | Extract candidates, screen them using supplied paired evaluation records, retrieve applicable experience and update it from execution feedback. |
| Multi-environment evaluation | Connect RoboCasa365, RoboTwin, LIBERO, RoboSynChallenge and Chemistry environment and policy interfaces. |

## Atomic skills

The Planner selects and parameterizes operations from 64 atomic skills. Each skill has defined inputs and execution bounds. The Verifier checks completion against observations and environment state.

[View the 64 atomic skills](docs/atomic-skills.md)

## Demos across tasks, environments and embodiments

Click a preview to watch the full recording. [More physical and simulated demonstrations](docs/demo-gallery.md).

<table>
<tr><td width="50%" valign="top"><strong>M20 indoor navigation</strong><br><br><a href="docs/assets/demos/m20-indoor-en.mp4"><img src="docs/assets/demos/m20-indoor.gif" width="400" alt="M20 indoor navigation"></a><br>Physical robot trajectory replay with exploration, memory and goal arrival.<br><a href="docs/assets/demos/m20-indoor-en.mp4">Watch full video</a></td><td width="50%" valign="top"><strong>M20 outdoor navigation</strong><br><br><a href="docs/assets/demos/m20-outdoor-en.mp4"><img src="docs/assets/demos/m20-outdoor.gif" width="400" alt="M20 outdoor navigation"></a><br>Physical robot trajectory replay with path following and scene observations.<br><a href="docs/assets/demos/m20-outdoor-en.mp4">Watch full video</a></td></tr>
<tr><td width="50%" valign="top"><strong>RoboTwin dual-arm handover</strong><br><br><a href="docs/assets/demos/robotwin_handover_mic.mp4"><img src="docs/assets/demos/robotwin_handover_mic.gif" width="400" alt="RoboTwin dual-arm handover"></a><br>Dual-arm simulation: establish the receiving grasp before release.<br><a href="docs/assets/demos/robotwin_handover_mic.mp4">Watch full video</a></td><td width="50%" valign="top"><strong>Chemistry titration simulation</strong><br><br><a href="docs/assets/demos/chemistry-titration.mp4"><img src="docs/assets/demos/chemistry-titration.gif" width="400" alt="Chemistry titration simulation"></a><br>Scripted Isaac Sim workflow: pick, pour, inspect color and return.<br><a href="docs/assets/demos/chemistry-titration.mp4">Watch full video</a></td></tr>
</table>

## Node-level experience reuse

In the paired StirVegetables demonstration, the Planner retrieves experience for the node that places broccoli in the pot and uses it to select the next action. [Watch the comparison](docs/assets/demos/self-evolution-comparison.mp4)

## Architecture

[![Luban architecture](docs/assets/luban-framework.svg)](docs/assets/luban-framework.svg)

## Install and run on CPU

Prerequisites: Python **3.11** and [uv](https://docs.astral.sh/uv/getting-started/installation/).
The tested host is Ubuntu 22.04.5.

```bash
git clone https://github.com/Luban-Agents/Luban.git
cd Luban
uv sync --frozen --no-dev --python 3.11
uv run --frozen --no-dev python -m luban.examples.offline
uv run --frozen --no-dev luban run --config configs/runs/offline.yaml
```

The commands write local logs under
`runs/offline_demo/<session_id>/` and `runs/offline_config/<session_id>/`.
This checks installation and software flow using a mock counter.

For Conda or pip installation, distribution packages and external resources,
follow [installation](docs/installation.md). The checked-in lock is maintained
from project requirements.

## Verify on a new machine

The full CPU check includes optional clients, Dashboard, HDF5 replay and CPU tensor
storage. It needs FFmpeg/ffprobe for video checks, but no GPU or API credentials.
Torch is confined to the optional `full-test` group and uses CPU wheels on Linux/Windows.

```bash
uv sync --frozen --all-extras --group dev --group docs --group full-test --python 3.11
REQUIRE_NO_SKIPS=1 bash scripts/ci.sh
.venv/bin/mkdocs build --strict
.venv/bin/python scripts/check_distribution.py
```

[New-machine instructions](docs/new-machine.md) cover
prerequisites, expected outputs and the difference between software checks and a
real simulation. The [CI workflow](.github/workflows/ci.yml) uses a fresh Ubuntu
runner, read-only repository permissions and no service credentials.

## GPU simulation and policy inference

First prepare the simulator, licensed assets and independent policy service in
[installation](docs/installation.md), then use the complete
[episode guide](docs/episodes.md). With `SIM_PYTHON` and
`LUBAN_ROBOCASA_ROOT` set to your installation:

```bash
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl
export CUDA_VISIBLE_DEVICES=0 MUJOCO_EGL_DEVICE_ID=0
"$SIM_PYTHON" -m luban health --agent-config configs/agents/xr1_simple.yaml
"$SIM_PYTHON" -m luban run --config configs/runs/robocasa_simple.yaml
```

The service listens on `127.0.0.1:18400` in `planner_subtask` / `episode_step`
mode. The example fixes `CloseBlenderLid`, target split, index 0, seed 7,
600 environment steps, 38 chunks and a 600-second runtime budget. A deterministic
planner selects the native instruction; XR-1 produces real actions. This example
does not use an LLM planner.

Inspect `result.json` after running the example for the task status and termination reason.

See the optional [multimodal task-graph episode](docs/advanced-episode.md) for the
existing integrated ScrubCuttingBoard catalog and a bounded model-driven entry.

## Configure and inspect

| Location | Purpose |
| --- | --- |
| [`configs/agents/`](configs/agents) | Agent components, backend and memory |
| [`configs/runs/`](configs/runs) | Environment, task, pipeline, budgets and recorder |
| [`catalogs/`](catalogs) | Atomic-skill contracts and runnable examples |
| `runs/<experiment>/<session_id>/` | New results, traces and optional video; ignored by Git |

YAML uses `class_path` / `init_args` matching actual constructors. `${NAME}` and
`${NAME:-default}` expand during loading. `.env` is not loaded automatically;
export variables explicitly. The HTTP backend reads `OPENAI_API_KEY` from the
environment. [Configuration](docs/configuration.md) lists defaults and path rules;
[models and policies](docs/models.md) explains observations, action schemas and
the optional live-model counter example.

## Documentation

[Quickstart](docs/quickstart.md) · [Documentation](docs/README.md)

## License

Luban is released under the [Apache License 2.0](LICENSE).
