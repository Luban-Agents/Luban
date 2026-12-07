[English](provenance.md) · [简体中文](provenance.zh-CN.md)

# 分发边界

Luban（六通智能体）由 Luban 团队开发，以 Apache-2.0 许可发布。安装命名空间为 `luban`；
原子技能契约包为 `omni_atomic_skills`，原子技能执行后端与评测器位于
[`benchmarks/atomic-skill-evaluator`](https://github.com/Luban-Agents/Luban/tree/main/benchmarks/atomic-skill-evaluator)。

包含：框架与原子技能源码、Chemistry 协议与 worker、RoboSynChallenge 适配器／策略后端／评测器、
测试、脚本、配置模板、小型 JSON／JSONL catalog 与知识示例、用户／开发文档。
知识模板是示例，不是对应研究或跨本体迁移的新增实证。

不纳入 Git／源码分发包：SpatialLM 源码、机器人／导航厂商工作区及 CAD、模型权重、
数据集与仿真资产、运行输出和凭据。这些资源按[安装说明](installation.zh-CN.md)单独获取。

第三方 SDK 作为外部依赖获取，不隐式导入父目录。
来源清单见 [SOURCES.toml](reference/SOURCES.toml)。
OpenPI 使用固定归档可选依赖。EmbodiedBench 未发布许可证，因此不复制其源码，也不再推荐旧依赖 preset。
完整条件见[第三方声明](https://github.com/Luban-Agents/Luban/blob/main/THIRD_PARTY_NOTICES.md)。
