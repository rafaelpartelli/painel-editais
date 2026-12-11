#!/usr/bin/env bash
# Robô de editais em etapas por região (serverrobo). Ordem: Sudeste, Nordeste, Sul, Centro-Oeste, Norte,
# depois a etapa nacional (contratos, preços e PCA). Cada etapa grava e envia seus dados ao Git assim que
# termina: se uma falhar, as demais seguem e o que já foi coletado não se perde.
# Uso: robo/rodar_etapas.sh            (todas as etapas)
#      robo/rodar_etapas.sh NE S       (só estas regiões; use FASE3 para a etapa nacional)
set -uo pipefail
cd "$(dirname "$0")/.."
export TZ=America/Sao_Paulo
exec 9>/tmp/editais_etapas.lock
flock -n 9 || { echo "Outra execução em andamento, saindo."; exit 0; }

ETAPAS=("$@")
[ ${#ETAPAS[@]} -eq 0 ] && ETAPAS=(SE NE S CO N FASE3)
falhas=()

publicar() {
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 0
  git add dados
  if git diff --cached --quiet; then echo "[$1] sem mudanças nos dados."; return 0; fi
  git commit -q -m "dados: coleta PNCP etapa $1 $(date '+%d/%m/%Y %H:%M')"
  for i in 1 2 3; do
    if git pull -q --rebase origin main && git push -q; then return 0; fi
    echo "[$1] push falhou (tentativa $i), aguardando 5 s"; sleep 5
  done
  echo "[$1] não foi possível publicar" >&2; return 1
}

for e in "${ETAPAS[@]}"; do
  echo "=== etapa $e: $(date '+%d/%m/%Y %H:%M:%S') ==="
  if [ "$e" = "FASE3" ]; then
    timeout 90m python3 robo/coletar_editais.py --so-fase3 || falhas+=("$e")
  else
    timeout 60m python3 robo/coletar_editais.py --regiao "$e" || falhas+=("$e")
  fi
  publicar "$e" || falhas+=("$e-push")
done

echo "=== fim: $(date '+%d/%m/%Y %H:%M:%S') ==="
if [ ${#falhas[@]} -gt 0 ]; then echo "Etapas com falha: ${falhas[*]}" >&2; exit 1; fi
