#!/usr/bin/env python3
"""Génère grafana/red-dashboard.json (dashboard-as-code).

Pourquoi du code ? Un dashboard cliqué à la main est perdu si on recrée le cluster.
Ici il est versionné dans Git et rechargé automatiquement par Grafana (sidecar + ConfigMap).
Usage : python3 tools/gen_dashboard.py
"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
NS = 'k8s_namespace_name="perf-lab"'
SRV = "http_server_request_duration_seconds"
CLI = "http_client_request_duration_seconds"
A = 'service_name="order-api"'
B = 'service_name="pricing-engine"'

_id = 0


def panel(title, targets, unit="short", x=0, y=0, w=12, h=8, desc="", stack=False, max_=None):
    global _id
    _id += 1
    custom = {"lineWidth": 2, "fillOpacity": 10}
    if stack:
        custom["stacking"] = {"mode": "normal"}
    defaults = {"unit": unit, "custom": custom}
    if max_ is not None:
        defaults["max"] = max_
    return {
        "id": _id, "type": "timeseries", "title": title, "description": desc,
        "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["mean", "max"]},
                    "tooltip": {"mode": "multi"}},
        "targets": [{"refId": chr(65 + i), "datasource": DS, "expr": e, "legendFormat": l, "range": True}
                    for i, (e, l) in enumerate(targets)],
    }


def q(p, metric, sel):
    return f'histogram_quantile({p}, sum(rate({metric}_bucket{{{NS},{sel}}}[1m])) by (le))'


def mean(metric, sel):
    return (f'sum(rate({metric}_sum{{{NS},{sel}}}[1m])) / sum(rate({metric}_count{{{NS},{sel}}}[1m]))')


panels = [
    # ---- RATE
    panel("RATE - débit par service (req/s)",
          [(f'sum(rate({SRV}_count{{{NS}}}[1m])) by (service_name)', "{{service_name}}")],
          "reqps", 0, 0, 12, 8, "Débit entrant mesuré côté serveur par eBPF. A et B doivent être égaux si 1 appel A = 1 appel B."),
    panel("RATE - A→B vu côté client vs B vu côté serveur",
          [(f'sum(rate({CLI}_count{{{NS},{A}}}[1m]))', "A client (A→B)"),
           (f'sum(rate({SRV}_count{{{NS},{B}}}[1m]))', "B serveur")],
          "reqps", 12, 0, 12, 8, "Les deux courbes se superposent : l'appel émis par A est bien reçu par B."),
    # ---- ERRORS
    panel("ERRORS - % de réponses 5xx par service (serveur)",
          [(f'100 * sum(rate({SRV}_count{{{NS},http_response_status_code=~"5.."}}[1m])) by (service_name)'
            f' / sum(rate({SRV}_count{{{NS}}}[1m])) by (service_name)', "{{service_name}}")],
          "percent", 0, 8, 12, 8, "Si B a 10 % de 500, A en a ~10 % de 502 : l'erreur se propage."),
    panel("ERRORS - % de 5xx de A→B (client) : localise le fautif",
          [(f'100 * sum(rate({CLI}_count{{{NS},{A},http_response_status_code=~"5.."}}[1m]))'
            f' / sum(rate({CLI}_count{{{NS},{A}}}[1m]))', "A→B : 5xx reçus par A")],
          "percent", 12, 8, 12, 8, "Côté client de A on voit directement que l'erreur vient de l'aval (B), pas de A."),
    # ---- DURATION
    panel("DURATION - order-api (serveur) : moyenne, p50, p95, p99",
          [(mean(SRV, A), "moyenne"), (q(0.5, SRV, A), "p50"), (q(0.95, SRV, A), "p95"), (q(0.99, SRV, A), "p99")],
          "s", 0, 16, 12, 8, "Latence totale vue par le client de order-api."),
    panel("DURATION - pricing-engine (serveur) : moyenne, p50, p95, p99",
          [(mean(SRV, B), "moyenne"), (q(0.5, SRV, B), "p50"), (q(0.95, SRV, B), "p95"), (q(0.99, SRV, B), "p99")],
          "s", 12, 16, 12, 8),
    # ---- DECOMPOSITION
    panel("DÉCOMPOSITION (moyennes) : T_interne(A) = T_serveur(A) - T_client(A→B)",
          [(mean(SRV, A), "T_serveur(A)"),
           (mean(CLI, A), "T_client(A→B)"),
           (f'({mean(SRV, A)}) - ({mean(CLI, A)})', "T_interne(A)")],
          "s", 0, 24, 12, 8,
          "ATTENTION : valable pour les MOYENNES (linéaires). On ne soustrait pas des percentiles."),
    panel("LOI DE LITTLE : requêtes en cours L = λ × W (par service)",
          [(f'sum(rate({SRV}_sum{{{NS}}}[1m])) by (service_name)', "L {{service_name}}")],
          "short", 12, 24, 12, 8,
          "rate(sum des durées) = secondes de latence accumulées par seconde = nombre moyen de requêtes simultanées."),
    # ---- SATURATION
    panel("SATURATION - CPU de pricing-engine vs limit",
          [('sum(rate(container_cpu_usage_seconds_total{namespace="perf-lab",pod=~"pricing-engine.*",container="pricing-engine"}[1m]))', "CPU utilisé (cores)"),
           ('max(kube_pod_container_resource_limits{namespace="perf-lab",pod=~"pricing-engine.*",container="pricing-engine",resource="cpu"})', "limit (cores)")],
          "short", 0, 32, 12, 8),
    panel("SATURATION - % de périodes CFS throttlées (pricing-engine)",
          [('100 * sum(rate(container_cpu_cfs_throttled_periods_total{namespace="perf-lab",pod=~"pricing-engine.*",container="pricing-engine"}[1m]))'
            ' / sum(rate(container_cpu_cfs_periods_total{namespace="perf-lab",pod=~"pricing-engine.*",container="pricing-engine"}[1m]))', "% throttled")],
          "percent", 12, 32, 12, 8, "Le noyau gèle le conteneur dès que son quota CPU de 100 ms est consommé."),
]

dashboard = {
    "uid": "ebpf-red", "title": "TP eBPF - RED (order-api -> pricing-engine)",
    "tags": ["tp", "ebpf", "red"], "timezone": "browser", "schemaVersion": 39, "version": 1,
    "refresh": "10s", "time": {"from": "now-30m", "to": "now"},
    "panels": panels, "templating": {"list": []}, "annotations": {"list": []},
}

out = Path(__file__).resolve().parent.parent / "grafana" / "red-dashboard.json"
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"écrit : {out} ({len(panels)} panneaux)")
