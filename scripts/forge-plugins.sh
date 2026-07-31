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
  PYTHON="$(command -v python3 || true)"
fi

# Falling back to Docker is not a nicety: the documented way to stand this
# stack up is "clone the two repos and run the helpers", and a host that has
# Docker frequently has no pip at all (Debian/Ubuntu ship python3 without
# it). Requiring `apt install python3-pip` to build a wheel that is only
# ever consumed by a container image is a host dependency for nothing.
USE_DOCKER=0
if [ -z "$PYTHON" ] || ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
  if command -v docker >/dev/null 2>&1; then
    USE_DOCKER=1
    echo "no local python with pip — building wheels in a container instead"
  else
    echo "need either a python with pip or docker to build a plugin wheel" >&2
    exit 1
  fi
fi

# Build inside the same Python the image uses, writing as the invoking user
# so the staged wheel is not left root-owned.
build_wheel() {  # build_wheel <checkout-dir> <stage-dir>
  local src stage
  src="$(readlink -f "$1")"; stage="$(readlink -f "$2")"
  if [ "$USE_DOCKER" -eq 1 ]; then
    # The checkout is mounted read-only and copied inside the container
    # before building: setuptools writes .egg-info next to the sources, so
    # building in place would both fail on a read-only mount and leave
    # build artefacts (possibly root-owned) in someone's git checkout.
    docker run --rm -u "$(id -u):$(id -g)" \
      -v "$src":/src:ro -v "$stage":/out \
      -e PIP_ROOT_USER_ACTION=ignore -e HOME=/tmp \
      python:3.12-slim \
      sh -c 'cp -r /src /tmp/build && pip wheel --no-deps -q -w /out /tmp/build'
  else
    "$PYTHON" -m pip wheel --no-deps -q -w "$stage" "$src"
  fi
}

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
    build_wheel "$src" "$STAGE"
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
