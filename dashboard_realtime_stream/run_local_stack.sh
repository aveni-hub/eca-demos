#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)
DEPS_COMPOSE="$REPO_ROOT/avenieca/docker-compose-deps.yaml"
DASHBOARD_DIR="$REPO_ROOT/eca-dashboard"
DASHBOARD_PORT="${DASHRT_DASHBOARD_PORT:-3100}"
DASHBOARD_URL="http://127.0.0.1:$DASHBOARD_PORT/dashboard"
DASHBOARD_LOGIN_URL="http://127.0.0.1:$DASHBOARD_PORT/auth/login"
DASHBOARD_PID_FILE="$SCRIPT_DIR/.dashboard_pid"
DASHBOARD_LOG_FILE="$SCRIPT_DIR/.dashboard.log"
DOCKER_CONTEXT_NAME="${DASHRT_DOCKER_CONTEXT:-${DOCKER_CONTEXT:-$(docker context show)}}"
export DOCKER_CONTEXT="$DOCKER_CONTEXT_NAME"
printf '%s\n' "$DOCKER_CONTEXT_NAME" > "$SCRIPT_DIR/.docker_context"

export DB_URL="${DASHRT_LOCAL_DB_URL:-postgres://postgres:postgrespw@127.0.0.1:5432}"
export KAFKA_URL="${DASHRT_LOCAL_KAFKA_URL:-127.0.0.1:9092}"
export VSE_URL="${DASHRT_LOCAL_VSE_URL:-http://127.0.0.1:6334}"
export LICENSE_PATH="${LICENSE_PATH:-$REPO_ROOT/eca_demos/smart_iot/license.lic}"
export KAFKA_ADVERTISED_HOST="127.0.0.1"
export KAFKA_BOOTSTRAP="$KAFKA_URL"

dashboard_client_ready() {
  local html script_src

  html=$(curl -fsS "$DASHBOARD_LOGIN_URL" 2>/dev/null) || return 1
  script_src=$(printf '%s' "$html" \
    | grep -oE 'src="/_next/static/chunks/pages/auth/login\.js[^\"]*"' \
    | head -n 1 \
    | sed -E 's/^src="([^"]*)"$/\1/')
  [[ -n "$script_src" ]] || return 1

  curl -fsS "http://127.0.0.1:$DASHBOARD_PORT$script_src" >/dev/null 2>&1
}

stop_broken_dashboard() {
  local html listener_pids pid

  listener_pids=$(lsof -tiTCP:"$DASHBOARD_PORT" -sTCP:LISTEN 2>/dev/null || true)
  [[ -n "$listener_pids" ]] || return 0

  html=$(curl -fsS "$DASHBOARD_LOGIN_URL" 2>/dev/null || true)
  if [[ "$html" != *"Aveni ECA"* ]]; then
    echo "port $DASHBOARD_PORT is occupied by a process that is not this dashboard" >&2
    echo "stop that process or set DASHRT_DASHBOARD_PORT to another port" >&2
    exit 1
  fi

  echo "replacing broken dashboard process on port $DASHBOARD_PORT"
  for pid in $listener_pids; do
    kill "$pid" 2>/dev/null || true
  done
  for _ in $(seq 1 20); do
    if ! lsof -tiTCP:"$DASHBOARD_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.25
  done

  echo "dashboard process on port $DASHBOARD_PORT did not stop" >&2
  exit 1
}

assert_local_url() {
  local name="$1"
  local value="$2"
  if [[ "$value" != *"127.0.0.1"* ]] && [[ "$value" != *"localhost"* ]]; then
    echo "$name must point to localhost when run_local_stack.sh is used: $value" >&2
    echo "Use run_split_demo.sh directly when intentionally using remote services." >&2
    exit 1
  fi
}

assert_local_url "DB_URL" "$DB_URL"
assert_local_url "KAFKA_URL" "$KAFKA_URL"
assert_local_url "VSE_URL" "$VSE_URL"

echo "using Docker context: $DOCKER_CONTEXT_NAME"
if ! docker info >/dev/null 2>&1; then
  echo "Docker context '$DOCKER_CONTEXT_NAME' is not reachable." >&2
  echo "Start that Docker daemon or set DASHRT_DOCKER_CONTEXT to a running context." >&2
  exit 1
fi

required_images=$(docker compose -f "$DEPS_COMPOSE" config --images)
missing_images=()

while IFS= read -r image; do
  [[ -z "$image" ]] && continue
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    missing_images+=("$image")
  fi
done <<< "$required_images"

if [[ "${FORCE_DEPS_PULL:-0}" == "1" ]] || (( ${#missing_images[@]} > 0 )); then
  echo "pulling local deps with retries"
  if (( ${#missing_images[@]} > 0 )); then
    printf 'missing images:\n'
    printf '  %s\n' "${missing_images[@]}"
  fi
  bash "$SCRIPT_DIR/pull_local_deps.sh"
else
  echo "all local dependency images already exist; skipping pull"
fi

echo "starting local deps"
docker compose -f "$DEPS_COMPOSE" up -d --wait --wait-timeout 120
docker compose -f "$DEPS_COMPOSE" ps

echo "starting dashboard realtime runtime"
bash "$SCRIPT_DIR/run_split_demo.sh"

if ! curl -fsS "http://127.0.0.1:2580/v1/health" >/dev/null; then
  echo "ECA server stopped responding immediately after startup." >&2
  exit 1
fi

if dashboard_client_ready; then
  echo "reusing dashboard at $DASHBOARD_URL"
else
  stop_broken_dashboard

  dashboard_bin="$DASHBOARD_DIR/node_modules/.bin/next"
  if [[ ! -x "$dashboard_bin" ]]; then
    echo "dashboard dependencies are missing. run: cd $DASHBOARD_DIR && yarn install" >&2
    exit 1
  fi

  echo "starting dashboard UI on port $DASHBOARD_PORT"
  (
    cd "$DASHBOARD_DIR"
    nohup "$dashboard_bin" dev -p "$DASHBOARD_PORT" >"$DASHBOARD_LOG_FILE" 2>&1 &
    printf '%s\n' "$!" > "$DASHBOARD_PID_FILE"
  )
  dashboard_pid=$(cat "$DASHBOARD_PID_FILE")

  dashboard_ready=0
  for _ in $(seq 1 60); do
    if dashboard_client_ready; then
      dashboard_ready=1
      break
    fi
    if ! kill -0 "$dashboard_pid" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  if [[ "$dashboard_ready" != "1" ]]; then
    rm -f "$DASHBOARD_PID_FILE"
    echo "dashboard UI did not become ready. recent log:" >&2
    tail -n 80 "$DASHBOARD_LOG_FILE" >&2 || true
    exit 1
  fi
fi

cat <<EOF

local dashboard stack is ready
  DB_URL=$DB_URL
  KAFKA_URL=$KAFKA_URL
  VSE_URL=$VSE_URL
  dashboard: $DASHBOARD_URL

next:
  1. open $DASHBOARD_URL and log in

  2. stream events:
     cd $SCRIPT_DIR
     python run_demo.py --steps 120 --interval 0.25

  3. verify websocket delivery independently:
     cd $SCRIPT_DIR
     node verify_realtime.mjs

login:
  username: dashrt_demo@email.com
  password: dashrt_admin
EOF
