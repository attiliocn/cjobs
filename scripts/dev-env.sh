#!/usr/bin/env bash
# Local development environment for cjobs.
#
# Uso:  source scripts/dev-env.sh   (bash ou zsh)
#
# Também funciona como symlink em qualquer pasta de trabalho, por exemplo:
#   mkdir -p ~/testing && ln -s <repo>/scripts/dev-env.sh ~/testing/init.sh
#   source ~/testing/init.sh
# Quando carregado via symlink, CJOBS_DEV_DIR (e o CJOBS_CONFIG default) aponta
# para a pasta onde o symlink está.
#
# Exporta:
#   CJOBS_REPO_ROOT  raiz do repositório (resolvida pelo arquivo real)
#   CJOBS_DEV_DIR    pasta local de trabalho (default: pasta do symlink, ou
#                    debug.gitignored/testing/ quando carregado direto do repo)
#   CJOBS_CONFIG     config.toml do perfil local (default: $CJOBS_DEV_DIR/config.toml)
# Define:
#   cjdev [args...]  -> `uv run --project <repo> --quiet cjobs`
#
# O config.toml é específico da máquina e não versionado; depois de um clone
# limpo crie-o com `cjdev init --config "$CJOBS_CONFIG"`.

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

# Caminho usado no source (pode ser um symlink) e caminho real do script.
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
