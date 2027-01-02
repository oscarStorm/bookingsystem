# 10: Customer-facing SPA

**What to build:** The Svelte (Vite) customer booking UI served by the backend: date picker limited to the booking horizon, party size input (larger parties are told to contact the restaurant by phone/email), live slot list from the availability API, a details form (name, email, phone, optional note) with inline validation errors, an on-screen confirmation showing date, time, party size, and the cancellation link, and the self-cancel page reached via the manage_token link. Closed days show no availability; a 409 response shows alternative slots.

**Blocked by:** 04, 05.

**Status:** ready-for-agent

- [ ] E2E: pick date → party size → slot → details → confirmation with cancellation link → cancel via the link
- [ ] Closed day shows no slots; party above the max online size shows the contact-the-restaurant message; invalid input shows field-level errors; 409 shows alternative slots
- [ ] Phone field defaults to Denmark (+45) in both Danish and English. Show a labelled country-code selector. Preserve the selection and number when changing language, changing slots or recovering from a 409.
- [ ] Enforce the same phone rules in the form and FastAPI's public `POST /api/reservations`. Danish numbers require exactly eight national digits excluding +45. Accept `12345678`, `12 34 56 78` and `+45 12 34 56 78`. Normalize each to `+4512345678` for storage, applying the prefix once. Send a single `phone` string. Interpret unprefixed API input as Danish. For other countries, validate using the selected country's numbering plan and send the full international number in E.164 format.
- [ ] Show the Danish field error “Indtast et dansk telefonnummer på 8 cifre.” or “Enter an 8-digit Danish phone number.” Provide localized guidance for invalid international numbers. Invalid direct API submissions return HTTP 400 with a phone field error and create no booking.
- [ ] Add form and API regression tests for all three Danish formats, seven and nine Danish digits, invalid characters, and valid and invalid international numbers. Verify stored normalization, draft preservation and rejection when browser validation is bypassed.
