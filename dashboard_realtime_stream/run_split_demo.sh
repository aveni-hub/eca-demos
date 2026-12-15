#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)
AVENIECA_DIR="$REPO_ROOT/avenieca"
PYTHON_BIN="${PYTHON_BIN:-python}"
KAFKA_BOOTSTRAP="${KAFKA_BOOTSTRAP:-${KAFKA_URL:-127.0.0.1:9092}}"
DEMO_BUILD_PROFILE="${DEMO_BUILD_PROFILE:-debug}"
CURRENT_RUNTIME_FILE="$SCRIPT_DIR/.current_runtime"
PROCESS_NAMES=(
  source_a_twin
  source_b_twin
  source_c_twin
  pag_twin
  core_agent
  core_reasoning
  server
)

runtime_is_live() {
  local runtime_dir="$1"
  local name pid_file pid

  for name in "${PROCESS_NAMES[@]}"; do
    pid_file="$runtime_dir/pids/$name.pid"
    [[ -f "$pid_file" ]] || return 1
    pid=$(cat "$pid_file")
    kill -0 "$pid" 2>/dev/null || return 1
  done
  return 0
}

if [[ -z "${DASHRT_RUNTIME_DIR:-}" ]] && [[ -z "${DEMO_NS:-}" ]]; then
  runtime_candidates=()
  if [[ -f "$CURRENT_RUNTIME_FILE" ]]; then
    runtime_candidates+=("$(cat "$CURRENT_RUNTIME_FILE")")
  fi
  while IFS= read -r candidate; do
    [[ -n "$candidate" ]] && runtime_candidates+=("$candidate")
  done < <(ls -dt /tmp/dashrt_runtime_* 2>/dev/null || true)

  for candidate in ${runtime_candidates[@]+"${runtime_candidates[@]}"}; do
    if runtime_is_live "$candidate"; then
      printf '%s\n' "$candidate" > "$CURRENT_RUNTIME_FILE"
      echo "reusing live dashboard runtime"
      echo "  namespace: ${candidate##*/dashrt_runtime_}"
      echo "  runtime dir: $candidate"
      exit 0
    fi
  done
fi

if [[ -z "${DEMO_NS:-}" ]]; then
  export DEMO_NS="dr$(date +%H%M%S)"
fi

RUNTIME_DIR="${DASHRT_RUNTIME_DIR:-/tmp/dashrt_runtime_${DEMO_NS}}"
export DASHRT_RUNTIME_DIR="$RUNTIME_DIR"
PID_DIR="$RUNTIME_DIR/pids"
LOG_DIR="$RUNTIME_DIR/logs"

if [[ -d /opt/homebrew/opt/openblas/lib ]]; then
  export LIBRARY_PATH="/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH:-}"
fi

require_file() {
  local path="$1"
  if [[ ! -f "$path" ]]; then
    echo "missing file: $path" >&2
    exit 1
  fi
}

require_python_module() {
  local module="$1"
  local install_hint="$2"
  if ! "$PYTHON_BIN" -c "import $module" >/dev/null 2>&1; then
    echo "missing Python module '$module'. install it with: $install_hint" >&2
    exit 1
  fi
}

assert_port_available() {
  local port="$1"
  # SO_REUSEADDR matches how the server binds: connections left in TIME_WAIT by a
  # stopped server no longer count as "in use", but a live listener still does.
  if ! "$PYTHON_BIN" -c 'import socket, sys; sock = socket.socket(); sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); sock.bind(("127.0.0.1", int(sys.argv[1]))); sock.close()' "$port" 2>/dev/null; then
    echo "port $port is already in use; stop the existing ECA server before starting this demo." >&2
    echo "inspect it with: lsof -nP -iTCP:$port -sTCP:LISTEN" >&2
    exit 1
  fi
}

assert_not_running() {
  local name="$1"
  local pid_file="$PID_DIR/$name.pid"
  if [[ -f "$pid_file" ]]; then
    local pid
    pid=$(cat "$pid_file")
    if kill -0 "$pid" 2>/dev/null; then
      echo "runtime already active for $name (pid $pid). run stop_split_demo.sh first." >&2
      exit 1
    fi
    rm -f "$pid_file"
  fi
}

start_process() {
  local name="$1"
  shift
  local pid_file="$PID_DIR/$name.pid"
  local log_file="$LOG_DIR/$name.log"

  assert_not_running "$name"
  echo "starting $name"
  nohup "$@" >"$log_file" 2>&1 &
  local pid=$!
  echo "$pid" >"$pid_file"
  sleep 1
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "$name exited during startup. recent log:" >&2
    tail -n 40 "$log_file" >&2 || true
    exit 1
  fi
}
require_python_module kafka "pip install kafka-python"
require_python_module numpy "pip install -e $REPO_ROOT/avenieca-python"
require_python_module dataclass_wizard "pip install -e $REPO_ROOT/avenieca-python"
assert_port_available 2580

if [[ -n "${AVENIECA_BIN:-}" ]] && [[ -n "${SERVER_BIN:-}" ]]; then
  require_file "$AVENIECA_BIN"
  require_file "$SERVER_BIN"
else
  echo "building current avenieca binaries ($DEMO_BUILD_PROFILE profile)"
  if [[ "$DEMO_BUILD_PROFILE" == "release" ]]; then
    cargo build --bin avenieca --bin server --release --manifest-path "$AVENIECA_DIR/Cargo.toml"
    AVENIECA_BIN="${AVENIECA_BIN:-$AVENIECA_DIR/target/release/avenieca}"
    SERVER_BIN="${SERVER_BIN:-$AVENIECA_DIR/target/release/server}"
  else
    cargo build --bin avenieca --bin server --manifest-path "$AVENIECA_DIR/Cargo.toml"
    AVENIECA_BIN="${AVENIECA_BIN:-$AVENIECA_DIR/target/debug/avenieca}"
    SERVER_BIN="${SERVER_BIN:-$AVENIECA_DIR/target/debug/server}"
  fi
fi

require_file "$AVENIECA_BIN"
require_file "$SERVER_BIN"

mkdir -p "$PID_DIR" "$LOG_DIR"
printf '%s\n' "$RUNTIME_DIR" > "$CURRENT_RUNTIME_FILE"

echo "using DEMO_NS=$DEMO_NS"
echo "using runtime dir: $RUNTIME_DIR"
echo "writing configs"
"$PYTHON_BIN" "$SCRIPT_DIR/config.py"

echo "ensuring kafka topics on $KAFKA_BOOTSTRAP"
"$PYTHON_BIN" "$SCRIPT_DIR/create_topics.py" "$KAFKA_BOOTSTRAP"

start_process source_a_twin "$AVENIECA_BIN" twin --config "$SCRIPT_DIR/configs/source_a_twin.json"
start_process source_b_twin "$AVENIECA_BIN" twin --config "$SCRIPT_DIR/configs/source_b_twin.json"
start_process source_c_twin "$AVENIECA_BIN" twin --config "$SCRIPT_DIR/configs/source_c_twin.json"
start_process pag_twin "$AVENIECA_BIN" twin --config "$SCRIPT_DIR/configs/pag_twin.json"
start_process core_agent "$AVENIECA_BIN" core-agent --config "$SCRIPT_DIR/configs/core_pp.json"
start_process core_reasoning "$AVENIECA_BIN" core-reasoning --config "$SCRIPT_DIR/configs/core_pp.json"
start_process server "$SERVER_BIN" --config "$SCRIPT_DIR/configs/server.json"

echo "waiting for server API"
server_ready=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:2580/v1/health" >/dev/null 2>&1; then
    server_ready=1
    break
  fi
  sleep 1
done
if [[ "$server_ready" != "1" ]]; then
  echo "server API did not become ready. recent log:" >&2
  tail -n 80 "$LOG_DIR/server.log" >&2 || true
  exit 1
fi

echo "verifying runtime overview"
if ! "$PYTHON_BIN" "$SCRIPT_DIR/verify_runtime.py"; then
  echo "runtime overview verification failed. recent server log:" >&2
  tail -n 80 "$LOG_DIR/server.log" >&2 || true
  exit 1
fi

for name in source_a_twin source_b_twin source_c_twin pag_twin core_agent core_reasoning server; do
  pid=$(cat "$PID_DIR/$name.pid")
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "$name exited after startup. recent log:" >&2
    tail -n 80 "$LOG_DIR/$name.log" >&2 || true
    exit 1
  fi
done

cat <<EOF
dashboard realtime demo is running
  namespace: $DEMO_NS
  runtime logs: $LOG_DIR
  pid files: $PID_DIR

next:
  1. open the dashboard and log in
  2. start the stream with:
     cd $SCRIPT_DIR
     python run_demo.py --steps 120 --interval 0.25

stop it with:
  DASHRT_RUNTIME_DIR=$RUNTIME_DIR bash $SCRIPT_DIR/stop_split_demo.sh
EOF

if [[ "${DASHRT_KEEPALIVE:-0}" == "1" ]]; then
  cleanup_runtime() {
    DASHRT_RUNTIME_DIR="$RUNTIME_DIR" bash "$SCRIPT_DIR/stop_split_demo.sh"
  }
  trap cleanup_runtime EXIT
  trap 'exit 0' INT TERM
  echo "foreground supervisor active; press Ctrl-C to stop the ECA runtime"
  while true; do
    for name in source_a_twin source_b_twin source_c_twin pag_twin core_agent core_reasoning server; do
      pid=$(cat "$PID_DIR/$name.pid")
      if ! kill -0 "$pid" 2>/dev/null; then
        echo "$name exited while supervised. recent log:" >&2
        tail -n 80 "$LOG_DIR/$name.log" >&2 || true
        exit 1
      fi
    done
    sleep 2
  done
fi
