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

source "$(dirname "${BASH_SOURCE[0]}")/forge-common.sh"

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

c_bold "Starting Warp Forge (project: ${COMPOSE_PROJECT}, port: ${FORGE_PORT})"
c_dim  "Migrations run automatically; first build takes a few minutes."

docker compose up -d "${BUILD_ARGS[@]}"

printf 'Waiting for the API to become healthy'
if wait_for_health 180; then
  printf '\n'
  c_green "Stack is up."
  echo
  echo "  UI + API   http://localhost:${FORGE_PORT}"
  echo "  API docs   http://localhost:${FORGE_PORT}/docs"
  echo "  Health     http://localhost:${FORGE_PORT}/api/v1/health"
  echo
  c_dim "  logs:  docker compose logs -f api"
  c_dim "  stop:  scripts/forge-down.sh        (keeps your data)"
  c_dim "  wipe:  scripts/forge-clean.sh       (destroys your data)"
else
  printf '\n'
  c_red "The API did not become healthy within 180s."
  echo "Recent API logs:"
  docker compose logs --tail 40 api || true
  echo
  echo "Container states:"
  docker compose ps
  exit 1
fi
