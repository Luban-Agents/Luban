[English](SECURITY.md) · [简体中文](SECURITY.zh-CN.md)

# 安全说明

服务凭据放在环境变量中，不写入 YAML 或 Git。`class_path` YAML 能加载 Python 类，
按可信可执行配置处理。策略 RPC 和 Dashboard 默认 loopback；远程部署自行配置网络与访问控制。

报告漏洞请使用本仓库 GitHub 的私密漏洞报告功能（**Security → Report a vulnerability**），
不要在公开 issue 中讨论安全问题，也不要贴出真实凭据或含密钥的运行记录。
依赖／安全检查取决于版本和漏洞数据库，不保证不存在漏洞；见[验证流程](validation.zh-CN.md)。
