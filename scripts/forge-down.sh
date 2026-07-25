#!/usr/bin/env bash
#
# Stop the Warp Forge stack. Non-destructive: containers and the network go
# away, all three named volumes stay.
#
#   scripts/forge-down.sh
#
# Your database, experiment bundles, fabric CA key and stored SAGE provider
# credentials all survive. `scripts/forge-up.sh` brings everything back.

# Fail fast, and resolve our own path (following symlinks) *before* sourcing —
# a failed source must abort, not run on unguarded in an arbitrary directory.
set -euo pipefail
SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SCRIPT_PATH")/forge-common.sh"

case "${1:-}" in
  -h|--help) usage "$0"; exit 0 ;;
  "") ;;
  *) die "unknown argument: $1" ;;
esac

require_docker

c_bold "Stopping Warp Forge"
docker compose down

c_green "Stopped. Data preserved:"
project_volumes "$(compose_project)" | sed 's/^/  /' 
c_dim "Restart with: scripts/forge-up.sh"
