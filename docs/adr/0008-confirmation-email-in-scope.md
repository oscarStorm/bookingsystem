# Confirmation email is in scope (supersedes the original out-of-scope note)

Status: accepted

The MVP sends exactly one confirmation email per successful online reservation, via Resend (API
key in env vars, never in Git), containing the reservation details and the manage-token
cancellation link. The email is sent only after the database transaction commits; `email_sent_at`
records provider acceptance so retries never send twice. Email delivery failure never blocks or
invalidates the booking — the on-screen confirmation always shows the cancellation link. This
supersedes the original PRD §3.2, which listed email notifications as out of scope: only the
confirmation email is in; reminders, cancellation notifications, and reassignment notices remain
out of scope. The manage token is treated as a secret, and sensitive customer notes are never
included in emails.

## Delivery mechanics and limitations (ticket 08 hardening)

- **Idempotency:** every confirmation send carries Resend's `Idempotency-Key`
  header with a stable per-reservation key (`reservation-{id}-confirmation`), so
  a retry after a lost HTTP response is deduplicated provider-side within
  Resend's **24-hour idempotency window**. `email_sent_at` remains the
  database-level protection. This does NOT claim unconditional exactly-once
  delivery: a lost response retried after the 24-hour window, or a crash between
  provider acceptance and the local commit, can still produce a duplicate;
  delivery itself is not guaranteed.
- **Non-blocking:** the send runs as a FastAPI `BackgroundTask` with an
  independent database session, started only after the reservation commit, so a
  slow or unavailable provider never delays the customer-facing confirmation.
  Limitation: the task is in-process — a crash/restart before it runs means the
  email is never sent (no persistent outbox in the MVP).
- **Locking:** sender coordination uses a per-reservation PostgreSQL
  transaction-scoped advisory lock (`pg_try_advisory_xact_lock`) with the
  documented namespace `0x45D1` (key = namespace << 32 | reservation_id) —
  NOT a reservation row lock. A row lock held across the Resend HTTP call
  would block the reservation path, which locks all of the evening's
  reservation rows FOR UPDATE. The advisory lock is auto-released at
  commit/rollback and is never taken by reservation create/cancel/move. `email_sent_at` is written with a
  conditional UPDATE (`WHERE email_sent_at IS NULL`), so concurrent
  cancellation or the future anonymization job can never have their state
  overwritten. Remaining limitation: advisory locks are per-database and
  transaction-scoped, so a sender crash mid-send releases the lock and a retry
  relies on the Idempotency-Key (24 h window) for provider-side dedup.
- **Trusted links:** in production, cancellation links in emails are built only
  from a configured HTTPS `PUBLIC_BASE_URL`, never from the incoming request
  host; if it is missing, the email is skipped (logged) and the reservation stays
  valid. Local development falls back to the request base URL.
- **Link target (ticket 10):** the link points at the customer SPA's self-cancel page
  `/cancel/{manage_token}` (which calls `GET`/`POST /api/reservations/cancel/{token}`),
  so email recipients land on a page, not raw JSON. The manage token remains the only
  credential; the page itself is read-only until an explicit cancel confirmation.
- **No table details in customer emails:** confirmation emails contain restaurant
  name, customer name, date, local time, party size and the cancellation link —
  never table/allocation numbers, because reservations may be reassigned
  (automatically or manually) after confirmation without customer notification
  (ADR-0005/0006). Table allocations remain visible to staff internally.
