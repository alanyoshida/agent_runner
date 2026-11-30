#!/bin/sh
# Carrega as regras da saída controlada de um Run (change add-declarative-flows, D8).
# O modelo das regras vem da fábrica, montado em /etc/orcstrator/egress.nft.tpl. Os dois endereços que mudam
# entre subidas são resolvidos aqui, a cada carga: o do LiteLLM (pelo nome na rede da fábrica) e o gateway
# da rede da fábrica, de onde chegam as conexões da fábrica à API do OpenCode do sandbox.
set -eu

TPL=/etc/orcstrator/egress.nft.tpl
litellm=""
for _ in 1 2 3 4 5 6 7 8 9 10; do
  litellm=$(getent hosts litellm | awk '{print $1}' | head -n 1)
  [ -n "$litellm" ] && break
  sleep 1
done
if [ -z "$litellm" ]; then
  echo "[saída] não encontrei o LiteLLM pelo nome 'litellm' na rede da fábrica" >&2
  exit 1
fi
apigw=$(ip -4 route show default | awk '{print $3}' | head -n 1)
if [ -z "$apigw" ]; then
  echo "[saída] sem rota padrão na rede da fábrica" >&2
  exit 1
fi
# Regras já valendo com o mesmo LiteLLM: não recarrega, para não zerar o registro dos destinos (os conjuntos
# contacted e blocked), que a fábrica lê no fim do Run.
if nft list chain inet orcstrator forward 2>/dev/null | grep -q "ip daddr $litellm tcp dport 4000 accept"; then
  echo "[saída] regras carregadas (já valendo; LiteLLM $litellm)"
  exit 0
fi
sed -e "s/@LITELLM@/$litellm/g" -e "s/@APIGW@/$apigw/g" "$TPL" | nft -f -
echo "[saída] regras carregadas (LiteLLM $litellm, fábrica $apigw)"
