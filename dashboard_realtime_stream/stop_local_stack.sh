#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)
DEPS_COMPOSE="$REPO_ROOT/avenieca/docker-compose-deps.yaml"
DASHBOARD_PID_FILE="$SCRIPT_DIR/.dashboard_pid"

if [[ -f "$DASHBOARD_PID_FILE" ]]; then
  dashboard_pid=$(cat "$DASHBOARD_PID_FILE")
  if kill -0 "$dashboard_pid" 2>/dev/null; then
    echo "stopping dashboard UI (pid $dashboard_pid)"
    kill "$dashboard_pid" 2>/dev/null || true
  fi
  rm -f "$DASHBOARD_PID_FILE"
fi

if [[ -n "${DASHRT_DOCKER_CONTEXT:-}" ]]; then
  export DOCKER_CONTEXT="$DASHRT_DOCKER_CONTEXT"
elif [[ -f "$SCRIPT_DIR/.docker_context" ]]; then
  export DOCKER_CONTEXT=$(cat "$SCRIPT_DIR/.docker_context")
fi

bash "$SCRIPT_DIR/stop_split_demo.sh"

echo "stopping local deps"
docker compose -f "$DEPS_COMPOSE" down
rm -f "$SCRIPT_DIR/.docker_context"

echo "local dashboard stack stopped"
