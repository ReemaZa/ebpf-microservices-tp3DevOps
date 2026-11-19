# TP : Analyse des indicateurs de performance d'une chaîne de microservices avec eBPF

> Binôme : **<NOM 1>**, **<NOM 2>** : 5e année Génie Logiciel, spécialité Ingénierie DevOps

Mesure des indicateurs **RED** (Rate, Errors, Duration) d'une chaîne `order-api → pricing-engine` **sans aucun SDK d'observabilité** :
la télémétrie est extraite du noyau Linux par **Grafana Beyla (eBPF)**.

```mermaid
flowchart LR
  K6[k6 - namespace load] -->|POST /order| A[order-api - Python/FastAPI]
  A -->|GET /price| B[pricing-engine - Go]
  subgraph Noeud Linux
    EBPF[[sondes eBPF : kprobes + uprobes]]
  end
  A -.observé.-> EBPF
  B -.observé.-> EBPF
  EBPF --> BEYLA[Beyla DaemonSet :9090/metrics]
  BEYLA --> PROM[Prometheus] --> GRAF[Grafana]
```

## Prérequis
Le lab réutilisable [`devops-lab`](https://github.com/<VOTRE_USER>/devops-lab) doit tourner (`make up`). Noyau Linux >= 5.15 avec BTF (`make check` dans le lab).

## Démarrage
```bash
make all          # build + load dans kind + déploiement A/B + Beyla + dashboard
make status
curl -s -X POST localhost:8080/order -H 'content-type: application/json' \
     -d '{"customer_id":"c1","item":"book","quantity":2}'   # après: kubectl -n perf-lab port-forward svc/order-api 8080:80
```

## Scénarios
| Commande | Effet |
|---|---|
| `make scenario-nominal` + `make load-nominal NAME=nominal` | 50 RPS, 3 min, aucune panne |
| `make scenario-errors` + `make load-nominal NAME=errors` | 10 % de HTTP 500 sur B |
| `make scenario-tail` + `make load-nominal NAME=tail` | 95 % à 15 ms / 5 % à 600 ms |
| `make scenario-cpu` + `make load-ramp NAME=cpu` | limit CPU 100m + rampe 20 → 150 RPS |

Les résumés k6 sont enregistrés dans `results/`. Le dashboard est `grafana/red-dashboard.json` (généré par `tools/gen_dashboard.py`).

## Résultats
*(à compléter : tableau comparatif et captures : voir `docs/screenshots/`)*

| Régime | RPS | moyenne | p50 | p95 | p99 | % erreurs |
|---|---|---|---|---|---|---|
| Nominal | | | | | | |
| Erreurs 10 % | | | | | | |
| Tail latency | | | | | | |
| Saturation CPU | | | | | | |

## Structure
```
apps/order-api        Service A (FastAPI)          apps/pricing-engine   Service B (Go)
k8s/                  manifestes (apps + beyla/)   load/                 script + job k6
grafana/              dashboard JSON               tools/                générateur de dashboard
scripts/              lanceur k6                   results/              sorties k6
docs/                 rapport + captures
```
