#!/bin/sh
# /workspace é um clone do repositório-alvo, feito no host pela fábrica (já com git e OpenSpec).
# Aqui só se garantem os comandos opsx-* do OpenCode, fora dos commits, e sobe o servidor.
set -eu

WS=/workspace
cd "$WS"

if [ ! -d .git ]; then
  echo "[factory] /workspace não é um repositório git"; exit 1
fi

if [ ! -f .opencode/commands/opsx-propose.md ]; then
  echo "[factory] gerando os comandos do OpenSpec para o OpenCode"
  openspec init --tools opencode --no-animation . >/tmp/openspec-init.log 2>&1 || {
    echo "[factory] openspec init falhou:"; cat /tmp/openspec-init.log; exit 1; }
  # Os arquivos gerados são ferramenta do sandbox, não conteúdo do repositório: ficam fora dos commits.
  {
    echo "# gerado pela fábrica (sandbox)"
    echo "/.opencode/commands/opsx-*"
    echo "/.opencode/skills/openspec-*/"
  } >> .git/info/exclude
fi

echo "[factory] iniciando opencode serve em $(git rev-parse --abbrev-ref HEAD)@$(git rev-parse --short HEAD)"
exec opencode serve --hostname 0.0.0.0 --port 4096
