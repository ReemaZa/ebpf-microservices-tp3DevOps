"""order-api : Service A (point d'entrée, POST /order).

Aucune bibliothèque d'observabilité : toute la télémétrie vient d'eBPF (Beyla).

Variables d'environnement :
  PRICING_URL        URL du service B               défaut http://pricing-engine.perf-lab.svc.cluster.local
  INTERNAL_WORK_MS   temps de traitement interne     défaut 5   (simule validation/consolidation)
  UPSTREAM_TIMEOUT_S timeout de l'appel vers B       défaut 10
"""
import asyncio
import os
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

PRICING_URL = os.getenv("PRICING_URL", "http://pricing-engine.perf-lab.svc.cluster.local")
INTERNAL_WORK_MS = int(os.getenv("INTERNAL_WORK_MS", "5"))
UPSTREAM_TIMEOUT_S = float(os.getenv("UPSTREAM_TIMEOUT_S", "10"))


class Order(BaseModel):
    customer_id: str = Field(min_length=1)
    item: str = Field(min_length=1)
    quantity: int = Field(gt=0, le=1000)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Client HTTP réutilisé (keep-alive). Limites relevées : sinon le pool par défaut (100 connexions)
    # deviendrait lui-même le goulot d'étranglement pendant le test de saturation.
    app.state.http = httpx.AsyncClient(
        base_url=PRICING_URL,
        timeout=UPSTREAM_TIMEOUT_S,
        limits=httpx.Limits(max_connections=2000, max_keepalive_connections=500),
    )
    yield
    await app.state.http.aclose()


app = FastAPI(title="order-api", lifespan=lifespan)


@app.post("/order")
async def create_order(order: Order):
    # 1) Traitement interne (validation déjà faite par pydantic + travail simulé)
    await asyncio.sleep(INTERNAL_WORK_MS / 1000)

    # 2) Appel vers le service B
    try:
        resp = await app.state.http.get("/price", params={"item": order.item, "quantity": order.quantity})
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="pricing-engine timeout")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"pricing-engine unreachable: {exc.__class__.__name__}")

    # 3) Propagation d'erreur : un 500 de B devient un 502 côté A
    if resp.status_code >= 500:
        raise HTTPException(status_code=502, detail="pricing-engine failed")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"unexpected upstream status {resp.status_code}")

    price = resp.json()
    return {
        "order_id": str(uuid.uuid4()),
        "customer_id": order.customer_id,
        "item": order.item,
        "quantity": order.quantity,
        "total": price["total"],
        "status": "CONFIRMED",
    }
