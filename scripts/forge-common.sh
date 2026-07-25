# Shared helpers for the forge-{up,down,clean,status} scripts.
# Sourced, not executed.
#
# Each caller sets `set -euo pipefail` and resolves SCRIPT_PATH *before*
# sourcing this file, so a failed source aborts immediately instead of running
# on with none of these helpers defined and no controlled working directory.

# Repo root, resolving symlinks so `~/bin/forge-up -> repo/scripts/forge-up.sh`
# still finds its siblings.
REPO_ROOT="$(cd "$(dirname "$(dirname "$SCRIPT_PATH")")" && pwd)"
cd "$REPO_ROOT"

FORGE_PORT="${FORGE_PORT:-8000}"
export FORGE_PORT

# The effective compose project name. COMPOSE_PROJECT_NAME overrides the `name:`
# key in docker-compose.yml, so asking compose is the only way to get this
# right. A hardcoded guess makes forge-down and forge-status describe some
# *other* stack's volumes as "preserved", and made forge-clean instruct the
# operator to hand-delete volumes it had no business naming.
compose_project() {
  local name
  name="$(docker compose config --format json 2>/dev/null \
          | python3 -c 'import sys,json;print(json.load(sys.stdin).get("name",""))' \
          2>/dev/null)" || name=""
  printf '%s' "${name:-${COMPOSE_PROJECT_NAME:-metric-forge}}"
}

# Volumes belonging to this project. `docker volume ls --filter name=` is a
# substring match, so anchor the prefix explicitly.
project_volumes() {
  docker volume ls --format '{{.Name}}' | grep -E "^$1_" || true
}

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
# the first non-comment line) as help text. Uses the resolved absolute path:
# by now we have cd'd to the repo root, so a relative $0 no longer opens.
usage() {
  awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$SCRIPT_PATH"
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

# The health endpoint deliberately answers 200 with {"status": "degraded"} when
# the database is unreachable, so a probe can tell "misconfigured" from "dead".
# Checking only the status code would therefore call a database-less stack
# healthy — read the body.
api_health_status() {
  local body
  body="$(curl -fsS "http://localhost:${FORGE_PORT}/api/v1/health" 2>/dev/null)" || {
    printf 'unreachable'; return 0
  }
  printf '%s' "$body" \
    | python3 -c 'import sys,json;print(json.load(sys.stdin).get("status","unknown"))' \
    2>/dev/null || printf 'unparseable'
}

# Poll until the API reports status "ok". Returns non-zero on timeout and sets
# FORGE_LAST_STATUS so the caller can report what it actually saw.
wait_for_health() {
  local timeout="${1:-120}" i
  FORGE_LAST_STATUS=unreachable
  for ((i = 1; i <= timeout; i++)); do
    FORGE_LAST_STATUS="$(api_health_status)"
    [[ "$FORGE_LAST_STATUS" == "ok" ]] && return 0
    sleep 1
  done
  return 1
}
