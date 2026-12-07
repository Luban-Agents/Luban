[English](spatial-memory-report.md) · [简体中文](spatial-memory-report.zh-CN.md)

# 空间重建与空间记忆

## 场景解析

SpatialLM 将输入点云解析为结构化场景，记录墙体、门窗和物体的类别、位置与朝向，并关联开口与其所在墙体。

![场景俯视解析](assets/spatial-scene-topview.png)

## 空间记忆

配置 `global_scene_ply` 后，[SpatialMemory](https://github.com/Luban-Agents/Luban/blob/main/src/luban/agent_core/memories/spatial.py) 在初始化时解析并保留场景。重置时还原缓存，`recall` 返回供 Planner 使用的空间上下文。在线模式则在重置时清空融合地图。运行前需要配置上游位姿和 SpatialLM 依赖。
