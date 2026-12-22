#!/usr/bin/env bash
# Local development environment for cjobs.
#
# Usage:  source /path/to/cjobs/scripts/dev-env.sh   (bash or zsh)
#
# Exports:
#   CJOBS_REPO_ROOT  repository root
#   CJOBS_DEV_DIR    local working directory (default: current directory)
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

if [ -n "${ZSH_VERSION:-}" ]; then
    _cjobs_src="${(%):-%N}"
else
    _cjobs_src="${BASH_SOURCE[0]}"
fi

_cjobs_script_dir="$(cd "$(dirname "$_cjobs_src")" && pwd -P)"
export CJOBS_REPO_ROOT="$(cd "$_cjobs_script_dir/.." && pwd -P)"
export CJOBS_DEV_DIR="${CJOBS_DEV_DIR:-$(pwd -P)}"
export CJOBS_CONFIG="${CJOBS_CONFIG:-$CJOBS_DEV_DIR/config.toml}"
unset _cjobs_src _cjobs_script_dir _cjobs_sourced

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
