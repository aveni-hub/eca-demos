#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)
DEPS_COMPOSE="$REPO_ROOT/avenieca/docker-compose-deps.yaml"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-4}"
SLEEP_SECONDS="${SLEEP_SECONDS:-5}"

pull_image() {
  local image="$1"
  if [[ "${DOCKER_CONTEXT:-}" == "colima" ]] && command -v colima >/dev/null 2>&1; then
    # Avoid a host-level Docker Desktop credential helper when Colima is the daemon.
    colima ssh -- sudo docker pull "$image"
  else
    docker pull "$image"
  fi
}

images=$(docker compose -f "$DEPS_COMPOSE" config --images)

while IFS= read -r image; do
  [[ -z "$image" ]] && continue
  if docker image inspect "$image" >/dev/null 2>&1; then
    echo "image already present: $image"
    continue
  fi

  pulled=0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    echo "pulling $image (attempt ${attempt}/${MAX_ATTEMPTS})"
    if pull_image "$image"; then
      pulled=1
      break
    fi
    if (( attempt < MAX_ATTEMPTS )); then
      echo "pull failed, retrying in ${SLEEP_SECONDS}s..." >&2
      sleep "$SLEEP_SECONDS"
    fi
  done

  if [[ "$pulled" != "1" ]]; then
    echo "failed to pull $image after ${MAX_ATTEMPTS} attempts" >&2
    exit 1
  fi
done <<< "$images"

echo "local dependency images pulled successfully"
