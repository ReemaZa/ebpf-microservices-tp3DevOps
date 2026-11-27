# Rapport : Analyse des indicateurs de performance d'une chaîne de microservices avec eBPF

**Binôme** : <NOM 1>, <NOM 2> | **Dépôt** : https://github.com/ReemaZa/tp-ebpf-microservices
*(Brouillon complet avec vos mesures. Il reste à : dessiner le schéma d'architecture, annoter la capture S14 et **condenser à 4 pages** (ce brouillon dépasse la limite).)*

---

## 1. Architecture et rôle d'eBPF

> **À faire : dessiner le schéma (draw.io / Excalidraw) et l'insérer ici.** Contenu attendu : voir le schéma texte ci-dessous.

```
 k6 ──HTTP──▶ order-api (Python) ──HTTP──▶ pricing-engine (Go)
                 │ sockets (send/recv)            │ net/http (uprobes) + sockets
 ────────────────┼────────────────────────────────┼──────── ESPACE UTILISATEUR / NOYAU
            ┌────▼────────────────────────────────▼────┐
            │ Noyau Linux : pile TCP/sockets           │
            │  kprobes (fonctions du noyau)            │
            │  uprobes (fonctions de l'appli, ex. Go)  │
            │  → programmes eBPF (vérifiés, JIT)       │
            │  → maps / ring buffer                    │
            └───────────────────┬──────────────────────┘
                                ▼
              Beyla (DaemonSet, hostPID, privileged) + métadonnées K8s
                                ▼ /metrics :9090
                  Prometheus (ServiceMonitor) → Grafana
```

**Principe.** eBPF exécute de petits programmes dans le noyau Linux, après vérification statique (le *vérificateur* garantit l'absence de boucle infinie ou d'accès mémoire illégal) puis compilation JIT.
Ces programmes s'attachent à des points d'accroche : **kprobes** (fonctions du noyau, ici la pile réseau) et **uprobes** (fonctions d'un programme utilisateur, ici `net/http` de Go).
Ils écrivent leurs observations dans des maps / ring buffers lus par l'agent **Beyla** en espace utilisateur, qui reconstitue méthode, route, statut et durée de chaque requête HTTP, puis les agrège en histogrammes.
Aucun SDK n'est importé : `order-api` (Python) est observé via la pile réseau du noyau, `pricing-engine` (Go) via des uprobes plus précises.

**Déploiement.** DaemonSet (un agent par nœud, car il observe le noyau du nœud), `hostPID: true` (voir les processus des autres conteneurs), `privileged: true` (autoriser `bpf()`),
ClusterRole en lecture seule (traduire PID → pod/deployment/namespace). Prometheus découvre la cible via un `ServiceMonitor`.
Le noyau doit fournir BTF (`/sys/kernel/btf/vmlinux`) pour que les programmes s'adaptent à la version du noyau (CO-RE).

**Limites.** Visibilité réseau/HTTP seulement (pas la logique interne), privilèges élevés, noyau récent requis, trafic chiffré non lisible sans sondes TLS dédiées.

*Environnement : Windows + Docker Desktop (WSL2) + kind ; versions : à noter (`kind version`, `helm list -n monitoring`, image Beyla).*

## 2. Tableau comparatif des régimes

| Régime | RPS | Moyenne | p50 | p95 | p99 | % erreurs | Source |
|---|---|---|---|---|---|---|---|
| Nominal | 50,0 | 27,62 ms | 27,54 ms | 29,59 ms | 30,85 ms | 0 % | k6 |
| Nominal | 50 | 27,2 ms | 27,5 ms | 29,8 ms | ≈ 31 ms | 0 % | eBPF (A) |
| Erreurs 10 % | 50,0 | 27,07 ms | 28,8 ms | 31,26 ms | 32,3 ms | 9,67 % | k6 |
| Erreurs 10 % | 50 | 26,7 ms | 27,8 ms | 37,4 ms (*) | ≈ 39 ms (*) | 9,42 % | eBPF (A) |
| Tail latency (95 % 15 ms / 5 % 600 ms) | 49,9 | 58,58 ms | 27,62 ms | 610,17 ms | 613,88 ms | 0 % | k6 |
| Tail latency | 50 | 59,0 ms | 27,7 ms | instable (50 ↔ 630 ms) (**) | ≈ 685 ms (*) | 0 % | eBPF (A) |
| Saturation CPU (limit 100m, rampe 10 → 150) | 57,2 (moy.) | 7,89 s | 10,01 s | 11,79 s | 16,03 s | 72,17 % | k6 (global) |
| Saturation : B plafonne | ≈ 35-37 | n/d | n/d | ≥ 10 s (plafond) | ≥ 10 s (plafond) | A : 76,8 % de 5xx (timeouts 504) | eBPF |
| Saturation : palier ≈ 20 RPS, avant l'inflexion (22:35:00) | 20 (consigne k6) | 28,2 ms | 27,7 ms | 37,1 ms (*) | 43,1 ms (*) | 0 % (aucun 5xx à ce stade) | eBPF (A) |
| Saturation : palier ≈ 150 RPS (22:43:30) | 150 (consigne k6) ; A mesuré ≤ 140 | 10,3 s | ≥ 10 s (plafond) | ≥ 10 s (plafond) | ≥ 10 s (plafond) | ≈ 87-100 % (lecture graphique) | eBPF (A) |
| Saturation : palier ≈ 20 RPS, service B (22:35:00) | 20 | 20,1 ms | 19,9 ms | 24,6 ms | 30 ms | 0 % | eBPF (B) |
| Saturation : palier ≈ 150 RPS, service B (22:43:45) | B ≈ 35-42 | 8,53 s | 4,49 s | ≥ 10 s (plafond) | ≥ 10 s (plafond) | 0 % (aucun 5xx de B) | eBPF (B) |

(*) `histogram_quantile` interpole linéairement dans le bucket (30-40 ms pour les erreurs ; 0,6-0,7 s pour le tail) : estimation. (**) p95 pile sur la frontière des 5 % de requêtes lentes : bascule d'un groupe à l'autre. k6 mesure côté client (réseau inclus), eBPF côté serveur.
Les erreurs étant plus rapides que les succès (min ≈ 7 ms contre ≈ 23 ms), la moyenne baisse alors que le service est dégradé.

*Captures : S09 (k6 nominal), S10 (dashboard nominal), S09b (k6 erreurs), S12 (dashboard erreurs).*

## 3. Décomposition de la latence et propagation des erreurs

`T_interne(A) = T_serveur(A) − T_client(A→B)` (régime nominal, moyennes mesurées par eBPF) :

| Mesure | Valeur |
|---|---|
| T_serveur(A) | 27,2 ms |
| T_client(A→B) | 19,9 ms |
| **T_interne(A)** | **≈ 7,3 ms** (5 ms injectés + ≈ 2,3 ms de surcoût logiciel) |
| T_serveur(B) | 19,6 ms (15 ms + gigue 0-3 ms + 1 ms CPU) |
| Surcoût réseau A↔B = T_client − T_serveur(B) | ≈ 0,3 ms |

Le temps de A↔B réseau est négligeable (cluster local) : la latence se partage entre ≈ 7 ms **dans A** et ≈ 20 ms **dans B**.
La soustraction n'est valable que pour les **moyennes** (linéaires) : p99(A) − p99(A→B) n'est pas le p99 du temps interne, car les requêtes les plus lentes de A ne sont pas nécessairement celles de B. Une décomposition fine des queues exige des traces par requête.

**Loi de Little (vérification).** L = λ × W : mesuré L(A) ≈ 1,36 / L(B) ≈ 0,985 ; calculé 50 × 0,0272 = 1,36 / 50 × 0,0196 = 0,98. Concordance parfaite (`rate(_sum)` = secondes de latence cumulées par seconde = L).

**Propagation des erreurs (B → A) et isolation du fautif.** Avec 10 % de HTTP 500 injectés dans B :
5xx du serveur B = 9,39 %, 5xx reçus par A dans ses appels sortants = 9,39 %, 502 renvoyés par le serveur A = 9,42 % (k6 : 9,67 %).
Un 5xx sur A peut venir de A lui-même ou de B ; les métriques **client** (de A) et **serveur** (de B) permettent de trancher immédiatement :
taux identiques sur les trois points ⇒ l'erreur naît dans B et A la relaie (500 → 502) ; si A avait des 5xx avec des appels sortants en 2xx, le défaut serait dans A.
Le diagnostic se fait en quelques secondes, sans logs ni traces et sans instrumentation du code.

*Captures : S11 (décomposition), S12 / S12b (erreurs).*

## 4. Question d'analyse 1 : tail latency

Mesures (50 RPS, 3 min, 9 001 requêtes, 0 % d'erreur) : moyenne **58,58 ms**, p50 **27,62 ms**, p95 **610,17 ms**, p99 **613,88 ms** (k6) ; côté eBPF (A) : moyenne 59,0 ms, p50 27,7 ms, p99 ≈ 685 ms, p95 instable.

**Pourquoi p50 ≈ 28 ms et p99 > 600 ms ?** Le p50 est la valeur sous laquelle se trouvent 50 % des requêtes : 95 % étant rapides, la médiane est dans le groupe rapide. Le p99 est la valeur sous laquelle se trouvent 99 % des requêtes : les requêtes lentes (≈ 5,3 % ici, déduit de la moyenne) occupent déjà le haut de la distribution, donc le 99ᵉ centile tombe dans le groupe lent. Sur 9 001 requêtes, le rang du p95 (8 551) dépasse le nombre de requêtes rapides (≈ 8 523) : il est donc dans le groupe lent ; avec 4,9 % de lentes il aurait valu ≈ 30 ms (p95 sur la frontière, d'où ses oscillations sur Grafana).

**Pourquoi la moyenne masque la dégradation ?** Moyenne = 0,947 × 27,6 + 0,053 × 611 ≈ 58,5 ms : ≈ 2× le nominal, alors qu'**1 requête sur 20 est ≈ 22× plus lente** (611/27,6). Aucune requête ne dure 58 ms. Avec 20 appels indépendants par page, 1 − 0,95²⁰ ≈ 64 % des pages subissent au moins une requête lente. D'où des SLO sur les percentiles.

**Localisation** : `T_client(A→B)` passe de 19,9 à 53,8 ms tandis que `T_interne(A)` reste ≈ 7 ms : la queue est dans B. **Précision de mesure** : le p99 eBPF (≈ 682 ms pour B) dépasse celui de k6 (614 ms) car `histogram_quantile` interpole linéairement dans le bucket 0,6-0,7 s.
*Captures : S13, S13b, S13c.*

## 5. Question d'analyse 2 : saturation CPU et point d'inflexion

Configuration : `limits.cpu: 100m` sur B ; rampe 10 → 20 → 30 → 40 → 60 → 80 → 100 → 150 req/s (90 s par palier).

- **Coût CPU mesuré** : en nominal B consomme ≈ 0,15-0,17 cœur à 50 req/s, soit ≈ 3-3,4 ms par requête (runtime Go, HTTP, éventuel surcoût des sondes). Capacité théorique sous 0,1 cœur : ≈ 30-33 req/s.
- **Point d'inflexion mesuré** : le débit de B plafonne à ≈ **35-37 req/s** (lecture graphique, entre les paliers 30 et 40), alors que A atteint 140 req/s. Au même moment le CPU colle à la limite (0,1 cœur) et le throttling CFS atteint ≈ 100 % des périodes (≈ 22:35:45).
- **Mécanisme (CFS)** : 10 ms de CPU par période de 100 ms ; quota épuisé ⇒ conteneur gelé jusqu'à la période suivante (jusqu'à ≈ 90 ms).
- **File d'attente** : à 40 req/s pour μ ≈ 35, la file grossit de 5 req/s ; une nouvelle requête attend t/7 s, soit 10 s au bout de ≈ 70 s (≈ 22:37:36), ce qui correspond au décrochage observé vers 22:37:30. Modèle M/M/1 : W = 1/(μ − λ) → ∞ quand λ → μ (0,2 s à 30 req/s, 1 s à 34 req/s, 10 s à 34,9 req/s) : croissance explosive.
- **Loi de Little** : L = λ × W. Le débit plafonne, W explose (≈ 10 s, timeout de A), donc L explose : 140 × 10 ≈ 1 400 requêtes simultanées, mesuré **1,44 K** ; pour B ≈ 40 × 10 ≈ 400, mesuré **419**.
- **Conséquences** : 72,17 % d'échecs côté k6 ; `order-api` : 76,8 % de 5xx (moyenne du graphique), tous des **timeouts 504** de A après 10 s : `pricing-engine` ne renvoie aucune erreur et le panneau d'erreurs A→B est vide. Le diagnostic repose sur `T_client(A→B)` ≈ 10 s et le CPU saturé de B, pas sur un compteur de 5xx.
- **Limites** : les percentiles eBPF > 10 s sont plafonnés à 10 s (dernier bucket) ; k6 mesure, sur l'ensemble de la rampe (tous paliers confondus), p95 = 11,8 s et p99 = 16,0 s. `T_interne(A)` n'est pas interprétable en régime instable (valeurs négatives). k6 a abandonné 1 667 itérations (41 732 + 1 667 = 43 399, total théorique de la rampe).
- **Remèdes** : augmenter la limit / répliquer B (HPA), réduire le coût CPU par requête, timeouts cohérents, *load shedding* / backpressure.
- **Valeurs aux paliers** : à ≈ 20 req/s (avant l'inflexion) A a une moyenne de 28,2 ms et un p99 de 43,1 ms, B 20,1 ms et 30 ms ; à 150 req/s la moyenne de A atteint 10,3 s et celle de B 8,53 s (p50 de B ≈ 4,5 s) : les percentiles élevés sont plafonnés à 10 s. B est donc le goulot, A attend B.
*Captures : S14 (annotée), S14b à S14e, S26 à S29.*

## 6. Conclusion
*(à rédiger : 5 lignes sur ce que l'approche eBPF apporte et ses limites, et sur la valeur du lab réutilisable : IaC, reproductibilité.)*