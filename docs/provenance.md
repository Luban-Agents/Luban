[English](provenance.md) · [简体中文](provenance.zh-CN.md)

# Distribution boundary

Luban is developed by the Luban team and released under Apache-2.0. The
installable namespace is `luban`; the atomic-skill contract package is
`omni_atomic_skills`, and the atomic-skill execution backends and evaluator are in
[`benchmarks/atomic-skill-evaluator`](https://github.com/Luban-Agents/Luban/tree/main/benchmarks/atomic-skill-evaluator).

Included: framework and atomic-skill source, the Chemistry protocol/worker source,
the RoboSynChallenge adapter, policy backend and evaluator, tests, scripts,
configuration templates, small JSON/JSONL catalogs and knowledge examples, and
user/developer documentation. Knowledge templates are examples, not new empirical
validation of the cited research or cross-robot transfer.

Not included in Git or source distributions: SpatialLM sources, robot/navigation
vendor workspaces and CAD, model/checkpoint files, datasets and simulator assets,
generated runs and credentials. Install these separately following
[installation](installation.md).

Third-party SDKs are external dependencies, not implicit parent-directory imports.
The source reference manifest is [SOURCES.toml](reference/SOURCES.toml).
OpenPI's exact archive is an optional dependency. EmbodiedBench publishes no
license, so its source is not copied here and the legacy dependency preset is not
advertised as supported. See [THIRD_PARTY_NOTICES.md](https://github.com/Luban-Agents/Luban/blob/main/THIRD_PARTY_NOTICES.md).
