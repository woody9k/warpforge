#!/usr/bin/env bash
# Warp Forge Worker Agent installer.
#
# Usage (served by the coordinator with the URL pre-filled):
#   curl -fsSL http://<coordinator>:8000/install/agent.sh | bash
#
# Options (append after `bash -s --`):
#   --coordinator URL   coordinator base URL (default: baked in when served)
#   --token TOKEN       one-time enrollment token (otherwise prompted)
#   --name NAME         worker display name (default: short hostname)
#   --prefix DIR        install prefix (default: ~/.warp-forge-agent)
#   --yes               non-interactive: accept preflight + skip confirmations
#   --daemon            install + start the systemd service without asking
#   --no-daemon         never touch systemd (unit file is still written)
#   --plugin SPEC       install a plugin distribution into the agent's venv
#                       (repeatable). SPEC is anything pip accepts: a name, a
#                       name==version, a URL, a local wheel or checkout path.
#                       The agent ships the platform only, so a host needs the
#                       plugin that owns a job type before it can run one.
#
# The installer only ever writes inside the prefix (and, if you approve
# daemonization, one systemd unit). It never installs system packages —
# missing prerequisites are reported with the exact command to fix them.
set -euo pipefail

COORDINATOR="${WARP_FORGE_COORDINATOR:-__COORDINATOR_URL__}"
PREFIX="${WARP_FORGE_AGENT_HOME:-$HOME/.warp-forge-agent}"
TOKEN="${WARP_FORGE_ENROLL_TOKEN:-}"
NAME="$(hostname -s 2>/dev/null || hostname)"
ASSUME_YES=0
DO_DAEMON="ask"
PLUGINS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --coordinator) COORDINATOR="$2"; shift 2 ;;
    --token)       TOKEN="$2"; shift 2 ;;
    --name)        NAME="$2"; shift 2 ;;
    --prefix)      PREFIX="$2"; shift 2 ;;
    --yes)         ASSUME_YES=1; shift ;;
    --daemon)      DO_DAEMON="yes"; shift ;;
    --no-daemon)   DO_DAEMON="no"; shift ;;
    --plugin)      PLUGINS+=("$2"); shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1m[warp-forge]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[warp-forge]\033[0m %s\n' "$*" >&2; exit 1; }

ask() {  # ask "question" -> 0=yes 1=no; honors --yes; needs a tty when interactive
  local q="$1"
  [[ $ASSUME_YES -eq 1 ]] && return 0
  if [[ -r /dev/tty ]]; then
    local reply
    read -rp "$q [y/N] " reply < /dev/tty
    [[ "$reply" =~ ^[Yy] ]]
  else
    fail "no TTY for confirmation — re-run with --yes (and --token) for non-interactive install"
  fi
}

say "Warp Forge Worker Agent installer"
say "coordinator: $COORDINATOR"
say "prefix:      $PREFIX"

# ------------------------------------------------------------ prerequisites
command -v curl >/dev/null || fail "curl is required"
command -v tar  >/dev/null || fail "tar is required"

PY=""
for cand in python3.13 python3.12 python3; do
  if command -v "$cand" >/dev/null && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>/dev/null; then
    PY="$cand"; break
  fi
done
if [[ -z "$PY" ]]; then
  fail "Python ≥ 3.12 not found. Install it first, e.g.: sudo apt install python3.12 python3.12-venv"
fi
if ! "$PY" -m venv --help >/dev/null 2>&1; then
  fail "the venv module is missing. Install it first, e.g.: sudo apt install python3-venv"
fi
say "python:      $("$PY" --version 2>&1)"

curl -fsS --max-time 10 "$COORDINATOR/api/v1/health" >/dev/null \
  || fail "coordinator not reachable at $COORDINATOR"

# ------------------------------------------------------- download + verify
SRC="$PREFIX/src"
VENV="$PREFIX/venv"
STATE="$PREFIX/state"
mkdir -p "$PREFIX"
say "downloading agent bundle…"
curl -fsSL "$COORDINATOR/install/agent-bundle.tar.gz" -o "$PREFIX/agent-bundle.tar.gz"
EXPECTED="$(curl -fsSL "$COORDINATOR/install/agent-bundle.sha256")"
ACTUAL="$(sha256sum "$PREFIX/agent-bundle.tar.gz" | awk '{print $1}')"
[[ "$EXPECTED" == "$ACTUAL" ]] || fail "bundle checksum mismatch (expected $EXPECTED, got $ACTUAL)"
say "bundle sha256 verified: ${ACTUAL:0:16}…"
rm -rf "$SRC"; mkdir -p "$SRC"
tar -xzf "$PREFIX/agent-bundle.tar.gz" -C "$SRC"

# --------------------------------------------------------------- virtualenv
if [[ ! -x "$VENV/bin/python" ]]; then
  say "creating virtualenv…"
  "$PY" -m venv "$VENV"
fi
say "installing dependencies (this can take a few minutes on first install)…"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -r "$SRC/docker/requirements-agent.txt"
"$VENV/bin/pip" install --quiet --no-deps -e "$SRC"

# Plugin distributions. Installing one is an operator act, deliberately: it
# is arbitrary code running as the agent user, so it is never something the
# coordinator pushes (backlog P-3). A host with none installed still
# validates on the baseline suite and takes core work; it simply cannot run
# a job type no installed plugin owns, and says so when offered one.
for spec in ${PLUGINS+"${PLUGINS[@]}"}; do
  say "installing plugin: $spec"
  "$VENV/bin/pip" install --quiet "$spec" \
    || fail "plugin install failed: $spec"
done

RUN_ENV=(env "PYTHONPATH=$SRC")

# ---------------------------------------------------------------- preflight
say "running host eligibility preflight…"
if ! "${RUN_ENV[@]}" "$VENV/bin/python" -m apps.agent.preflight --coordinator "$COORDINATOR"; then
  fail "host failed preflight — see report above"
fi
ask "Host is eligible. Proceed with enrollment?" || { say "aborted."; exit 0; }

# --------------------------------------------------------------- enrollment
if [[ -z "$TOKEN" && ! -f "$STATE/agent-state.json" ]]; then
  if [[ -r /dev/tty ]]; then
    read -rp "Enrollment token (from the Workers page): " TOKEN < /dev/tty
  else
    fail "no TTY to prompt for token — pass --token"
  fi
fi
say "enrolling with coordinator (approve this host in the Workers view)…"
"${RUN_ENV[@]}" "$VENV/bin/python" -m apps.agent.main \
  --coordinator "$COORDINATOR" --state-dir "$STATE" --name "$NAME" \
  ${TOKEN:+"--enroll-token=$TOKEN"} --setup-only \
  || fail "enrollment/self-test did not complete"

# ------------------------------------------------------------- daemonization
UNIT_NAME="warp-forge-agent.service"
UNIT_FILE="$PREFIX/$UNIT_NAME"
cat > "$UNIT_FILE" <<UNIT
[Unit]
Description=Warp Forge Worker Agent ($NAME)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$VENV/bin/python -m apps.agent.main --coordinator $COORDINATOR --state-dir $STATE --name $NAME
WorkingDirectory=$SRC
Environment=PYTHONPATH=$SRC
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
UNIT
say "systemd unit written to $UNIT_FILE"

install_daemon() {
  if ! command -v systemctl >/dev/null; then
    say "systemd not available; start manually with:"
    say "  PYTHONPATH=$SRC $VENV/bin/python -m apps.agent.main --coordinator $COORDINATOR --state-dir $STATE --name $NAME"
    return
  fi
  if [[ $EUID -eq 0 ]]; then
    cp "$UNIT_FILE" "/etc/systemd/system/$UNIT_NAME"
    systemctl daemon-reload
    systemctl enable --now "$UNIT_NAME"
    say "system service enabled and started (survives reboot)"
    systemctl --no-pager --lines 0 status "$UNIT_NAME" || true
  else
    mkdir -p "$HOME/.config/systemd/user"
    cp "$UNIT_FILE" "$HOME/.config/systemd/user/$UNIT_NAME"
    systemctl --user daemon-reload
    systemctl --user enable --now "$UNIT_NAME"
    say "user service enabled and started"
    systemctl --user --no-pager --lines 0 status "$UNIT_NAME" || true
    if command -v loginctl >/dev/null && \
       [[ "$(loginctl show-user "$USER" --property=Linger --value 2>/dev/null)" != "yes" ]]; then
      say "NOTE: to survive reboot without a login session, enable lingering:"
      say "  sudo loginctl enable-linger $USER"
    fi
  fi
}

case "$DO_DAEMON" in
  yes) install_daemon ;;
  no)  say "skipping daemonization (--no-daemon); unit file is ready at $UNIT_FILE" ;;
  ask)
    if ask "Start the agent now and enable it as a service (survives reboot)?"; then
      install_daemon
    else
      say "not daemonized. Start manually with:"
      say "  PYTHONPATH=$SRC $VENV/bin/python -m apps.agent.main --coordinator $COORDINATOR --state-dir $STATE --name $NAME"
      say "or install the service later:  cp $UNIT_FILE ~/.config/systemd/user/ && systemctl --user enable --now $UNIT_NAME"
    fi
    ;;
esac

say "done. This host appears in the Workers view; identity lives in $STATE"
