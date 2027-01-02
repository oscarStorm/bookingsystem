# Ticket 08 — Confirmation email (one per online reservation, via Resend)

## What was implemented (ADR-0008)

After `POST /api/reservations` commits, the API calls
`services/email.py::send_confirmation_if_due`, which:

- locks the reservation row `FOR UPDATE` (with `populate_existing=True`) and
  re-checks `email_sent_at` — a **resend attempt is a no-op**, and concurrent
  sends serialize so the email goes out **exactly once** (4-thread test);
- sends via the Resend API (`POST https://api.resend.com/emails`, bearer
  `RESEND_API_KEY` from env only — never in git; `.env.example` ships it empty,
  and without it sending is **disabled** in dev);
- sets `email_sent_at` only after provider acceptance (`raise_for_status`);
- on any provider failure: logs, rolls back, returns False — **the booking
  stays valid, the 201 is unchanged, and the on-screen confirmation still shows
  the cancellation link** (tested);
- the email (text + HTML, HTML-escaped) contains restaurant name, local
  date/time, party size, and the absolute manage-token
  cancellation link (`PUBLIC_BASE_URL` or the request base URL) — **never the
  customer note** (test asserts the allergy note is absent from both bodies).

Staff-created reservations have no manage token and get no email (tested).

## Flow

`api/reservations.py` (HTTP) → `services/email.py` (send + mark transaction)
→ `repositories/` → models → PostgreSQL; Resend over HTTPS post-commit.

## Testing

- 13 new HTTP seam tests (`test_confirmation_email.py`): one email + `email_sent_at`
  set + link on screen; resend no-op; concurrent send exactly once;
  provider failure → 201 + link + `email_sent_at` NULL; no API key → no email but
  201; HTML escaping; staff bookings get no email.
- Full suite: **195 passed, 1 skipped**; `mypy app` clean (42 files).

## Config

`.env`: `RESEND_API_KEY` (empty = off locally), `RESEND_FROM_EMAIL`
(default Resend test sender — override with a verified domain in prod),
`PUBLIC_BASE_URL` (prod, e.g. the onrender.com URL; locally falls back to the
request base URL).

## Hardening round (independent review findings, all fixed + tested)

1. **Provider idempotency**: every send carries Resend's `Idempotency-Key:
   reservation-{id}-confirmation`. Regression test simulates provider
   acceptance followed by a lost response + retry: the provider accepts
   exactly one email; `email_sent_at` protection kept. ADR-0008 documents the
   24-hour idempotency window and that exactly-once delivery is not
   unconditional.
2. **Non-blocking**: the send is a FastAPI `BackgroundTask` with its own DB
   session, started only after the booking commit — a slow/unavailable provider
   never delays the 201/confirmation. Documented limitation: in-process
   task, so a crash before it runs loses the email (no outbox in the MVP).
   Task failure is isolated from the booking response (tested).
3. **Trusted links**: in production, email links use only a configured HTTPS
   `PUBLIC_BASE_URL` (never the request host); missing → email skipped, booking
   still 201 (tested both ways).
4. **No table numbers in emails**: text+HTML contain restaurant, customer,
   date, local time, party size, cancellation link only — tests assert neither
   body contains table/allocation info (reassignment may change them without
   notice). Staff still see allocations in the admin API.

## Concurrency hardening (independent review finding, fixed + regression-tested)

The confirmation email previously held a reservation **row** lock across the
Resend HTTP call; since the booking path locks all of the evening's
reservation rows FOR UPDATE, a pending email blocked other customers'
reservations for the same evening (reproduced as LockNotAvailable).

Now sender coordination uses a per-reservation **transaction-scoped advisory
lock** (`pg_try_advisory_xact_lock`, documented namespace `0x45D1`, key =
namespace<<32 | reservation_id) — never taken by the booking path, released
at commit/rollback. `email_sent_at` is written via a conditional UPDATE
(`WHERE email_sent_at IS NULL`), so concurrent cancellation/anonymization
state can never be overwritten. Regression test: provider paused mid-call,
second reservation for the same evening from an independent session (with a
lock timeout) succeeds before the provider is released — verified to FAIL with
the old row lock. ADR-0008 updated with the locking behaviour and remaining
limitations.
