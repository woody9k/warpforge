#!/usr/bin/env bash
# Build an experiment-plugin wheel from a checkout and stage it for the image.
#
# The platform image ships no physics; docker/plugins/*.whl is how a compose
# stack gets its domains (docker/plugins/README.md).  Usage:
#
#   scripts/forge-plugins.sh ../forge-experiments
#   scripts/forge-up.sh --build
set -euo pipefail
SCRIPT_PATH="$(readlink -f "$0")"
REPO_ROOT="$(dirname "$(dirname "$SCRIPT_PATH")")"
# shellcheck source=scripts/forge-common.sh
source "$REPO_ROOT/scripts/forge-common.sh"

# Prefer the repo venv: the system python3 often has no pip, and a wheel
# built by a different interpreter is a confusing thing to debug later.  In a
# git worktree the venv lives in the main checkout, so look there too.
PYTHON="$REPO_ROOT/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  MAIN_CHECKOUT="$(cd "$REPO_ROOT" && dirname "$(git rev-parse --git-common-dir)")"
  PYTHON="$MAIN_CHECKOUT/.venv/bin/python"
fi
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi
"$PYTHON" -m pip --version >/dev/null 2>&1 || {
  echo "no usable python with pip found (tried $PYTHON)" >&2; exit 1; }

SOURCE="${1:-}"
if [ -z "$SOURCE" ]; then
  echo "usage: $(basename "$0") <path-to-plugin-checkout-or-wheel> [more...]" >&2
  exit 2
fi

STAGE="$REPO_ROOT/docker/plugins"
mkdir -p "$STAGE"
# Clear previous wheels: a stale one would silently pin an old domain
# version into the next image build.
find "$STAGE" -name '*.whl' -o -name '*.tar.gz' | while read -r old; do
  echo "removing stale $(basename "$old")"; rm -f "$old"
done

for src in "$@"; do
  if [ -f "$src" ]; then
    echo "staging wheel $(basename "$src")"
    cp "$src" "$STAGE/"
  elif [ -d "$src" ]; then
    echo "building wheel from $src"
    "$PYTHON" -m pip wheel --no-deps -q -w "$STAGE" "$src"
  else
    echo "not a checkout or wheel: $src" >&2
    exit 1
  fi
done

echo
echo "staged for the next image build:"
find "$STAGE" -name '*.whl' -printf '  %f\n'
echo
echo "next:  scripts/forge-up.sh --build"
