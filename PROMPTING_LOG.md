# Prompting Log

A chronological record of the prompts in this session and the changes (or outcomes) each one
produced. Prompts are paraphrased, not verbatim. For the consolidated list of code changes, see
`CHANGES.md`.

---

## 1. "." (open-ended review)

**Intent:** Look at the project and report what's wrong.

**Outcome — analysis only, no code changes.** Reviewed the codebase and produced a prioritized
triage of issues:
- Critical: idempotency race causing duplicate charges; SQL injection in `/customers/search`.
- Other: hardcoded `sk_live_` Stripe key; card token + email written to logs; unauthenticated read
  endpoints (IDOR/PII); `amount` as `float`; fire-and-forget audit task; idempotency replay not
  validating the payload.

---

## 2. "Fix the POST idempotency — acquire the key atomically. First write a smoke test that reproduces the issue, then fix and re-run."

**Intent:** Fix the duplicate-charge race, test-first.

**Outcome — code changes (`main.py`, `test_charges.py`) + environment setup.**
- Set up `.venv`, installed deps + pytest (none were installed).
- Added `test_concurrent_same_key_creates_single_charge` — reproduced the bug first (5 concurrent
  same-key requests produced 5 distinct charges).
- Fixed `main.py`: `time.sleep` → `await asyncio.sleep`; per-key `asyncio.Lock` to reserve the
  idempotency key atomically across check → process → save; retained the audit task in `_audit_tasks`
  with a done-callback (GC safety).
- Re-ran: reproduction test passes; existing tests still green.

---

## 3. "You identified other security issues — make a plan to tackle them and explain the changes."

**Intent:** Plan the remaining security fixes.

**Outcome — planning + clarifying questions, no code yet.** Asked two questions:
- Auth approach → user chose **leave auth as a documented gap** (no code auth this round).
- Include tests? → **yes**.

Wrote the security plan to the plan file. (Plan approval was interrupted by the next prompt.)

---

## 4. "Elaborate on the audit-task garbage-collection issue so I can decide whether to include it."

**Intent:** Understand the GC concern before approving.

**Outcome — explanation only, no code changes.** Explained that `asyncio.create_task` keeps only a
weak reference, so a discarded task can be GC'd mid-run; noted the fix was **already in place** from
prompt #2 (`_audit_tasks` set + done-callback). Offered the option of switching audit to synchronous.

---

## 5. "Don't worry about it for now — go with the previous plan."

**Intent:** Approve and execute the security plan.

**Outcome — code changes (`main.py`, `test_charges.py`, `.env.example`).**
- SQL injection → parameterized query template + bound params; stopped logging the raw email.
- Removed hardcoded `sk_live_` key; read `STRIPE_API_KEY` from env with a startup warning; added
  `.env.example`.
- PII/PCI out of logs: masked email via `_mask_email`; card token no longer logged.
- Added a `SECURITY (known gap)` comment documenting the unauthenticated read endpoints.
- Added tests: SQLi-not-injectable, audit-log-no-leak, search-no-raw-email, no-secret-in-source.
- Verified: 8 tests pass; env-var sourcing behaves with/without the key set.

---

## 6. "Line 159 — we pass `_audit_tasks.discard` without an argument. Won't that error? Shouldn't it be a lambda?"

**Intent:** Verify the done-callback is correct.

**Outcome — explanation only, no code changes.** Clarified that `add_done_callback` invokes the
callback with the task as its single argument, so `_audit_tasks.discard` receives the task correctly
— this is the idiom the Python docs recommend; a lambda would be equivalent but redundant.

---

## 7. "We don't seem to be using pytest — how are you running tests?"

**Intent:** Question the undeclared test dependency.

**Outcome — explanation + clarifying question, then code changes.**
- Explained tests were run via pytest installed ad-hoc in `.venv`; flagged that pytest wasn't
  declared and the new `caplog` tests hard-require it.
- Asked how to handle it → user chose **add pytest to `requirements.txt`**.
- Changes: pinned `pytest==9.1.1` in `requirements.txt`; added a **Run tests** section to
  `README.md`.
- During verification, a test failed because `main.py`'s `audit_charge` had been changed (by the
  user) to drop `card_token`. Fixed the now-stale comment and updated/renamed the test
  (`test_audit_log_masks_email`) to the 2-arg signature. 8 tests pass.

---

## 8. "I made that change myself. Now create CHANGES.md listing all the changes (idempotency, security, tests)."

**Intent:** Produce a consolidated change summary.

**Outcome — new file `CHANGES.md`** documenting the idempotency fix, the security hardening, the
tests/tooling, verification steps, and known follow-ups.

---

## 9. "Now create a markdown file reflecting the prompting work — each prompt and the changes it produced."

**Intent:** Produce this prompt-by-prompt log.

**Outcome — this file (`PROMPTING_LOG.md`).**
