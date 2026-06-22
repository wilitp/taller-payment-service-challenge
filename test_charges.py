"""Happy-path smoke tests for the charges service.

These tests currently pass. That doesn't mean the service is correct.
"""
import asyncio
import logging

import httpx
from httpx import ASGITransport
from fastapi.testclient import TestClient

import main
from main import app

client = TestClient(app)


def test_create_charge_returns_201_for_a_fresh_key():
    resp = client.post("/charges", json={
        "idempotencyKey": "test_fresh_key",
        "amount": 12.50,
        "currency": "USD",
        "customerEmail": "happy@example.com",
        "cardToken": "tok_visa",
    })
    assert resp.status_code == 201
    body = resp.json()
    assert body["amount"] == 12.50
    assert body["currency"] == "USD"
    assert body["status"] == "succeeded"
    assert body["id"].startswith("ch_")


def test_get_charge_by_id_after_create():
    create = client.post("/charges", json={
        "idempotencyKey": "test_get_key",
        "amount": 9.99,
        "currency": "USD",
        "customerEmail": "happy@example.com",
        "cardToken": "tok_visa",
    })
    assert create.status_code == 201
    charge_id = create.json()["id"]

    fetched = client.get(f"/charges/{charge_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == charge_id


def test_concurrent_same_key_creates_single_charge():
    """Concurrent requests sharing an idempotencyKey must charge the customer once.

    Reproduces the duplicate-charge bug: the original check-then-act left an await
    gap between the idempotency check and reserving the key, so racing requests
    both processed and persisted a charge.
    """
    email = "race@example.com"  # unique email isolates this test in the shared in-memory store
    payload = {
        "idempotencyKey": "race_key",
        "amount": 20.00,
        "currency": "USD",
        "customerEmail": email,
        "cardToken": "tok_visa",
    }

    async def run():
        transport = ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            return await asyncio.gather(
                *(ac.post("/charges", json=payload) for _ in range(5))
            )

    responses = asyncio.run(run())

    assert all(r.status_code == 201 for r in responses)
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1, f"expected one charge id, got {ids}"
    persisted = [c for c in main._all if c.customerEmail == email]
    assert len(persisted) == 1, f"expected one persisted charge, got {len(persisted)}"


def test_missing_idempotency_key_returns_400():
    resp = client.post("/charges", json={
        "idempotencyKey": "",
        "amount": 1.00,
        "currency": "USD",
        "customerEmail": "x@y.com",
        "cardToken": "tok_visa",
    })
    assert resp.status_code == 400


# ============================================================
#  Security regression tests
# ============================================================

def test_customer_search_is_not_sql_injectable():
    """A SQL-injection payload in `email` is treated as data, not query logic."""
    victim = "victim@example.com"
    client.post("/charges", json={
        "idempotencyKey": "sqli_seed",
        "amount": 5.00,
        "currency": "USD",
        "customerEmail": victim,
        "cardToken": "tok_visa",
    })

    # Classic injection payload: if the input were interpolated into the SQL text,
    # `OR '1'='1` would match every row. It must match nothing instead.
    injected = client.get("/customers/search", params={"email": "' OR '1'='1"})
    assert injected.status_code == 200
    assert injected.json() == []

    # A legitimate lookup still works.
    legit = client.get("/customers/search", params={"email": victim})
    assert legit.status_code == 200
    assert [c["customerEmail"] for c in legit.json()] == [victim]


def test_audit_log_masks_email(caplog):
    """audit_charge must not write the full email to logs (only a masked form).

    The card token is not passed to audit_charge at all, so it cannot leak here.
    """
    charge = main.Charge(
        id="ch_test_audit",
        amount=10.0,
        currency="USD",
        customerEmail="alice@example.com",
        status="succeeded",
        createdAt="2026-01-01T00:00:00",
    )
    with caplog.at_level(logging.INFO, logger="charges"):
        asyncio.run(main.audit_charge(charge, "alice@example.com"))

    logged = caplog.text
    assert "alice@example.com" not in logged         # full email never logged (PII)
    assert "a***@example.com" in logged              # only the masked form appears


def test_customer_search_does_not_log_raw_email(caplog):
    """The search endpoint must not log the raw email value."""
    email = "searchee@example.com"
    with caplog.at_level(logging.INFO, logger="charges"):
        client.get("/customers/search", params={"email": email})
    assert email not in caplog.text


def test_no_hardcoded_secret_in_source():
    """Regression guard: no live secret key committed to source."""
    with open(main.__file__, "r") as f:
        source = f.read()
    assert "sk_live_" not in source
