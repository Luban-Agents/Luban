[English](SECURITY.md) · [简体中文](SECURITY.zh-CN.md)

# Security

Keep service credentials in environment variables, never YAML or Git. Treat
`class_path` YAML as trusted executable configuration. Policy RPC and dashboards
default to loopback; remote deployment requires your own network/access controls.

To report a vulnerability, use GitHub's private vulnerability reporting
(**Security → Report a vulnerability**) on this repository. Do not open a public
issue for security problems, and never post real credentials or run evidence that
contains secrets. Dependency/security checks are version- and database-specific,
not a guarantee of absence of vulnerabilities; see the [verification workflow](validation.md).
