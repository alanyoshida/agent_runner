#!/bin/sh
# Prepara /workspace (cópia do repositório-alvo, git, OpenSpec) e inicia o servidor OpenCode.
set -eu

SEED=/seed
WS=/workspace

if [ ! -d "$WS/.git" ]; then
  echo "[orcspike] preparando workspace a partir de $SEED"
  # Copia o repositório-alvo sem caches locais.
  tar -C "$SEED" --exclude=__pycache__ --exclude=.pytest_cache -cf - . | tar -C "$WS" -xf -
  cd "$WS"
  git init -q -b main
  openspec init --tools opencode --no-animation . >/tmp/openspec-init.log 2>&1 || {
    echo "[orcspike] openspec init falhou:"; cat /tmp/openspec-init.log; exit 1; }
  git add -A
  git commit -q -m "chore: estado inicial do repositório-alvo"
  echo "[orcspike] workspace pronto: $(git rev-parse --short HEAD)"
fi

cd "$WS"
echo "[orcspike] iniciando opencode serve"
exec opencode serve --hostname 0.0.0.0 --port 4096
