# Shared helpers for the forge-{up,down,clean,status} scripts.
# Sourced, not executed.

set -euo pipefail

# Repo root, regardless of where the caller invoked us from.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

FORGE_PORT="${FORGE_PORT:-8000}"
export FORGE_PORT

# Compose project name — must match `name:` in docker-compose.yml so that
# `docker volume ls` filters below find the right volumes.
COMPOSE_PROJECT="metric-forge"

# Colour only when stdout is a terminal, so piping to a log stays readable.
if [[ -t 1 ]]; then
  _RED=$'\033[31m'; _GREEN=$'\033[32m'; _BOLD=$'\033[1m'; _DIM=$'\033[2m'; _OFF=$'\033[0m'
else
  _RED=; _GREEN=; _BOLD=; _DIM=; _OFF=
fi

c_red()   { printf '%s%s%s\n' "$_RED"   "$*" "$_OFF"; }
c_green() { printf '%s%s%s\n' "$_GREEN" "$*" "$_OFF"; }
c_bold()  { printf '%s%s%s\n' "$_BOLD"  "$*" "$_OFF"; }
c_dim()   { printf '%s%s%s\n' "$_DIM"   "$*" "$_OFF"; }

die() { c_red "error: $*" >&2; exit 1; }

# Print the script's leading comment block (everything after the shebang, up to
# the first non-comment line) as help text.
usage() {
  awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$1"
}

require_docker() {
  command -v docker >/dev/null 2>&1 \
    || die "docker not found. Install Docker Engine + the compose plugin."
  docker compose version >/dev/null 2>&1 \
    || die "the 'docker compose' plugin is not available (docker-compose v1 is not supported)."
  docker info >/dev/null 2>&1 \
    || die "cannot talk to the Docker daemon. Is it running, and is your user in the 'docker' group?"
}

# True if something other than our own stack is already on $FORGE_PORT.
port_in_use() {
  if command -v ss >/dev/null 2>&1; then
    ss -ltn "sport = :$FORGE_PORT" 2>/dev/null | grep -q LISTEN
  else
    # Fall back to a connect attempt; less precise but dependency-free.
    (exec 3<>"/dev/tcp/127.0.0.1/$FORGE_PORT") 2>/dev/null && { exec 3<&- 3>&-; return 0; }
    return 1
  fi
}

api_health_code() {
  # curl already writes 000 to stdout when it cannot connect, so capture its
  # output rather than appending a fallback (that yields "000000").
  local code
  code="$(curl -fsS -o /dev/null -w '%{http_code}' \
    "http://localhost:${FORGE_PORT}/api/v1/health" 2>/dev/null)" || true
  printf '%s' "${code:-000}"
}

# Poll until the API answers 200, or give up. Returns non-zero on timeout.
wait_for_health() {
  local timeout="${1:-120}" i
  for ((i = 1; i <= timeout; i++)); do
    [[ "$(api_health_code)" == "200" ]] && return 0
    sleep 1
  done
  return 1
}
