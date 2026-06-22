# Changes

Summary of the work done on the Charges API in this session, addressing the issues flagged in
`README.md` ("duplicate charges" and "security team flagged something") plus follow-ups.

## 1. Idempotency race — duplicate charges (`main.py`)

**Problem:** `POST /charges` used a check-then-act idempotency flow with an `await` in the gap: the
idempotency key was only reserved *after* the awaitable processor call. Two concurrent requests with
the same `idempotencyKey` both passed the check, both processed, and both persisted — charging the
customer twice. A blocking `time.sleep` in `process_charge` also froze the event loop and masked the
race in tests, even though the real (network-bound) processor exposes it in production.

**Fix:**
- `process_charge` now uses `await asyncio.sleep(...)` instead of blocking `time.sleep`, modeling a
  genuinely async processor.
- The idempotency key is reserved **atomically** with a per-key `asyncio.Lock` (registry guarded by
  `_locks_guard`). The whole check → process → save section runs under the lock, so racing same-key
  requests serialize: the first processes and persists; the rest find the existing charge and replay
  it. Different keys take different locks and stay concurrent.
- The fire-and-forget audit task is retained in a module-level `_audit_tasks` set with a done-callback
  to discard it, so it can't be garbage-collected before it runs.

**Scope note:** the per-key lock is correct for this single-process in-memory store; a distributed
deployment would rely on an atomic store insert (`INSERT ... ON CONFLICT`, Redis `SETNX`, etc.).

## 2. Security hardening (`main.py`, `.env.example`)

- **SQL injection** in `GET /customers/search`: the query was built by f-string-interpolating user
  input. Replaced with a parameterized query template (`... WHERE customer_email = ?`) plus a bound
  params tuple — user input is treated as data, never query logic.
- **Hardcoded live secret:** the committed `sk_live_...` Stripe key was removed from source.
  `STRIPE_API_KEY` is now read from the environment (`os.environ`), with a startup warning if unset.
  Added `.env.example` documenting the variable.
  - **Operational follow-up (human action):** the previously committed key must be treated as
    compromised and **rotated/revoked** — it still exists in shell/git history.
- **PII/PCI in logs:**
  - `audit_charge` no longer logs the full email — it logs a masked form via `_mask_email`
    (`a***@example.com`). The card token is not passed to `audit_charge` at all, so it can't leak.
  - The search endpoint no longer logs the raw email value (logs a redacted message instead).
- **Auth gap (documented, not implemented):** the read endpoints (`GET /charges/{id}`,
  `GET /customers/search`) are unauthenticated — any caller can fetch any charge (IDOR) or pull all
  charges for an email (PII exposure). Recorded as a `SECURITY (known gap)` comment above the routes;
  service-level auth + per-customer authorization require an identity model this demo lacks.

## 3. Tests & tooling (`test_charges.py`, `requirements.txt`, `README.md`)

New tests added to the existing happy-path suite:
- `test_concurrent_same_key_creates_single_charge` — fires concurrent same-key requests via
  `httpx.AsyncClient` + `ASGITransport`; asserts one shared charge id and a single persisted charge.
  (Reproduced the duplicate-charge bug before the fix; passes after.)
- `test_customer_search_is_not_sql_injectable` — a `' OR '1'='1` payload returns `[]`; legitimate
  lookups still work.
- `test_audit_log_masks_email` — `audit_charge` logs no full email, only the masked form.
- `test_customer_search_does_not_log_raw_email` — the search endpoint logs no raw email value.
- `test_no_hardcoded_secret_in_source` — regression guard: `"sk_live_"` is absent from source.

Tooling:
- Pinned `pytest==9.1.1` in `requirements.txt` (the suite is pytest-style and the new tests use the
  `caplog` fixture, but pytest had not been declared).
- Added a **Run tests** section to `README.md`.

## Verification

```bash
pip install -r requirements.txt
pytest          # 8 passed
```

## Known follow-ups (not done this session)

- Rotate/revoke the previously committed Stripe key.
- Implement authentication/authorization for the read endpoints.
- `amount` is a `float` — money should use integer minor units or `Decimal`; add validation
  (amount > 0, currency allowlist).
- Idempotency replay returns the original charge even if the replayed payload differs (Stripe
  returns 409 on key reuse with a different request).
- `datetime.utcnow()` is deprecated — switch to a timezone-aware `datetime.now(datetime.UTC)`.
