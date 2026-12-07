English · [简体中文](README.zh-CN.md)

# Atomic-skill evaluator

This directory provides the execution backends, skill catalogs, and commands for atomic-skill evaluation.

[64 atomic skills](../../docs/atomic-skills.md)

## Layout

| Path | Contents |
| --- | --- |
| `software/src/omni_atomic_skills` | Skill contracts, registry, composition, runtime and evolution engine |
| `software/src/atomic_skill_backends` | Simulator, perception and model-service backends for each skill |
| `software/src/atomic_skill_app` | Local workbench: catalog browser, program checker and trace replay |
| `software/catalogs/v2.1`–`v2.5` | Versioned skill catalogs; `v2.5` is the evaluated set |
| `software/scripts` | Per-suite runners, model services and the `evaluate_all.py` / evolution orchestration |
| `software/tests` | Unit tests (CPU only) |
| `evaluate.sh` | One command for the full 64 + 25 evaluation |
| `environment/` | `runtime_packages.json` (exact package versions) and the `local_paths.example.json` template |
| `calibration/` | Frozen depth calibration |

## Requirements

The complete evaluation keeps three Qwen3-VL-8B instances, SAM3 and a depth
model resident, so it needs two 48 GB-class NVIDIA GPUs. At startup each GPU must
have at least 40,000 MiB free, no other CUDA process and utilization below 10%.
Validated on Linux x86_64, Ubuntu 22.04, glibc 2.35 and NVIDIA driver 580 with EGL.
A single 20 GB or 24 GB GPU is outside the supported configuration. Simulation
concurrency defaults to 4 (`--workers 1`–`8`). The default three rounds check for
approximately 226 GB of free output space; 350 GB of free disk is recommended.

Model weights, simulator sources and assets are **not** distributed with this
repository. Obtain them from their publishers (about 34 GB in total) and accept
their terms; see [third-party materials](third_party/NOTICE.md).

## Prepare the environments

The evaluator drives three separate Python 3.11 environments. Exact versions used
for the recorded run are in [`environment/runtime_packages.json`](environment/runtime_packages.json).

| Key | Purpose | Main packages |
| --- | --- | --- |
| `sdk_python` | RoboCasa / robosuite manipulation suites | robocasa (commit `9a3a78680443734786c9784ab661413edb87067b`) with its assets, robosuite 1.5.2, MuJoCo 3.3.1, gymnasium, NumPy, Pillow |
| `native_python` | Native physics suites (hands, tools, ground robots, flight, gimbals) | NumPy 1.26.4, SciPy, Pillow, MuJoCo 3.3.1, PyBullet 3.2.7, PyFlyt 0.29.0 |
| `model_python` | Perception model services | PyTorch, transformers 4.57.1, SAM3, accelerate, FastAPI, uvicorn, timm |

Download the models:

| Key | Model |
| --- | --- |
| `qwen_checkpoint` | [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) (full precision, BF16 inference) |
| `sam3_checkpoint` | `sam3.pt` from [facebook/sam3](https://huggingface.co/facebook/sam3) (gated) |
| `depth_checkpoint` | [depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) |

Revisions and file digests of the recorded run are in
[`validation/20261028/model_provenance.json`](validation/20261028/model_provenance.json).
Then create your path file:

```bash
cp environment/local_paths.example.json environment/local_paths.json
# edit the six absolute paths
```

`evaluate.sh` checks that every path exists and that each environment imports its
required modules before any trial starts.

## Run

```bash
bash evaluate.sh                       # 3 rounds × 50 trials, 64 skills + 25 programs
bash evaluate.sh --rounds 1 --trials 1 # quick deployment check (not a formal result)
bash evaluate.sh --help
```

The entry point selects two idle GPUs, starts the model services for the run,
executes the suites and stops every process it started. Results go to a new
`evaluations/<timestamp>/` directory: `report.md`, `summary.json`, per-round
`attempts.jsonl`, `failures.jsonl` and `logs/`. Missing, failed or unverified
calls are never counted as successes. Formal acceptance requires at least 50
trials per item, each atomic skill strictly above 90% and each composition at
least 60%; a run that misses any threshold returns a non-zero status. Small-sample
runs return 0 when the pipeline completes but are marked
`formal_sample_size=false` in `summary.json`.

## Workbench and tests

```bash
cd software
uv venv --python 3.11 && uv pip install -e '.[backends]' pytest scipy
PYTHONPATH=src:scripts .venv/bin/python -m pytest -q
.venv/bin/atomic-skill-software --project . serve --port 18766
```

The unit tests run on CPU without simulators or models.

## Scope

The evaluation uses the v2.5 skill contracts in controlled simulation. P01, P02,
P04, P06 and P09 cover object detection, instance segmentation, scene depth,
attribute recognition (color, shape) and object state (open/closed). P01 has a
10-second call limit; other perception skills 4 seconds. Physical skills are timed
in backend-verified simulation time with wall time recorded separately. Native
compositions include repeated execution from fixed initial states. Results apply
to the declared preconditions; they are not physical-robot results.
