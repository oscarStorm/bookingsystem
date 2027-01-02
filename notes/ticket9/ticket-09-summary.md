# Ticket 09 — Retention anonymization job (90 days, ADR-0009 / GDPR NF-08)

## What was implemented

A separately runnable job that anonymizes old reservations and deletes expired
table notes. Layers follow the existing architecture:
`scripts/retention.py` (standalone entry point) → `services/retention.py`
(business rule) → `repositories/retention_repository.py` (queries) → models →
PostgreSQL.

- **When due:** 90 days after `cancelled_at` for cancelled reservations, or 90
  days after the reservation start for never-cancelled (completed/stale) ones.
  Already-anonymized reservations are skipped, so the job is idempotent.
- **What happens (one transaction, one commit at the end):** for each due
  reservation the customer reference, `customer_note` and `manage_token` are
  nulled, `anonymized_at` is stamped, and the dedicated customer row is deleted.
  The reservation row itself is preserved for future statistics. Expired table
  notes (`expires_at <= now`) are deleted in the same transaction; notes without
  an expiry never expire.
- **Locking:** due reservations are selected `FOR UPDATE` ordered by id — the same
  lock order as the booking/cancel/move paths (ADR-0002), so the job cannot
  deadlock against concurrent bookings. A failure mid-run rolls everything back
  (regression-tested).
- **Schema:** no migration needed — `anonymized_at`, the nullable
  `customer_id` (`ON DELETE SET NULL`) and the anonymization exemption in the
  online-reservation check constraint were already in place.

## Running it

```bash
./scripts/retention-run.sh                  # local: Compose database only (safeguarded)
# cron locally / Render scheduled job in production:
cd backend && python -m scripts.retention    # uses the server's DATABASE_URL
```

`scripts/retention-run.sh` refuses `ENVIRONMENT=production` and any
`POSTGRES_HOST` other than exactly `127.0.0.1`, refuses maintenance databases
(`postgres`/`template*`), and — via the shared `require_database_url_db_consistency`
helper in `db-common.sh` (also used by `db-seed.sh`) — rejects a `DATABASE_URL`
whose database name differs from `POSTGRES_DB` before Docker is started or any
database is contacted. It always targets the Compose container's published port —
same safeguard style as `db-seed.sh`.

`run_retention()` rejects `retention_days <= 0` with `ValueError` before any
database work (tested for 0 and negative values; reservations stay untouched).

## Testing

`backend/tests/test_retention.py` (14 tests): 91-days-past-cancellation and
91-days-past-start anonymization, the exact 90-day boundary (due) vs 89 days
(untouched), configurable retention window, non-positive `retention_days`
rejected before any DB work (0/-1/-90, rows untouched), recent/future
reservations untouched, expired vs unexpired vs permanent table notes,
idempotent second run, full rollback on mid-run failure, manage token no longer
resolves after anonymization, staff (phone) reservations anonymized too, and the
standalone `python -m scripts.retention` entry point. Script-safeguard
regression tests in `tests/test_scripts_safeguards.py` cover the
DATABASE_URL/POSTGRES_DB mismatch rejection (before Docker) for
`retention-run.sh` and the shared helper.
