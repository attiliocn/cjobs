#!/usr/bin/env bash
# Local development environment for cjobs.
#
# Usage:  source scripts/dev-env.sh   (bash or zsh)
#
# It also works when symlinked into any working directory, for example:
#   mkdir -p ~/testing && ln -s <repo>/scripts/dev-env.sh ~/testing/init.sh
#   source ~/testing/init.sh
# When loaded through a symlink, CJOBS_DEV_DIR (and the default CJOBS_CONFIG)
# points to the directory containing the symlink.
#
# Exports:
#   CJOBS_REPO_ROOT  repository root (resolved from the real script path)
#   CJOBS_DEV_DIR    local working directory (default: symlink directory, or
#                    debug.gitignored/testing/ when sourced from the repo)
#   CJOBS_CONFIG     config.toml path (default: $CJOBS_DEV_DIR/config.toml)
# Defines:
#   cjdev [args...]  -> `uv run --project <repo> --quiet cjobs`
#
# The config.toml is machine-specific and untracked; after a fresh clone
# create it with `cjdev init --config "$CJOBS_CONFIG"`.

_cjobs_sourced=0
if [ -n "${ZSH_VERSION:-}" ]; then
    case "${ZSH_EVAL_CONTEXT:-}" in
        *file*) _cjobs_sourced=1 ;;
    esac
elif [ -n "${BASH_VERSION:-}" ]; then
    if [ "${BASH_SOURCE[0]}" != "$0" ]; then
        _cjobs_sourced=1
    fi
fi

if [ "$_cjobs_sourced" -ne 1 ]; then
    echo "This script must be loaded with: source $0" >&2
    unset _cjobs_sourced
    exit 1
fi

# Path used in the source call (may be a symlink) and real script path.
if [ -n "${ZSH_VERSION:-}" ]; then
    _cjobs_src="${(%):-%N}"
else
    _cjobs_src="${BASH_SOURCE[0]}"
fi

_cjobs_resolve_real() {
    local target="$1" dir link target_dir
    while [ -L "$target" ]; do
        dir="$(cd "$(dirname "$target")" && pwd -P)"
        link="$(readlink "$target")"
        case "$link" in
            /*) target="$link" ;;
            *) target="$dir/$link" ;;
        esac
    done
    target_dir="$(cd "$(dirname "$target")" && pwd -P)"
    printf '%s/%s' "$target_dir" "$(basename "$target")"
}

_cjobs_real="$(_cjobs_resolve_real "$_cjobs_src")"
_cjobs_real_dir="$(cd "$(dirname "$_cjobs_real")" && pwd -P)"
export CJOBS_REPO_ROOT="$(cd "$_cjobs_real_dir/.." && pwd -P)"

if [ -L "$_cjobs_src" ]; then
    _cjobs_dev_default="$(cd "$(dirname "$_cjobs_src")" && pwd -P)"
else
    _cjobs_dev_default="$CJOBS_REPO_ROOT/debug.gitignored/testing"
fi

export CJOBS_DEV_DIR="${CJOBS_DEV_DIR:-$_cjobs_dev_default}"
export CJOBS_CONFIG="${CJOBS_CONFIG:-$CJOBS_DEV_DIR/config.toml}"
unset -f _cjobs_resolve_real
unset _cjobs_src _cjobs_real _cjobs_real_dir _cjobs_dev_default _cjobs_sourced

# An older version created an alias; in interactive shells an alias takes
# precedence over a function and would keep calling the old command.
unalias cjdev 2>/dev/null || true

if ! command -v uv >/dev/null 2>&1; then
    echo "warning: 'uv' not found in PATH; cjdev will not work." >&2
    echo "         install it from: https://docs.astral.sh/uv/getting-started/installation/" >&2
fi

if [ ! -f "$CJOBS_CONFIG" ]; then
    echo "warning: config not found at $CJOBS_CONFIG" >&2
    echo "         create it with: cjdev init --config \"$CJOBS_CONFIG\"" >&2
fi

# Function (not alias) so it also works in scripts, pipes, and subshells.
cjdev() {
    uv run --project "$CJOBS_REPO_ROOT" --quiet cjobs "$@"
}

if [[ $- == *i* ]]; then
    echo "cjobs dev env ready: CJOBS_CONFIG=$CJOBS_CONFIG"
    echo "usage: cjdev --help"
fi
