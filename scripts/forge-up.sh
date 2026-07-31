#!/usr/bin/env bash
#
# Start the full Warp Forge stack (Postgres, Redis, API, Celery workers).
#
#   scripts/forge-up.sh              # start, building only if needed
#   scripts/forge-up.sh --build      # force a rebuild first (after code changes)
#   FORGE_PORT=8100 scripts/forge-up.sh
#
# Data in the pgdata / experiments / forgedata volumes is preserved across
# restarts. Use scripts/forge-clean.sh to discard it.

# Fail fast, and resolve our own path (following symlinks) *before* sourcing —
# a failed source must abort, not run on unguarded in an arbitrary directory.
set -euo pipefail
SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SCRIPT_PATH")/forge-common.sh"

BUILD_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --build) BUILD_ARGS+=(--build) ;;
    -h|--help) usage "$0"; exit 0 ;;
    *) die "unknown argument: $arg (try --build)" ;;
  esac
done

require_docker

# Only complain about the port if it is busy and *we* are not the ones on it.
if port_in_use && [[ "$(api_health_code)" != "200" ]]; then
  die "port ${FORGE_PORT} is already in use by something else.
       Retry on another port:  FORGE_PORT=$((FORGE_PORT + 1)) $0"
fi

c_bold "Starting Warp Forge (project: $(compose_project), port: ${FORGE_PORT})"
c_dim  "Migrations run automatically; first build takes a few minutes."

# Stamp the build with the commit it came from; docker-compose.yml passes this
# through as a build arg. `docker compose up` has no --build-arg of its own.
if git rev-parse HEAD >/dev/null 2>&1; then
  export FORGE_SOURCE_COMMIT="$(git rev-parse HEAD)"
fi

docker compose up -d "${BUILD_ARGS[@]}"

printf 'Waiting for the API to become healthy'
if wait_for_health 180; then
  printf '\n'
  c_green "Stack is up."
  echo
  echo "  UI + API   http://localhost:${FORGE_PORT}"
  echo "  API docs   http://localhost:${FORGE_PORT}/docs"
  echo "  Health     http://localhost:${FORGE_PORT}/api/v1/health"
  # On a first start the API creates one administrator and logs its password
  # exactly once. Printing where to find it is the difference between "the
  # stack is up" and "you can use the stack" — the log line scrolls past
  # behind the healthcheck wait, and it is not recoverable afterwards.
  if [[ "$(docker compose logs api 2>/dev/null \
           | grep -c 'created the first administrator' || true)" != "0" ]]; then
    echo
    c_green "  A first administrator was created. Its password is in the log,"
    c_green "  once only:"
    echo "    docker compose logs api | grep 'first administrator'"
  fi

  # Say where this is actually reachable from. Authentication is required by
  # default but the transport is plain HTTP, so publishing on every interface
  # is a decision the operator should see rather than discover.
  if [[ "${FORGE_BIND:-0.0.0.0}" == "0.0.0.0" ]]; then
    lan="$(ip -4 addr show scope global 2>/dev/null \
           | grep -oP 'inet \K[\d.]+' | grep -v '^172\.1[6-9]\.' | head -1 || true)"
    echo
    if [[ -n "$lan" ]]; then
      echo "  Reachable on this host's network at http://${lan}:${FORGE_PORT}"
    else
      echo "  Published on all interfaces."
    fi
    c_dim "  Sign-in is required (FORGE_AUTH), but this is plain HTTP — the"
    c_dim "  session cookie crosses the network in the clear. On anything but"
    c_dim "  a trusted network set FORGE_BIND=127.0.0.1 and use an SSH tunnel,"
    c_dim "  or front it with a TLS-terminating proxy."
  else
    echo
    echo "  Bound to ${FORGE_BIND} only."
  fi
  echo
  c_dim "  logs:  docker compose logs -f api"
  c_dim "  stop:  scripts/forge-down.sh        (keeps your data)"
  c_dim "  wipe:  scripts/forge-clean.sh       (destroys your data)"
else
  printf '\n'
  if [[ "${FORGE_LAST_STATUS:-}" == "degraded" ]]; then
    c_red "The API is serving but reports status \"degraded\" — it came up
       without a working dependency. The health body says which:"
    curl -fsS "http://localhost:${FORGE_PORT}/api/v1/health" 2>/dev/null || true
    echo
  else
    c_red "The API did not become healthy within 180s (last status: ${FORGE_LAST_STATUS:-unreachable})."
  fi
  echo "Recent API logs:"
  docker compose logs --tail 40 api || true
  echo
  echo "Container states:"
  docker compose ps
  exit 1
fi
