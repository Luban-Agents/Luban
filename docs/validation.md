[English](validation.md) · [简体中文](validation.zh-CN.md)

# Verification workflow

## Software and integration checks

The [CI workflow](https://github.com/Luban-Agents/Luban/blob/main/.github/workflows/ci.yml) checks installation, lint and type checks, CPU tests, catalog loading, Markdown links and documentation builds. Use the CPU examples to check the package from a fresh environment. Optional protocol tests use local peers for OpenPI and Chemistry. See [GitHub Actions](https://github.com/Luban-Agents/Luban/actions) for workflow status and [development](development.md) for local commands.

## Simulation examples

The [RoboCasa guide](episodes.md) describes the native `CloseBlenderLid` example. XR-1 provides actions, and `EnvironmentVerifier` reads the simulator's success signal. The [task-graph example](advanced-episode.md) uses an existing catalog binding for `ScrubCuttingBoard` and GLM image and JSON calls for planning and verification.

The [chemistry guide](chemistry.md) explains the titration setup, including the RGB crop passed to the model and the native success condition. The [RoboSynChallenge guide](robosynchallenge.md) documents policy selection, controller execution and how to read the environment's feedback. See the [evaluation guide](reported-results.md) for run instructions across environments.
