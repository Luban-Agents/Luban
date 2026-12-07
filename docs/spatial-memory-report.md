[English](spatial-memory-report.md) · [简体中文](spatial-memory-report.zh-CN.md)

# Spatial reconstruction and memory

## Scene parsing

SpatialLM converts an input point cloud into a structured scene. It retains the categories, locations and orientations of walls, openings and objects, and associates door and window openings with their walls.

![Top-view scene parsing](assets/spatial-scene-topview.png)

## Spatial memory

With `global_scene_ply` configured, [SpatialMemory](https://github.com/Luban-Agents/Luban/blob/main/src/luban/agent_core/memories/spatial.py) parses the scene at initialization and retains it across resets. The `recall` interface returns spatial context for the Planner. Online mode clears its fused map on reset. Upstream poses and the external SpatialLM dependency must be configured for execution.
