#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

runtime_has_live_process() {
  local runtime_dir="$1"
  local pid_file pid

  for pid_file in "$runtime_dir"/pids/*.pid; do
    [[ -f "$pid_file" ]] || continue
    pid=$(cat "$pid_file")
    if kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  done
  return 1
}

if [[ -n "${DASHRT_RUNTIME_DIR:-}" ]]; then
  RUNTIME_DIR="$DASHRT_RUNTIME_DIR"
else
  RUNTIME_DIR=""
  if [[ -f "$SCRIPT_DIR/.current_runtime" ]]; then
    candidate=$(cat "$SCRIPT_DIR/.current_runtime")
    if runtime_has_live_process "$candidate"; then
      RUNTIME_DIR="$candidate"
    fi
  fi
  if [[ -z "$RUNTIME_DIR" ]]; then
    while IFS= read -r candidate; do
      if runtime_has_live_process "$candidate"; then
        RUNTIME_DIR="$candidate"
        break
      fi
    done < <(ls -dt /tmp/dashrt_runtime_* 2>/dev/null || true)
  fi
  RUNTIME_DIR="${RUNTIME_DIR:-/tmp/dashrt_runtime}"
fi
PID_DIR="$RUNTIME_DIR/pids"

stop_process() {
  local name="$1"
  local pid_file="$PID_DIR/$name.pid"
  if [[ ! -f "$pid_file" ]]; then
    return
  fi

  local pid
  pid=$(cat "$pid_file")
  if kill -0 "$pid" 2>/dev/null; then
    echo "stopping $name (pid $pid)"
    kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5; do
      if ! kill -0 "$pid" 2>/dev/null; then
        break
      fi
      sleep 1
    done
    if kill -0 "$pid" 2>/dev/null; then
      echo "force stopping $name (pid $pid)"
      kill -9 "$pid" 2>/dev/null || true
    fi
  fi

  rm -f "$pid_file"
}

stop_process server
stop_process core_reasoning
stop_process core_agent
stop_process pag_twin
stop_process source_c_twin
stop_process source_b_twin
stop_process source_a_twin

echo "dashboard realtime runtime stopped"
rm -f "$SCRIPT_DIR/.current_runtime"
