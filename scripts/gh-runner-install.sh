#!/usr/bin/env bash
# Register a self-hosted GitHub Actions runner for this repository.
#
# CI (`.github/workflows/ci.yml`) targets labels: self-hosted, Linux, warpforge.
# Jobs run on this machine — no GitHub-hosted Actions minutes consumed.
#
# Prerequisites (the script checks and tells you what to install):
#   - Docker (service containers: postgres:16 for @pytest.mark.postgres tests)
#   - Python ≥ 3.12 (setup-python also works; a system 3.12 is enough)
#   - curl, tar, git
#   - `gh` logged in, or a one-time registration token from GitHub
#
# Usage:
#   ./scripts/gh-runner-install.sh              # interactive
#   ./scripts/gh-runner-install.sh --yes        # non-interactive (needs gh auth)
#   ./scripts/gh-runner-install.sh --daemon     # install + start systemd unit
#
# The runner installs under ~/.warpforge-actions-runner by default.
set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
REPO_ROOT="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"

REPO="${GITHUB_REPOSITORY:-woody9k/warpforge}"
PREFIX="${WARP_FORGE_RUNNER_HOME:-$HOME/.warpforge-actions-runner}"
RUNNER_NAME="${WARP_FORGE_RUNNER_NAME:-$(hostname -s 2>/dev/null || hostname)}"
ASSUME_YES=0
DO_DAEMON="ask"
REG_TOKEN=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)    REPO="$2"; shift 2 ;;
    --prefix)  PREFIX="$2"; shift 2 ;;
    --name)    RUNNER_NAME="$2"; shift 2 ;;
    --token)   REG_TOKEN="$2"; shift 2 ;;
    --yes)     ASSUME_YES=1; shift ;;
    --daemon)  DO_DAEMON="yes"; shift ;;
    --no-daemon) DO_DAEMON="no"; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1m[warpforge-ci]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[warpforge-ci]\033[0m %s\n' "$*" >&2; exit 1; }

ask() {
  local q="$1"
  [[ $ASSUME_YES -eq 1 ]] && return 0
  if [[ -r /dev/tty ]]; then
    local reply
    read -rp "$q [y/N] " reply < /dev/tty
    [[ "$reply" =~ ^[Yy] ]]
  else
    fail "no TTY — re-run with --yes (and --token or gh auth)"
  fi
}

say "GitHub Actions self-hosted runner for $REPO"
say "install: $PREFIX"
say "name:    $RUNNER_NAME"

# ------------------------------------------------------------ prerequisites
for cmd in curl tar git; do
  command -v "$cmd" >/dev/null || fail "$cmd is required"
done

if ! docker ps >/dev/null 2>&1; then
  fail "docker is required (CI starts a postgres:16 service container). " \
       "Install Docker and ensure your user can run 'docker ps' " \
       "(e.g. usermod -aG docker \$USER, then re-login)."
fi
say "docker:    ok"

PY=""
for cand in python3.12 python3; do
  if command -v "$cand" >/dev/null \
     && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>/dev/null; then
    PY="$cand"; break
  fi
done
[[ -n "$PY" ]] || fail "Python ≥ 3.12 not found"
say "python:    $("$PY" --version 2>&1)"

# Port 55432 is what CI binds for the postgres service (see ci.yml).
if ss -tln 2>/dev/null | grep -q ':55432 '; then
  say "warning: something is already listening on :55432 (CI postgres bind). " \
      "Stop it before a CI job runs, or change the port in .github/workflows/ci.yml."
fi

# ------------------------------------------------------------ registration token
if [[ -z "$REG_TOKEN" ]]; then
  if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
    say "fetching registration token via gh …"
    REG_TOKEN="$(gh api "repos/$REPO/actions/runners/registration-token" -X POST -q .token)"
  else
    fail "no --token and gh is not authenticated. Either: gh auth login, " \
         "or GitHub → repo Settings → Actions → Runners → New self-hosted runner " \
         "→ copy the token, then re-run with --token TOKEN"
  fi
fi

# ------------------------------------------------------------ download runner
RUNNER_VER="${RUNNER_VERSION:-}"
if [[ -z "$RUNNER_VER" ]]; then
  RUNNER_VER="$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest \
                | "$PY" -c 'import sys,json; print(json.load(sys.stdin)["tag_name"].lstrip("v"))')"
fi
say "runner:    actions/runner v$RUNNER_VER"

ARCH="linux-x64"
case "$(uname -m)" in
  x86_64|amd64) ARCH="linux-x64" ;;
  aarch64|arm64) ARCH="linux-arm64" ;;
  *) fail "unsupported architecture: $(uname -m)" ;;
esac

mkdir -p "$PREFIX"
cd "$PREFIX"

TAR="actions-runner-${ARCH}-${RUNNER_VER}.tar.gz"
if [[ ! -f "$TAR" ]]; then
  curl -fsSL -o "$TAR" \
    "https://github.com/actions/runner/releases/download/v${RUNNER_VER}/${TAR}"
fi

# Extract into PREFIX (creates ./bin, ./config.sh, …)
tar xzf "$TAR"

# ------------------------------------------------------------ configure
if [[ -f .runner ]]; then
  say "runner already configured in $PREFIX (remove .runner to re-register)"
else
  ./config.sh \
    --url "https://github.com/$REPO" \
    --token "$REG_TOKEN" \
    --name "$RUNNER_NAME" \
    --labels "self-hosted,Linux,warpforge" \
    --unattended \
    --replace
  say "registered with labels: self-hosted, Linux, warpforge"
fi

# ------------------------------------------------------------ daemon
install_daemon() {
  if [[ $(id -u) -eq 0 ]]; then
    ./svc.sh install "$USER"
  else
    sudo ./svc.sh install "$USER"
  fi
  sudo ./svc.sh start
  say "systemd service installed and started (./svc.sh status for health)"
}

case "$DO_DAEMON" in
  yes) install_daemon ;;
  no)  say "skipping systemd (--no-daemon)" ;;
  ask)
    if ask "Install and start as a systemd service (survives reboot)?"; then
      install_daemon
    else
      say "To run interactively: cd $PREFIX && ./run.sh"
      say "To daemonize later:    cd $PREFIX && sudo ./svc.sh install $USER && sudo ./svc.sh start"
    fi
    ;;
esac

say "done. Push a commit or re-run a failed workflow — jobs queue on this runner."
