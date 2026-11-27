CLUSTER ?= lab
IMG_A   := order-api:0.1.0
IMG_B   := pricing-engine:0.1.0
NS      := perf-lab

.PHONY: help build load-images deploy beyla dashboard all status metrics \
	    scenario-nominal scenario-errors scenario-tail scenario-cpu scenario-cpu-off \
	    load-nominal load-ramp clean

help: ## Liste les commandes
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

build: ## Construit les 2 images Docker
	docker build -t $(IMG_A) apps/order-api
	docker build -t $(IMG_B) apps/pricing-engine

load-images: ## Copie les images dans le cluster kind (il n'a pas accès à Docker Desktop)
	kind load docker-image $(IMG_A) $(IMG_B) --name $(CLUSTER)

deploy: ## Déploie les microservices A et B
	kubectl apply -f k8s/00-namespace.yaml -f k8s/10-pricing-engine.yaml -f k8s/20-order-api.yaml
	kubectl -n $(NS) rollout status deploy/pricing-engine deploy/order-api --timeout=120s

beyla: ## Déploie Beyla (DaemonSet + ServiceMonitor)
	kubectl apply -f k8s/beyla/beyla.yaml
	kubectl -n beyla-system rollout status ds/beyla --timeout=120s

dashboard: ## (Re)génère et charge le dashboard Grafana
	python3 tools/gen_dashboard.py
	kubectl -n monitoring create configmap ebpf-red-dashboard --from-file=grafana/red-dashboard.json --dry-run=client -o yaml \
	    | kubectl label --local -f - grafana_dashboard=1 -o yaml | kubectl apply -f -

all: build load-images deploy beyla dashboard ## Tout d'un coup (le lab doit déjà tourner : cd ../devops-lab && make up)

status: ## État des pods
	kubectl get pods -A | grep -E 'NAME|perf-lab|beyla|monitoring|load'

metrics: ## Aperçu des métriques Beyla (via port-forward temporaire)
	@kubectl -n beyla-system port-forward ds/beyla 9090:9090 >/dev/null 2>&1 & PF=$$!; sleep 3; \
	curl -s localhost:9090/metrics | grep -E '^(http_server|http_client)_request_duration_seconds_(count|sum)' | head -20; kill $$PF

# ---- Scénarios : on ne change QUE la configuration, jamais le code (principe DevOps) ----
scenario-nominal: ## Régime nominal : pas d'erreur, pas de lenteur, pas de limit CPU
	kubectl -n $(NS) set env deploy/pricing-engine ERROR_RATE=0 SLOW_RATE=0 BASE_LATENCY_MS=15 CPU_WORK_MS=1
	kubectl -n $(NS) patch deploy/pricing-engine --type=strategic -p '{"spec":{"template":{"spec":{"containers":[{"name":"pricing-engine","resources":{"limits":null}}]}}}}'
	kubectl -n $(NS) rollout status deploy/pricing-engine --timeout=120s

scenario-errors: ## 10 % d'erreurs HTTP 500 sur B
	kubectl -n $(NS) set env deploy/pricing-engine ERROR_RATE=0.10 SLOW_RATE=0
	kubectl -n $(NS) rollout status deploy/pricing-engine --timeout=120s

scenario-tail: ## 95 % à 15 ms / 5 % à 600 ms
	kubectl -n $(NS) set env deploy/pricing-engine ERROR_RATE=0 SLOW_RATE=0.05 SLOW_LATENCY_MS=600 BASE_LATENCY_MS=15
	kubectl -n $(NS) rollout status deploy/pricing-engine --timeout=120s

scenario-cpu: ## Limit CPU 100m sur B
	kubectl -n $(NS) set env deploy/pricing-engine ERROR_RATE=0 SLOW_RATE=0
	kubectl -n $(NS) set resources deploy/pricing-engine --limits=cpu=100m
	kubectl -n $(NS) rollout status deploy/pricing-engine --timeout=120s

scenario-cpu-off: ## Retire la limit CPU
	kubectl -n $(NS) patch deploy/pricing-engine --type=strategic -p '{"spec":{"template":{"spec":{"containers":[{"name":"pricing-engine","resources":{"limits":null}}]}}}}'
	kubectl -n $(NS) rollout status deploy/pricing-engine --timeout=120s

load-nominal: ## k6 : 50 RPS pendant 3 min
	scripts/run-k6.sh $(or $(NAME),run) constant 50 3m

load-ramp: ## k6 : rampe par paliers 20 -> 150 RPS (~10 min)
	scripts/run-k6.sh $(or $(NAME),ramp) ramp

clean: ## Supprime les ressources du TP (le lab reste)
	-kubectl delete -f k8s/beyla/beyla.yaml
	-kubectl delete ns $(NS) load
