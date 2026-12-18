#!/usr/bin/env bash
# Local development environment for cjobs.
#
# Uso:  source scripts/dev-env.sh   (bash ou zsh)
#
# Exporta:
#   CJOBS_REPO_ROOT  raiz do repositório
#   CJOBS_DEV_DIR    pasta local ignorada pelo git (default: debug.gitignored/testing)
#   CJOBS_CONFIG     config.toml do perfil local (default: $CJOBS_DEV_DIR/config.toml)
# Define:
#   cjdev [args...]  -> `uv run --project <repo> --quiet cjobs`
#
# O config.toml é específico da máquina e continua não versionado em
# debug.gitignored/testing/; depois de um clone limpo crie-o com `cjdev init`.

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
    echo "Este script precisa ser carregado com: source $0" >&2
    unset _cjobs_sourced
    exit 1
fi

if [ -n "${ZSH_VERSION:-}" ]; then
    _cjobs_script_dir="$(cd "$(dirname "${(%):-%N}")" && pwd)"
else
    _cjobs_script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

export CJOBS_REPO_ROOT="$(cd "$_cjobs_script_dir/.." && pwd)"
export CJOBS_DEV_DIR="${CJOBS_DEV_DIR:-$CJOBS_REPO_ROOT/debug.gitignored/testing}"
export CJOBS_CONFIG="${CJOBS_CONFIG:-$CJOBS_DEV_DIR/config.toml}"
unset _cjobs_script_dir _cjobs_sourced

# A versão antiga criava um alias; em shells interativos o alias tem precedência
# sobre a função e continuaria chamando o comando antigo.
unalias cjdev 2>/dev/null || true

if ! command -v uv >/dev/null 2>&1; then
    echo "aviso: 'uv' não encontrado no PATH; cjdev não vai funcionar." >&2
    echo "       instale com: https://docs.astral.sh/uv/getting-started/installation/" >&2
fi

if [ ! -f "$CJOBS_CONFIG" ]; then
    echo "aviso: config não encontrado em $CJOBS_CONFIG" >&2
    echo "       crie com: cjdev init --config \"$CJOBS_CONFIG\"" >&2
fi

# Função (e não alias) para funcionar também em scripts/pipe e em subshells.
cjdev() {
    uv run --project "$CJOBS_REPO_ROOT" --quiet cjobs "$@"
}

if [[ $- == *i* ]]; then
    echo "cjobs dev env pronto: CJOBS_CONFIG=$CJOBS_CONFIG"
    echo "use: cjdev --help"
fi
