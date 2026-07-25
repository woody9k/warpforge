#!/usr/bin/env bash
#
# Report what the stack is currently doing: container states, API health,
# SAGE provider, and how much data is sitting in the volumes.
#
#   scripts/forge-status.sh

source "$(dirname "${BASH_SOURCE[0]}")/forge-common.sh"

require_docker

c_bold "Containers"
docker compose ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}' 2>/dev/null \
  || c_dim "  (stack is not running)"

echo
c_bold "API (port ${FORGE_PORT})"
code="$(api_health_code)"
if [[ "$code" == "200" ]]; then
  curl -fsS "http://localhost:${FORGE_PORT}/api/v1/health" \
    | python3 -m json.tool 2>/dev/null \
    || curl -fsS "http://localhost:${FORGE_PORT}/api/v1/health"
else
  c_dim "  not responding (HTTP ${code}) — start it with scripts/forge-up.sh"
fi

echo
c_bold "Volumes"
found=0
while read -r vol; do
  [[ -z "$vol" ]] && continue
  found=1
  printf '  %-32s %s\n' "$vol" "$(docker volume inspect "$vol" --format '{{.Mountpoint}}' 2>/dev/null)"
done < <(docker volume ls --filter "name=${COMPOSE_PROJECT}_" --format '{{.Name}}')
[[ "$found" -eq 1 ]] || c_dim "  none — no data has been persisted yet"
