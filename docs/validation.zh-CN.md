[English](validation.md) · [简体中文](validation.zh-CN.md)

# 验证流程

## 软件与接口检查

[持续集成工作流](https://github.com/Luban-Agents/Luban/blob/main/.github/workflows/ci.yml)覆盖安装、代码规范与类型检查、CPU 测试、目录加载、Markdown 链接和文档构建。在独立环境中运行 CPU 示例可以检查安装后的包。OpenPI 和化学模块的可选协议测试连接本地测试服务。具体状态见 [GitHub Actions](https://github.com/Luban-Agents/Luban/actions)，本地命令见[开发与测试](development.zh-CN.md)。

## 仿真示例

[RoboCasa 回合指南](episodes.zh-CN.md)介绍原生任务 `CloseBlenderLid`，由 XR-1 生成动作，`EnvironmentVerifier` 读取仿真环境的成功信号。[任务图示例](advanced-episode.zh-CN.md)使用技能目录里已有的 `ScrubCuttingBoard` 任务绑定，并调用 GLM 的图像与 JSON 接口进行规划和验证。

[化学实验指南](chemistry.zh-CN.md)介绍滴定任务的模型图像输入和环境成功条件。[RoboSynChallenge 指南](robosynchallenge.zh-CN.md)说明如何选择策略、执行控制器以及读取环境反馈。其他环境的运行入口见[评测说明](reported-results.zh-CN.md)。
