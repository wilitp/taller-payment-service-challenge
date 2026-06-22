"""Charges API — small payments service.

POST /charges            — idempotent charge endpoint
GET  /charges/{id}       — fetch a single charge
GET  /customers/search   — quick lookup by email for the support team
"""
import asyncio
import os
import uuid
import logging
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

app = FastAPI()
log = logging.getLogger("charges")
logging.basicConfig(level=logging.INFO)

# Stripe-style API key. Loaded from the environment at startup — never hardcode
# secrets in source (they leak via the repo, git history, and CI logs).
STRIPE_API_KEY = os.environ.get("STRIPE_API_KEY")
if not STRIPE_API_KEY:
    log.warning("STRIPE_API_KEY is not set")


# ============================================================
#  Models
# ============================================================

class ChargeRequest(BaseModel):
    idempotencyKey: str
    amount: float
    currency: str
    customerEmail: str
    cardToken: str


class Charge(BaseModel):
    id: str
    amount: float
    currency: str
    customerEmail: str
    status: str
    createdAt: str


# ============================================================
#  In-memory store
# ============================================================

_by_key: dict[str, Charge] = {}
_by_id: dict[str, Charge] = {}
_all: list[Charge] = []

# Per-key locks serialize concurrent requests that share an idempotencyKey, so the
# check-process-save critical section is atomic. Requests with different keys take
# different locks and still run concurrently. _locks_guard protects lazy creation of
# each per-key lock. (Correct for this single-process in-memory store; a distributed
# deployment would instead rely on an atomic store insert, e.g. INSERT ... ON CONFLICT
# or Redis SETNX.)
_locks: dict[str, asyncio.Lock] = {}
_locks_guard = asyncio.Lock()

# Retain references to fire-and-forget audit tasks; without this they can be
# garbage-collected before they run.
_audit_tasks: set[asyncio.Task] = set()


async def _key_lock(key: str) -> asyncio.Lock:
    async with _locks_guard:
        return _locks.setdefault(key, asyncio.Lock())


def _save(key: str, charge: Charge) -> None:
    _by_key[key] = charge
    _by_id[charge.id] = charge
    _all.append(charge)


def _get_by_key(key: str) -> Optional[Charge]:
    return _by_key.get(key)


# ============================================================
#  Payment processor (fake external service)
# ============================================================

async def process_charge(req: ChargeRequest) -> Charge:
    # Simulate latency talking to the processor.
    # Must be a real async sleep: a blocking time.sleep would freeze the event
    # loop and mask the concurrency the real (network-bound) processor exposes.
    await asyncio.sleep(0.25)
    charge_id = "ch_" + uuid.uuid4().hex[:16]
    return Charge(
        id=charge_id,
        amount=req.amount,
        currency=req.currency,
        customerEmail=req.customerEmail,
        status="succeeded",
        createdAt=datetime.utcnow().isoformat(),
    )


# ============================================================
#  Audit log
# ============================================================

def _mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


async def audit_charge(charge: Charge, customer_email: str) -> None:
    # Never log the full email (PII); only a masked form. The card token is not
    # passed to audit at all, so it can't leak here (PCI).
    log.info(
        "audit charge=%s amount=%s %s email=%s at=%s",
        charge.id, charge.amount, charge.currency,
        _mask_email(customer_email), charge.createdAt,
    )


# ============================================================
#  Routes
# ============================================================

@app.post("/charges")
async def create_charge(req: ChargeRequest):
    if not req.idempotencyKey:
        raise HTTPException(status_code=400, detail="idempotencyKey is required")

    # Reserve the idempotency key atomically: hold a per-key lock across the whole
    # check-process-save section so racing same-key requests can't each process a
    # charge. The first request through processes and persists; the rest find the
    # existing charge and replay it.
    lock = await _key_lock(req.idempotencyKey)
    async with lock:
        # Idempotency check
        existing = _get_by_key(req.idempotencyKey)
        if existing:
            # Replay the original response
            return JSONResponse(content=existing.model_dump(), status_code=201)

        # Process the charge
        charge = await process_charge(req)

        # Persist
        _save(req.idempotencyKey, charge)

        # Audit — fire and forget so the response is fast. Keep a reference so the
        # task isn't garbage-collected before it completes.
        audit_task = asyncio.create_task(
            audit_charge(charge, req.customerEmail)
        )
        _audit_tasks.add(audit_task)
        audit_task.add_done_callback(_audit_tasks.discard)

    return JSONResponse(content=charge.model_dump(), status_code=201)


# SECURITY (known gap): these read endpoints are unauthenticated. Any caller can fetch any
# charge by id (IDOR) or pull all charges for an email (PII exposure). Service-level auth
# (e.g. an X-API-Key dependency) and per-customer authorization require an identity model
# this demo lacks. Tracked as follow-up; do NOT expose this service publicly as-is.

@app.get("/charges/{charge_id}")
async def get_charge(charge_id: str):
    charge = _by_id.get(charge_id)
    if charge is None:
        raise HTTPException(status_code=404)
    return charge


@app.get("/customers/search")
async def search_customers(email: str):
    # Quick lookup by email for the support team.
    # Parameterized query: user input is bound as a parameter, never interpolated
    # into the SQL text (prevents SQL injection).
    query = "SELECT * FROM charges WHERE customer_email = ?"
    params = (email,)
    log.info("running customer search (params redacted)")  # never log the raw email

    # For this in-memory demo we filter in-process, but in production `query`/`params`
    # go to the SQL adapter, which binds the params safely.
    return [c for c in _all if c.customerEmail == email]


# ============================================================
#  Entrypoint
# ============================================================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
