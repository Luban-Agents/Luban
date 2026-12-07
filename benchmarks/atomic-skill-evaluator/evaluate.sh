#!/usr/bin/env bash
set -euo pipefail
EVALUATOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
for argument in "$@"; do
  if [[ "$argument" == "--help" || "$argument" == "-h" ]]; then
    exec python3 "$EVALUATOR_ROOT/software/scripts/evaluate_all.py" "$@"
  fi
done
CONFIG="$EVALUATOR_ROOT/environment/local_paths.json"
if [[ ! -f "$CONFIG" ]]; then
  echo "Missing environment/local_paths.json." >&2
  echo "Copy environment/local_paths.example.json, fill in your runtime and model paths," >&2
  echo "then run this command again. See README.md for the required environments." >&2
  exit 2
fi
SDK_PYTHON="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["sdk_python"])' "$CONFIG")"
unset PYTHONHOME PYTHONPATH
exec "$SDK_PYTHON" "$EVALUATOR_ROOT/software/scripts/evaluate_all.py" "$@"
