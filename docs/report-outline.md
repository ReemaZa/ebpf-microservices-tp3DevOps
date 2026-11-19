# Plan du rapport (4 pages max)

1. **Architecture et rôle d'eBPF** (≈ 1 page) : schéma (draw.io / Excalidraw) : app -> syscalls/sockets -> kprobes/uprobes -> programmes eBPF -> ring buffer/maps -> Beyla (espace utilisateur) -> /metrics -> Prometheus -> Grafana.
2. **Tableau comparatif** (≈ 0,5 page) : RPS, moyenne, p50, p95, p99, % erreurs pour nominal / erreurs / tail / saturation.
3. **Décomposition de latence** (≈ 1 page) : T_serveur(A), T_client(A->B), T_interne(A) chiffrés + captures.
4. **Question 1** : tail latency et moyenne trompeuse (≈ 0,7 page).
5. **Question 2** : saturation CPU, point d'inflexion, file d'attente, loi de Little (≈ 0,8 page).
6. Isolation du service fautif avec les métriques client/serveur (≈ 0,3 page).
