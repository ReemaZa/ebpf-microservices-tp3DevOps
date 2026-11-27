# TP : Analyse des indicateurs de performance d'une chaîne de microservices avec eBPF


Mesure des indicateurs **RED** (Rate, Errors, Duration) d'une chaîne `order-api → pricing-engine` **sans aucun SDK d'observabilité** :
la télémétrie est extraite du noyau Linux par **Grafana Beyla (eBPF)**, exposée à Prometheus et visualisée dans Grafana.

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

## 1. Prérequis et environnement

Le TP s'appuie sur un **lab réutilisable** (dépôt séparé : [`devops-lab`](https://github.com/ReemaZa/devops-lab)) qui fournit un cluster
Kubernetes local (kind) + Prometheus + Grafana (chart Helm `kube-prometheus-stack` en configuration minimale). Les parties « cluster kind » et
« stack Prometheus/Grafana » du sujet sont donc factorisées dans ce lab : `make up` les recrée à l'identique sur n'importe quelle machine.

Environnement : Windows + Docker Desktop (backend WSL2) + Ubuntu WSL2, noyau Linux >= 5.15 avec BTF (`/sys/kernel/btf/vmlinux`).



## 2. Démarrage rapide

```bash
cd ~/dev/devops-lab && make up                 # lab (cluster + Prometheus + Grafana)
cd ~/dev/tp-ebpf-microservices
make all                                       # build + load dans kind + déploiement A/B + Beyla + dashboard
kubectl -n perf-lab port-forward svc/order-api 8080:80
curl -s -X POST localhost:8080/order -H 'content-type: application/json' \
     -d '{"customer_id":"c1","item":"book","quantity":2}'
```
- Grafana : http://localhost:3000 (admin / admin), dashboard **« TP eBPF - RED »**
- Prometheus : http://localhost:9090

## 3. Partie 1 : Déploiement de la chaîne applicative

`order-api` (A) valide la commande, attend 5 ms (traitement interne simulé) puis appelle `pricing-engine` (B) via un Service ClusterIP.
B est piloté par variables d'environnement (`ERROR_RATE`, `SLOW_RATE`, `BASE_LATENCY_MS`, `CPU_WORK_MS`…) : **les scénarios de panne ne modifient
jamais le code, seulement la configuration**. Aucun des deux services n'importe de bibliothèque d'observabilité.

Choix techniques notables :
- sondes **TCP** (et non HTTP) : des sondes HTTP seraient vues par eBPF comme du trafic réel et fausseraient Rate/Duration ;
- binaire Go **non strippé** : les uprobes eBPF ont besoin des symboles de fonctions ;
- k6 exécuté **dans le cluster, namespace `load`** : pas de goulot de `port-forward`, et générateur non instrumenté (hors de `perf-lab`).

| Pods et services `perf-lab` | Requête nominale `POST /order` |
|---|---|
| ![pods perf-lab](docs/screenshots/S04-pods-perf-lab.png) | ![curl](docs/screenshots/S05-curl-order.png) |

## 4. Partie 2 : Auto-instrumentation eBPF (Grafana Beyla)

Beyla est déployé en **DaemonSet** (`hostPID: true`, `privileged: true`) : un agent par nœud, qui attache des sondes eBPF
(kprobes sur la pile réseau du noyau, uprobes sur `net/http` pour Go) aux processus du namespace `perf-lab`, puis traduit les PID en
métadonnées Kubernetes grâce à un ClusterRole en lecture seule. Il expose des histogrammes OpenTelemetry au format Prometheus sur `:9090/metrics`,
scrapés via un `ServiceMonitor`.

Métriques obtenues sans toucher au code : `http_server_request_duration_seconds_*` (requêtes reçues par A et par B) et
`http_client_request_duration_seconds_*` (requêtes émises par A vers B).

> **Point d'attention (modèle de labels Prometheus)** : le sujet filtre sur `namespace="perf-lab"`. Or le label `namespace` ajouté par Prometheus désigne le
> namespace du **pod scrapé** (Beyla → `beyla-system`). Le namespace de l'application observée se trouve dans **`k8s_namespace_name`**,
> utilisé dans toutes nos requêtes.

| Beyla en exécution + logs | `/metrics` de Beyla | Cible Prometheus UP |
|---|---|---|
| ![beyla](docs/screenshots/S06-beyla-running.png) | ![metrics](docs/screenshots/S07-beyla-metrics.png) | ![target](docs/screenshots/S08-prom-target.png) |

## 5. Partie 3 : RED sous charge (50 RPS pendant 3 min)

Script k6 : `load/k6-order.js`, exécuteur `constant-arrival-rate` (**modèle de charge ouvert**) : le débit d'arrivée est imposé indépendamment de la
vitesse de réponse, ce qui reflète le trafic réel et permet de voir la saturation (voir partie 4).
Commandes : `make scenario-nominal && make load-nominal NAME=nominal`, puis `make scenario-errors && make load-nominal NAME=errors`.
Les sorties brutes de k6 sont versionnées dans `results/`.

### 5.1 Régime nominal

| Résumé k6 | Dashboard (Rate / Errors) |
|---|---|
| ![k6 nominal](docs/screenshots/S09-k6-nominal.png) | ![dashboard nominal](docs/screenshots/S10-dashboard-nominal.png) |

- **Rate** : ≈ 50 req/s pour `order-api` *et* `pricing-engine`. La courbe « A client (A→B) » se superpose à « B serveur » : tout appel émis par A est reçu par B.
- **Errors** : 0 %. Les panneaux « Errors » affichent *No data* : c'est normal, aucune série `5xx` n'existe tant qu'aucune erreur n'a eu lieu.
- **Duration** : moyenne ≈ 27 ms, p50 ≈ 27,5 ms, p95 ≈ 30 ms, p99 ≈ 31 ms (distribution très resserrée : aucun phénomène de queue).

#### Décomposition de la latence (moyennes, régime nominal)

`T_interne(A) = T_serveur(A) − T_client(A→B)`

| Mesure (eBPF) | Valeur |
|---|---|
| T_serveur(A) : durée totale vue par le serveur `order-api` | **27,2 ms** |
| T_client(A→B) : durée de l'appel émis par A vers B | **19,9 ms** |
| **T_interne(A)** = 27,2 − 19,9 | **≈ 7,3 ms** (5 ms injectés + ≈ 2,3 ms de surcoût : validation, JSON, boucle d'événements, résolution du timer) |
| T_serveur(B) | 19,6 ms (15 ms de base + gigue 0-3 ms + 1 ms CPU) |
| Surcoût réseau A↔B = T_client(A→B) − T_serveur(B) | ≈ 0,3 ms |

La soustraction est valable pour les **moyennes** (opérateur linéaire) mais **pas pour les percentiles**.

![décomposition](docs/screenshots/S11-decomposition.png)

**Vérification de la loi de Little** : `L = λ × W`. Mesuré (panneau `rate(_sum)`) : L(A) ≈ 1,36 et L(B) ≈ 0,985.
Calculé : 50 × 0,0272 = 1,36 et 50 × 0,0196 = 0,98. Les valeurs concordent.

**Validation croisée avec Prometheus** (sur toute la durée du test, `increase(...[3m])`) : moyenne ≈ 27,2 ms et p99 ≈ 30 ms, cohérentes avec k6 (client : 27,62 ms / 30,85 ms ; l'écart d'≈ 0,4 ms correspond au réseau et au client k6).

| p99 sur 3 min | Moyenne sur 3 min |
|---|---|
| ![p99](docs/screenshots/S20-prom-p99-nominal.png) | ![moyenne](docs/screenshots/S21-prom-mean-nominal.png) |

Consommation CPU de B en nominal : ![cpu nominal](docs/screenshots/S10b-cpu-nominal.png)
*(pas de limit CPU : la ligne « limit » et le panneau de throttling sont vides, c'est attendu ; ils n'existent qu'avec `limits.cpu`.)*

### 5.2 Injection de 10 % d'erreurs HTTP 500 sur `pricing-engine`

| Résumé k6 | Dashboard (Rate / Errors) |
|---|---|
| ![k6 erreurs](docs/screenshots/S09b-k6-errors.png) | ![erreurs](docs/screenshots/S12-errors-rate.png) |

| Source | % d'erreurs |
|---|---|
| k6 (client final) | 9,67 % (871 / 9001) |
| eBPF : `pricing-engine` (serveur, 5xx) | 9,39 % |
| eBPF : `order-api` (serveur, 502) | 9,42 % |
| eBPF : `order-api` en tant que client de B (5xx reçus) | 9,39 % |

Les écarts avec la consigne de 10 % relèvent de l'échantillonnage aléatoire (871 sur 9001 ≈ 1 écart-type sous 900 attendu).

**Comment les métriques client/serveur isolent le fautif.** Un 5xx sur `order-api` a deux origines possibles : un défaut *dans A* ou une erreur *reçue de B*.
Avec eBPF on dispose des deux points de vue : ici le taux de 5xx du serveur B (9,39 %), celui des appels sortants de A vers B (9,39 %) et celui du serveur A
(9,42 %) sont identiques ⇒ **l'erreur naît dans B** et A ne fait que la relayer (500 → 502). Si A avait des 5xx alors que ses appels sortants étaient en 2xx,
le défaut serait dans A. Le diagnostic prend quelques secondes, sans logs ni traces, et sans ligne d'instrumentation.

![durées pendant les erreurs](docs/screenshots/S12b-errors-duration.png)

Observation : les erreurs sont **plus rapides** que les succès (min k6 ≈ 7 ms contre ≈ 23 ms) : la moyenne baisse légèrement (26,7 ms) alors que le service est
dégradé. Autre point de méthode : les p95/p99 du dashboard (≈ 37 et ≈ 39 ms) dépassent ceux de k6 (31 et 32 ms) car `histogram_quantile` **interpole linéairement
à l'intérieur d'un bucket** (ici 30-40 ms) : la précision d'un percentile dépend de la finesse des buckets.

| Scénario appliqué | Console |
|---|---|
| nominal | ![scenario nominal](docs/screenshots/S22-scenario-nominal.png) |
| erreurs | ![scenario erreurs](docs/screenshots/S23-scenario-errors.png) |

## 6. Partie 4 : Tail latency et saturation CPU

### 6.1 Scénario 1 : latence de traîne (95 % des requêtes de B à 15 ms, 5 % à 600 ms)

Commandes : `make scenario-tail && make load-nominal NAME=tail` (50 RPS, 3 min, 9 001 requêtes, 0 % d'erreur).

| Résumé k6 | RATE / ERRORS |
|---|---|
| ![k6 tail](docs/screenshots/S13-k6-tail.png) | ![rate tail](docs/screenshots/S13b-tail-rate.png) |

![durées, décomposition, Little (tail)](docs/screenshots/S13c-tail-duration.png)

| Indicateur | k6 (client) | eBPF (A, serveur) |
|---|---|---|
| Moyenne | 58,58 ms | 59,0 ms |
| p50 | 27,62 ms | 27,7 ms |
| p90 | 30,05 ms | n/d |
| p95 | **610,17 ms** | **instable** : oscille entre ≈ 50 et ≈ 630 ms |
| p99 | 613,88 ms | ≈ 685 ms (lecture de la courbe) |

**Analyse (question 1).**
- La médiane reste à ≈ 28 ms : 95 % des requêtes sont rapides. Le p99 dépasse 600 ms car les requêtes lentes (≈ 5,3 % ici, déduit de la moyenne : (58,58 − 27,6)/(611 − 27,6)) occupent déjà le haut de la distribution.
- La **moyenne (≈ 58,6 ms) ne correspond à aucune requête réelle** : elle vaut seulement ≈ 2× le nominal, alors qu'**1 requête sur 20 est ≈ 22× plus lente** (611/27,6). Avec 20 appels indépendants par page, 1 − 0,95²⁰ ≈ 64 % des pages en subissent au moins un.
- Le **p95 est pile à la frontière** des 5 % : sur 9 001 requêtes, le rang 8 551 (0,95 × 9 001) dépasse le nombre de requêtes rapides (≈ 8 523), donc k6 renvoie 610 ms ; si la proportion de lentes avait été de 4,9 %, il aurait renvoyé ≈ 30 ms. D'où l'oscillation sur Grafana (fenêtres d'1 min de ≈ 3 000 requêtes, proportion de lentes variant autour de 5 %).
- L'écart entre le p99 Grafana (≈ 682 ms pour B) et k6 (614 ms) vient de l'**interpolation linéaire** de `histogram_quantile` dans le bucket 0,6-0,7 s : 0,6 + 0,1 × 0,81 ≈ 0,68 s.
- **Décomposition** : `T_serveur(A)` = 59,0 ms, `T_client(A→B)` = 53,8 ms (19,9 ms en nominal), `T_interne(A)` reste ≈ 7 ms sur le plateau : **toute la dégradation vient de B**. (La valeur « Mean 5,25 ms » de la légende inclut les points de bord, dont un négatif en fin de test : artefact de fenêtre glissante.)
- **Little** : 50 × 0,059 = 2,95 requêtes en vol, mesuré ≈ 3,0 (max 3,10).
- CPU de B ≈ 0,15 cœur, comme en nominal : la latence vient d'une attente simulée, pas de CPU.

![CPU tail](docs/screenshots/S13d-tail-cpu.png)

### 6.2 Scénario 2 : saturation CPU (`limits.cpu: 100m`) et rampe 10 → 150 RPS

Commandes : `make scenario-cpu && make load-ramp NAME=cpu` (paliers 10, 20, 30, 40, 60, 80, 100, 150 req/s, 90 s chacun, ≈ 12 min).
Le palier à 10 req/s a été ajouté (et ceux à 30 et 100) après avoir mesuré en nominal que B consomme ≈ 0,15-0,17 cœur à 50 req/s, soit ≈ 3,4 ms de CPU par requête : la capacité sous limit 100m est donc ≈ 30-35 req/s, et une rampe démarrant à 20 puis 40 aurait laissé le point d'inflexion entre deux paliers.

| Résumé k6 | RATE / ERRORS |
|---|---|
| ![k6 cpu](docs/screenshots/S14-k6-cpu.png) | ![rate cpu](docs/screenshots/S14b-cpu-rate-errors.png) |

| Durées | Décomposition et Little |
|---|---|
| ![durées cpu](docs/screenshots/S14c-cpu-duration.png) | ![little cpu](docs/screenshots/S14d-cpu-decomposition-little.png) |

![saturation cpu](docs/screenshots/S14e-cpu-saturation.png)

> **À faire avant le rendu : annoter la capture S14b ou S14c** (cercle sur le point d'inflexion, ≈ 22:36:30-22:37:30).

**Observations.**
1. **Débit** : B suit la consigne jusqu'à ≈ 30 req/s puis **plafonne à ≈ 35-37 req/s** (max 42 en fin de test), alors que A monte à 140 req/s. **Point d'inflexion ≈ 35 req/s** (lecture graphique, approximative : il se situe entre les paliers 30 et 40 req/s ; on ne peut pas le donner plus précisément avec des paliers de 90 s).
2. **CPU** : l'utilisation colle à la limite (0,1 cœur) et le **throttling CFS atteint ≈ 100 %** des périodes dès ≈ 22:35:45.
3. **Latence** : très faible jusqu'à 20 req/s, ≈ 0,6 s (p99) à 30 req/s, puis explosion vers **10 s** à ≈ 22:37:30. Les courbes eBPF se collent à 10 s : plafond du dernier bucket de l'histogramme (et timeout de A). k6 mesure, sur l'ensemble de la rampe (tous paliers confondus), p95 = 11,8 s et p99 = 16,0 s.
4. **Erreurs** : 72,17 % d'échecs côté k6 ; `order-api` : 76,8 % de 5xx en moyenne sur le graphique (100 % au max). **`pricing-engine` ne renvoie aucune erreur** et le panneau « A→B client » est vide : ce sont des **timeouts de A (504)** après 10 s d'attente. Le diagnostic vient de `T_client(A→B)` ≈ 10 s et du CPU de B saturé, pas d'un compteur de 5xx.
5. **File d'attente** : à 40 req/s pour une capacité de ≈ 35, la file grossit de 5 req/s ⇒ attente = t/7 s ⇒ 10 s au bout de ≈ 70 s, soit ≈ 22:37:36, conforme à la mesure.
6. **Loi de Little** : L(A) ≈ 140 req/s × 10 s ≈ 1 400, mesuré 1,44 K (k6 : 1 818 VUs max). L(B) ≈ 40 × 10 s ≈ 400, mesuré 419. Le débit plafonne, le temps de séjour explose, **le nombre de requêtes en vol explose**.
7. **Décomposition** : `T_serveur(A)` ≈ `T_client(A→B)` ≈ 5,3 s ⇒ A passe son temps à attendre B ; `T_interne(A)` oscille autour de 0 (parfois négatif) : artefact de la soustraction de moyennes glissantes en régime instable.

**Valeurs relevées aux paliers (info-bulles Grafana)**

| A à ≈ 20 req/s | A à ≈ 150 req/s | B à ≈ 20 req/s | B à ≈ 150 req/s |
|---|---|---|---|
| ![](docs/screenshots/S26-palier20-duree-A.png) | ![](docs/screenshots/S27-palier150-duree-A.png) | ![](docs/screenshots/S28-palier20-duree-B.png) | ![](docs/screenshots/S29-palier150-duree-B.png) |

**Limites de la mesure** : k6 a abandonné 1 667 itérations (limite de VUs/ressources du pod k6 ; 41 732 + 1 667 = 43 399, le total théorique de la rampe) ; les percentiles eBPF > 10 s sont plafonnés à 10 s.

| Scénario appliqué | Console |
|---|---|
| tail latency | ![scenario tail](docs/screenshots/S24-scenario-tail.png) |
| saturation CPU | ![scenario cpu](docs/screenshots/S25-scenario-cpu.png) |

## 7. Tableau comparatif

| Régime | RPS | Moyenne | p50 | p95 | p99 | % erreurs | Source |
|---|---|---|---|---|---|---|---|
| Nominal | 50,0 | 27,62 ms | 27,54 ms | 29,59 ms | 30,85 ms | 0 % | k6 |
| Nominal | 50 | 27,2 ms | 27,5 ms | 29,8 ms | ≈ 31 ms | 0 % | eBPF (A) |
| Erreurs 10 % | 50,0 | 27,07 ms | 28,8 ms | 31,26 ms | 32,3 ms | 9,67 % | k6 |
| Erreurs 10 % | 50 | 26,7 ms | 27,8 ms | 37,4 ms (*) | ≈ 39 ms (*) | 9,42 % | eBPF (A) |
| Tail latency (5 % à 600 ms) | 49,9 | 58,58 ms | 27,62 ms | 610,17 ms | 613,88 ms | 0 % | k6 |
| Tail latency | 50 | 59,0 ms | 27,7 ms | instable (50 ↔ 630 ms) (**) | ≈ 685 ms (*) | 0 % | eBPF (A) |
| Saturation CPU (limit 100m), rampe 10 → 150 | 57,2 (moyenne de la rampe) | 7,89 s | 10,01 s | 11,79 s | 16,03 s | 72,17 % | k6 (global) |
| Saturation CPU | B plafonne à ≈ 35-37 | n/d | n/d | ≥ 10 s (plafond) | ≥ 10 s (plafond) | A : 76,8 % de 5xx (504) | eBPF |
| Saturation : palier ≈ 20 RPS, avant l'inflexion (22:35:00) | 20 (consigne k6) | 28,2 ms | 27,7 ms | 37,1 ms (*) | 43,1 ms (*) | 0 % (aucun 5xx à ce stade) | eBPF (A) |
| Saturation : palier ≈ 150 RPS (22:43:30) | 150 (consigne k6) ; A mesuré ≤ 140 | 10,3 s | ≥ 10 s (plafond) | ≥ 10 s (plafond) | ≥ 10 s (plafond) | ≈ 87-100 % (lecture graphique) | eBPF (A) |
| Saturation : palier ≈ 20 RPS, service B (22:35:00) | 20 | 20,1 ms | 19,9 ms | 24,6 ms | 30 ms | 0 % | eBPF (B) |
| Saturation : palier ≈ 150 RPS, service B (22:43:45) | B ≈ 35-42 | 8,53 s | 4,49 s | ≥ 10 s (plafond) | ≥ 10 s (plafond) | 0 % (aucun 5xx de B) | eBPF (B) |

(*) approximation par interpolation dans le bucket (30-40 ms pour le scénario erreurs, 0,6-0,7 s pour le tail).
(**) le p95 est à la frontière des 5 % de requêtes lentes : il bascule d'un groupe à l'autre d'une minute à l'autre.

Valeurs des lignes « palier » : lues dans l'info-bulle Grafana (fenêtre glissante d'1 min) à 22:35:00 (palier ≈ 20 req/s) et 22:43:30 / 22:43:45 (palier 150 req/s) ; les paliers sont estimés à partir de l'heure de fin du test k6. Les moyennes (sum/count) sont exactes même au-delà de 10 s ; les percentiles sont plafonnés à 10 s. À 20 req/s, le p99 de A (43 ms) est déjà supérieur à celui du nominal (≈ 31 ms) : probablement l'effet du throttling CFS sur des rafales, avant même la saturation.

## 8. Structure du dépôt

```
apps/order-api        Service A (FastAPI)          apps/pricing-engine   Service B (Go)
k8s/                  manifestes (apps + beyla/)   load/                 script + job k6
grafana/              dashboard JSON               tools/                générateur de dashboard
scripts/              lanceur k6                   results/              sorties brutes de k6
docs/                 rapport + captures
```

Commandes utiles : `make help`.