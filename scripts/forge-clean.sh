#!/usr/bin/env bash
#
# Tear down the Warp Forge stack AND destroy its persistent data.
#
#   scripts/forge-clean.sh            # prompts for confirmation
#   scripts/forge-clean.sh --yes      # no prompt (scripts / CI)
#   scripts/forge-clean.sh --images   # also remove the locally built image
#
# This is irreversible. See the warning block below for exactly what is lost.

source "$(dirname "${BASH_SOURCE[0]}")/forge-common.sh"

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

c_bold "Removing containers, network and volumes"
docker compose down --volumes --remove-orphans

if [[ "$DROP_IMAGES" -eq 1 ]]; then
  c_bold "Removing locally built image"
  docker image rm "${COMPOSE_PROJECT}-api" 2>/dev/null || c_dim "  (image not present)"
fi

# Confirm the volumes are actually gone rather than asserting it.
remaining="$(docker volume ls --filter "name=${COMPOSE_PROJECT}_" --format '{{.Name}}')"
if [[ -n "$remaining" ]]; then
  c_red "These volumes still exist — remove them manually:"
  printf '  %s\n' $remaining
  exit 1
fi

c_green "Clean. The next scripts/forge-up.sh starts from an empty database."
