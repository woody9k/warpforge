#!/usr/bin/env bash
#
# Tear down the Warp Forge stack AND destroy its persistent data.
#
#   scripts/forge-clean.sh            # prompts for confirmation
#   scripts/forge-clean.sh --yes      # no prompt (scripts / CI)
#   scripts/forge-clean.sh --images   # also remove the locally built image
#
# This is irreversible. See the warning block below for exactly what is lost.

# Fail fast, and resolve our own path (following symlinks) *before* sourcing —
# a failed source must abort, not run on unguarded in an arbitrary directory.
set -euo pipefail
SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SCRIPT_PATH")/forge-common.sh"

ASSUME_YES=0
DROP_IMAGES=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y)  ASSUME_YES=1 ;;
    --images)  DROP_IMAGES=1 ;;
    -h|--help) usage "$0"; exit 0 ;;
    *) die "unknown argument: $arg" ;;
  esac
done

require_docker

c_red "This will PERMANENTLY DESTROY:"
cat <<'WARN'

  pgdata       the Postgres database — every experiment, matter run, SAGE
               program, claim, evidence record and decision ledger entry
  experiments  all generated experiment bundles under /data/experiments
  forgedata    the fabric CA key, per-agent keys, the artifact-upload secret,
               and the SAGE provider master key

  Two consequences are worth stating plainly:

    * Losing the fabric CA means every enrolled worker's certificate becomes
      invalid. Each host must be re-enrolled with a fresh token.

    * Losing the provider master key means any API credential you saved on the
      SAGE admin screen is UNRECOVERABLE. The ciphertext lives in Postgres and
      the key lives here; destroying either one destroys the credential. You
      will need to re-enter the key itself, which this project never stores in
      a form it can show you again.

  Nothing here is backed up automatically.

WARN

if [[ "$ASSUME_YES" -ne 1 ]]; then
  printf 'Type %sdestroy%s to proceed (anything else aborts): ' "$_BOLD" "$_OFF"
  read -r reply
  [[ "$reply" == "destroy" ]] || { echo "Aborted. Nothing was changed."; exit 1; }
fi

PROJECT="$(compose_project)"

c_bold "Removing containers, network and volumes for project '${PROJECT}'"
# --rmi local covers every image compose built for this project, not just the
# api one; compose builds a separate image per service.
RMI=()
[[ "$DROP_IMAGES" -eq 1 ]] && RMI=(--rmi local)
docker compose down --volumes --remove-orphans "${RMI[@]}"



# Confirm this project's volumes are actually gone rather than asserting it.
# Scoped to PROJECT: naming volumes from an unrelated stack here once told an
# operator to delete another project's CA key and provider master key by hand.
remaining="$(project_volumes "$PROJECT")"
if [[ -n "$remaining" ]]; then
  c_red "These volumes still exist — remove them manually:"
  printf '  %s\n' $remaining
  exit 1
fi

c_green "Clean. The next scripts/forge-up.sh starts from an empty database."
