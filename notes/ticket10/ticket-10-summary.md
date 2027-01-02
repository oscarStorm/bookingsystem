# Ticket 10 — Customer SPA (Svelte/Vite, served by FastAPI)

## What was implemented

A customer-facing single-page app in `frontend/` (Svelte 5 + Vite, committed
`package-lock.json`), following the Jubilee Figma design (`~/projects/notes_booking/jubilee_figma/`)
for layout, styling, DA/EN strings and accessibility, but with **all live data**
— the Demo menu and sample data from the HTML prototype are gone.

Flow (one document, as in the prototype): **01 Poster → 02 Choose (party size,
date calendar, live slot grid) → 04 Review dialog → 05 Details form → 06
Sending → 07 Confirmed with cancellation link**, plus the self-cancel page
`/cancel/{manage_token}` (08 ask → 09 cancelled / 10 already cancelled /
11 invalid link). Responsive at the three Figma sizes: D 1440×900,
M 390×844, S 320×620.

### Backend additions (same PR)

- `GET /api/venue` — live venue config for the SPA: restaurant name, timezone,
  booking horizon, max online party size, reservation duration, per-weekday
  opening hours (from the DB) + contact details from `VENUE_ADDRESS` /
  `VENUE_PHONE` / `VENUE_EMAIL` env vars (added to `.env.example`; unset fields
  are hidden). This is what lets the SPA distinguish **closed day** (no
  opening-hours row / outside horizon, computed client-side) from **fully
  booked** (empty slot list on an open day) and **party too large** (contact
  message) — an empty availability list alone is ambiguous.
- Phone validation on the public `POST /api/reservations`
  (`app/schemas/reservation.py::normalize_phone`, `phonenumbers` lib): Danish
  numbers = exactly 8 national digits excluding +45 (`12345678`,
  `12 34 56 78`, `+45 12 34 56 78` → all stored as `+4512345678`, prefix
  applied once); unprefixed API input is interpreted as Danish; other
  countries must be valid numbers stored in E.164. Invalid input → HTTP 400
  with a phone field error, no reservation created. The form uses
  `libphonenumber-js` with the same rules (default 🇩🇰 +45, labelled country
  selector, DK hint "8 cifre, fx 12 34 56 78", exact DA/EN error strings,
  pairs-grouped on blur, draft + country preserved across language/slot/409).
- FastAPI now serves the compiled SPA: `frontend/dist` files + `index.html`
  fallback for client routes (deep links/refreshes), registered **after** all
  API routes; unknown `/api` paths and missing assets keep JSON 404s.
  Without a build, the API still works and `/` answers 503; with
  `ENVIRONMENT=production` the app refuses to start without `frontend/dist`.
- Customer-facing cancellation link is now the SPA page `/cancel/{token}`
  (API response `cancellation_link` + the confirmation email; ADR-0008
  updated). The page calls `GET`/`POST /api/reservations/cancel/{token}`;
  opening the link is read-only, cancelling needs explicit confirmation.

### Scripts / config

- `scripts/frontend-start.sh` / `frontend-stop.sh` — Vite dev server on
  `127.0.0.1:$FRONTEND_PORT` (default 5173) proxying `/api` to the backend,
  with pidfile/log, port-conflict detection and `npm ci` on first run.
- `.env.example`: `FRONTEND_PORT`, `VENUE_*`. `.gitignore`: `.frontend.pid/log`,
  `frontend/node_modules/`, `frontend/dist/`. README documents the workflow.

## Verification

- Backend: 273 passed / 1 skipped, mypy clean (50 files) — incl. new
  `test_phone_validation.py` (all Danish formats, 7/9 digits, invalid chars,
  valid/invalid international, stored normalization, 400 phone field error,
  no rows created), `test_venue_api.py`, `test_spa_serving.py`.
- Frontend: 34 vitest checks (phone rules, i18n DA/EN parity + exact error
  strings, date/timezone formatting, hours grouping).
- E2E in headless Chromium against the real stack (FastAPI serving
  `frontend/dist` + seeded Docker PostgreSQL): **40/40 checks passed** at all
  three Figma sizes — 1440×900, 390×844, 320×620. Full flow per size: poster →
  choose (live slots, party size) → review dialog → details (invalid Danish
  phone field error, blur grouping, EN/DA toggle preserving number+country) →
  confirmed with `/cancel/{token}` link; then closed Monday disabled in the
  calendar, 7+ contact message, a forced 409 (all 7 tables locked at the slot)
  showing the taken notice + alternative slots with the draft preserved, booking
  succeeding on an alternative, and the cancel page (ask → cancelled →
  already-cancelled on reopen, invalid link). Screenshots captured per size.

## Known limitations (documented, not hidden)

- Email delivery status is never reported to the customer (ADR-0008 background
  send): the confirmation screen always shows the link; no "mail failed"
  state like the prototype's demo.
- No idempotency key on `POST /api/reservations`: a network error mid-submit
  followed by a retry could theoretically create two reservations (the retry
  may instead 409). MVP-accepted.
- Venue contact details come from env, not the DB — moving them into the admin
  settings UI (ticket 12 area) is a natural follow-up.
