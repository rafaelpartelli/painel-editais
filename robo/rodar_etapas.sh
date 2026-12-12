#!/usr/bin/env bash
# Robô de editais em etapas por região (serverrobo). Ordem: Sudeste, Nordeste, Sul, Centro-Oeste, Norte,
# depois a etapa nacional (contratos, preços e PCA). Cada etapa grava e envia seus dados ao Git assim que
# termina: se uma falhar, as demais seguem e o que já foi coletado não se perde.
#
# PRAZO: a rodada do Brasil inteiro precisa fechar dentro da noite. O tempo até o prazo (padrão 05:30)
# é repartido entre as etapas que faltam, e o que uma etapa não usa passa para as seguintes.
#
# Uso: robo/rodar_etapas.sh              (todas as etapas)
#      robo/rodar_etapas.sh NE S         (só estas; FASE3 = etapa nacional)
#      PRAZO=06:00 robo/rodar_etapas.sh  (muda o horário limite)
set -uo pipefail
cd "$(dirname "$0")/.."
export TZ=America/Sao_Paulo
exec 9>/tmp/editais_etapas.lock
flock -n 9 || { echo "Outra execução em andamento, saindo."; exit 0; }

PRAZO="${PRAZO:-05:30}"
agora=$(date +%s)
limite=$(date -d "today $PRAZO" +%s)
[ "$limite" -le "$agora" ] && limite=$(date -d "tomorrow $PRAZO" +%s)

ETAPAS=("$@")
[ ${#ETAPAS[@]} -eq 0 ] && ETAPAS=(SE NE S CO N FASE3)
falhas=(); puladas=()
inicio=$agora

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

total=${#ETAPAS[@]}; n=0
for e in "${ETAPAS[@]}"; do
  restantes=$((total - n)); n=$((n + 1))
  rest_min=$(( (limite - $(date +%s)) / 60 ))
  if [ "$rest_min" -lt 8 ]; then
    echo "=== etapa $e PULADA: faltam $rest_min min para o prazo $PRAZO ==="; puladas+=("$e"); continue
  fi
  parte=$(( rest_min / restantes ))                 # fatia justa do tempo que sobra
  [ "$e" = "FASE3" ] && parte=$rest_min              # a etapa nacional usa tudo o que restar
  echo "=== etapa $e: $(date '+%d/%m %H:%M:%S'), tempo disponível ${parte} min (prazo $PRAZO) ==="
  t0=$(date +%s)
  if [ "$e" = "FASE3" ]; then
    # a fase 3 recebe o orçamento de tempo (menos margem) e grava o ponto de retomada a cada subetapa
    ft=$(( parte - 3 )); [ "$ft" -lt 3 ] && ft=3
    timeout "$((parte + 2))m" python3 robo/coletar_editais.py --so-fase3 --tempo-fase3-min "$ft" || falhas+=("$e")
  else
    coleta=$(( parte * 7 / 10 )); [ "$coleta" -gt 75 ] && coleta=75; [ "$coleta" -lt 5 ] && coleta=5
    itens=$(( parte * 2 / 10 ));  [ "$itens"  -gt 20 ] && itens=20;  [ "$itens"  -lt 3 ] && itens=3
    timeout "$((parte + 5))m" python3 robo/coletar_editais.py --regiao "$e" --tempo-max-min "$coleta" --tempo-fase1-min "$itens" || falhas+=("$e")
  fi
  echo "[$e] levou $(( ($(date +%s) - t0) / 60 )) min"
  publicar "$e" || falhas+=("$e-push")
done

fim=$(date +%s)
echo "=== fim: $(date '+%d/%m/%Y %H:%M:%S'), rodada de $(( (fim - inicio) / 60 )) min (prazo $PRAZO) ==="
[ ${#puladas[@]} -gt 0 ] && echo "Etapas puladas por falta de tempo: ${puladas[*]}" >&2
if [ ${#falhas[@]} -gt 0 ]; then echo "Etapas com falha: ${falhas[*]}" >&2; exit 1; fi
[ ${#puladas[@]} -gt 0 ] && exit 1
exit 0
