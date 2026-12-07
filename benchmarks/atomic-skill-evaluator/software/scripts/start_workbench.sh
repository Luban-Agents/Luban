#!/usr/bin/env bash
set -euo pipefail
atomic_project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$atomic_project_root"
exec .venv/bin/atomic-skill-software --project "$atomic_project_root" serve \
  --port "${ATOMIC_WORKBENCH_PORT:-18766}" \
  --output-root "${ATOMIC_OUTPUT_ROOT:-$atomic_project_root/runs}"

