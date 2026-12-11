#!/usr/bin/env bash
# Publica no repositorio os dados de uma etapa (usado pelo workflow). Uso: publicar_etapa.sh <etapa>
set -u
git add dados
if git diff --cached --quiet; then echo "[$1] sem mudancas nos dados."; exit 0; fi
git commit -q -m "dados: coleta PNCP etapa $1 $(TZ=America/Sao_Paulo date '+%d/%m/%Y %H:%M')"
for i in 1 2 3; do
  if git pull -q --rebase origin main && git push -q; then exit 0; fi
  echo "[$1] tentativa $i falhou, aguardando 5 segundos"; sleep 5
done
echo "[$1] nao foi possivel publicar os dados" >&2
exit 1
