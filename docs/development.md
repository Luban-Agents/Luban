[English](development.md) · [简体中文](development.zh-CN.md)

# Development and tests

Read the architecture rules below before changing contracts. Source lives in
`src/luban` and the standalone atomic-skill contract package
`src/omni_atomic_skills`; the atomic-skill execution backends and evaluator are
under [`benchmarks/atomic-skill-evaluator`](https://github.com/Luban-Agents/Luban/tree/main/benchmarks/atomic-skill-evaluator).

```bash
uv sync --frozen --group dev --python 3.11
.venv/bin/python -m ruff check src tests scripts
.venv/bin/python -m ruff format --check src tests
.venv/bin/python -m mypy
.venv/bin/python -m pytest
.venv/bin/python scripts/validate_configs.py
uv build
```

`bash scripts/ci.sh` runs the same core checks and builds distributions. The default
tests avoid paid APIs, hardware and simulator asset downloads. A few optional
protocol tests skip when their SDK is absent; install the selected extra to run
them. Keep costly integration checks outside default tests.

Release regressions cover escaped diagnostic credentials, explicit YAML
defaults/path ownership, contended lifecycle updates, finite latent sequences and
archive provenance. Run `pytest tests/release` for them. Use small focused tests
for actual behavior fixes, not tests mirroring formatting.

`.github/workflows/ci.yml` pins its upstream Actions by commit and uses read-only
contents permissions. It installs core first, then all optional clients and the
`full-test` group on a fresh Ubuntu runner without restoring a dependency cache.
It does not publish packages, Pages or Releases. See [validation](validation.md).

For zero-skip CPU coverage:

```bash
uv sync --frozen --all-extras --group dev --group docs --group full-test --python 3.11
REQUIRE_NO_SKIPS=1 bash scripts/ci.sh
.venv/bin/mkdocs build --strict
.venv/bin/python scripts/check_distribution.py
```

The test-only group adds HDF5 replay and CPU tensor storage dependencies. The
separate protocol extras exercise local test peers, not real policy quality.
Catalog and bundle validators replay their contract examples in a temporary copy,
leaving historical reports unchanged. See [new-machine instructions](new-machine.md).

Source archives include configs, small catalogs, scripts, docs, tests and the
chemistry code. The wheel includes package resources and the offline module.
Verify both after a packaging change; tests must also work after extracting a
source archive with no `.git` directory. Before opening a pull request, review
newly tracked files for secrets, absolute machine paths, weights, data and
third-party restrictions.

## Architecture rules

Dependency direction: CLI/config composition → Runtime → Pipeline → Agent
contracts / Environment contract. Agent Core → Planner / Verifier / Memory /
SkillBackend / LLMBackend contracts. Concrete benchmark environments depend on the
Environment contract and their optional SDKs; benchmark evaluators depend on
Runtime/Pipeline/Agent and concrete adapters. Core must not import ROS2, simulator,
evaluation or model SDK implementations; optional SDK imports stay at use sites.

| Module | Responsibility |
| --- | --- |
| `agent_core/agents` | `BaseAgent` manages components and the client lifecycle. The Pipeline coordinates when to call the Agent and when to execute actions in the environment. `DefaultAgent` calls the configured Planner, skill backend, Verifier and Memory as needed. `SelfEvolvingAgent` adds evidence handling and task-graph modules. |
| `agent_core/planners` | Select task/skill/subtask, optionally with an LLM and graphs. Planners never declare benchmark success. |
| `backends/skills` | Generate open action payloads; never execute them. |
| `environments` | `reset(task)`, `execute(action, execute_steps)`, `close()`. Adapters validate payloads at the use site and provide authoritative feedback. |
| `agent_core/verifiers` | Interpret action, environment and visual evidence. |
| `pipelines` | Call components and keep explicit deterministic transition state, including executions, attempts, budgets, recovery and graph state. |
| `runtimes` | Session creation, limits, scheduling, trace, errors and cleanup; no planning policy. |
| `observability` | Optional compact trace, FFmpeg video and artifact manifest; recorder errors never replace the episode outcome. |
| `evals/benchmarks` | Task enumeration and aggregation, independent of core. |

Contracts and data boundaries:

- Payloads are ordinary dictionaries, strings, arrays or custom objects, validated
  where they are used (key, shape, dtype, unit, protocol). There is no universal
  Action class or global verifier decision enum. Open payloads do not mean silent
  fallback: failures are returned or raised explicitly.
- Every action is followed by environment feedback and verification. A real
  benchmark success signal takes precedence over model claims. Retries, replanning,
  step limits, timeouts and invalid-action limits are configurable and traced, and
  every exit path records an explicit termination reason.
- Runtime state is a plain mutable dictionary guaranteeing `task`, `observation`
  and `step`. JSONL stores only serializable fields; arrays, tensors and images are
  stored as summaries, separate artifacts or references.
- Memory stores facts and events and contributes explicit context; it must not
  silently change planner decisions.
- Agent YAML composes components; run YAML selects agent, Pipeline, Runtime,
  Environment and task/evaluator. Components load through explicit `class_path` /
  `init_args`; stable backend names use a small registry with `class_path` fallback.
  No auto-discovery, plugin manager or dependency-injection framework.
- Credentials come from environment variables, never YAML, and never enter logs.
  Benchmark output records reproducible configuration and framework version.
- Large SDKs, ROS2, simulators and model runtimes live in optional dependency
  groups. Dependencies are managed with `uv`, `pyproject.toml` and `uv.lock`.
  Remote model and policy servers are user-managed; the framework only performs
  health checks, client requests, reconnection and client shutdown.

Implementation style: prefer the smallest change that meets the requirement; keep
one-off logic inline; avoid wrappers, factories, managers or base classes without a
concrete second use; add a regression test with each bug fix. Contracts and pure
logic need unit tests; Pipelines cover success, execution failure, retry, limit and
exception termination. Tests requiring paid APIs or full simulators stay outside
the default suite.

## Developer probes

`scripts/study/` contains developer probes that require their own SDKs and are
not part of the quickstart. G0 drivers use `LUBAN_SIM_PYTHON` (default: the calling
interpreter), the bundled sibling probe script and `LUBAN_PROBE_OUTPUT` (default:
`runs/g0`). RoboCasa roots use `LUBAN_ROBOCASA_ROOT`. They can launch multiple GPU
processes. XR-1 worker startup requires `XR1_PYTHON` and `XR1_MODEL_PATH`; SAM3
startup requires `SAM3_PYTHON` and `SAM3_CHECKPOINT`, with optional `LUBAN_PYTHON`
and `SAM3_INPUT_IMAGE` overrides.

Path prefixes in historical JSON evidence are written as `<HISTORICAL_PROJECT_ROOT>`;
this marker is a diagnostic reference, not a variable consumed by configuration
loading. The catalog's evidence index identifies bundled fixtures. The optional
key-file launcher reads `LUBAN_API_KEY_FILE`, defaulting to the calling user's
`.config/luban/api_key`; the normal CLI reads environment credentials directly.
