#!/usr/bin/env bash
# Usage: scripts/run-k6.sh <nom-du-test> <constant|ramp> [RATE] [DURATION]
# Exemple: scripts/run-k6.sh nominal constant 50 3m
set -euo pipefail
NAME=${1:?nom du test}; export MODE=${2:-constant}; export RATE=${3:-50}; export DURATION=${4:-3m}
cd "$(dirname "$0")/.."
mkdir -p results
OUT="results/${NAME}-$(date +%Y%m%d-%H%M%S).txt"

kubectl -n load delete job k6 --ignore-not-found
kubectl -n load create configmap k6-script --from-file=load/k6-order.js --dry-run=client -o yaml | kubectl apply -f -
envsubst < load/k6-job.yaml | kubectl apply -f -

echo ">>> DEBUT du test '${NAME}' : $(date -Is)   (notez l'heure pour régler la plage de temps Grafana)"
until kubectl -n load logs job/k6 >/dev/null 2>&1; do sleep 2; done
kubectl -n load logs -f job/k6 | tee "$OUT"
echo ">>> FIN : $(date -Is)  -> résumé enregistré dans $OUT" | tee -a "$OUT"
