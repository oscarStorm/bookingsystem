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
  independent database session, started only after the booking commit, so a
  slow or unavailable provider never delays the customer-facing confirmation.
  Limitation: the task is in-process — a crash/restart before it runs means the
  email is never sent (no persistent outbox in the MVP). Locking note: the
  reservation row is held FOR UPDATE across the provider call (up to its 10 s
  timeout) to keep the send exactly-once locally; this can briefly block
  operations on that one reservation (cancel/move/lock), never the booking path.
- **Trusted links:** in production, cancellation links in emails are built only
  from a configured HTTPS `PUBLIC_BASE_URL`, never from the incoming request
  host; if it is missing, the email is skipped (logged) and the reservation stays
  valid. Local development falls back to the request base URL.
- **No table details in customer emails:** confirmation emails contain restaurant
  name, customer name, date, local time, party size and the cancellation link —
  never table/allocation numbers, because reservations may be reassigned
  (automatically or manually) after confirmation without customer notification
  (ADR-0005/0006). Table allocations remain visible to staff internally.
