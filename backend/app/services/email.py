"""Confirmation email (ticket 08, ADR-0008): exactly one email per online
reservation, sent via Resend AFTER the reservation transaction has committed
(the API schedules it as a FastAPI BackgroundTask with its own session).

- The API key comes from env vars only (RESEND_API_KEY), never from git.
- Resend's `Idempotency-Key` header carries a stable per-reservation key
  (`reservation-{id}-confirmation`), so a retry after a lost response is
  deduplicated provider-side within Resend's 24-hour idempotency window.
- `email_sent_at` records provider acceptance; the row is locked FOR UPDATE
  and re-checked, so a resend attempt is a no-op and concurrent sends cannot
  send twice.
- Email failure never blocks or invalidates the reservation: the provider call is
  wrapped, and on any failure the send transaction is rolled back and False is
  returned. The on-screen confirmation shows the cancellation link regardless.
- The email contains the reservation details and the manage-token cancellation
  link — never the customer note (no allergy or other sensitive content) and
  never table/allocation details (reservations may be reassigned without
  customer notification, ADR-0005/0006).
- Without RESEND_API_KEY (local dev default) sending is disabled.
- In production the cancellation link must come from a trusted, explicitly
  configured HTTPS PUBLIC_BASE_URL — never from the incoming request host.
"""

import html
import logging
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from typing import cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models import Customer, Reservation
from app.repositories.restaurant_repository import get_restaurant_by_id

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"

# Advisory-lock namespace for confirmation-email sender coordination.
# Single 64-bit key = (EMAIL_LOCK_NAMESPACE << 32) | reservation_id, taken with
# pg_try_advisory_xact_lock (transaction-scoped, auto-released at commit).
# Namespace 0x45D1 = "confirmation email" — documented here so no other feature
# reuses it.
EMAIL_LOCK_NAMESPACE = 0x45D1


def email_lock_key(reservation_id: int) -> int:
    """The 64-bit advisory-lock key coordinating email senders for one
    reservation (namespace in the high 32 bits)."""
    return (EMAIL_LOCK_NAMESPACE << 32) | (reservation_id & 0xFFFFFFFF)


def idempotency_key(reservation_id: int) -> str:
    """Stable, unique per reservation confirmation: retries of the same send
    carry the same key, so Resend deduplicates them (24-hour window)."""
    return f"reservation-{reservation_id}-confirmation"


def _email_payload(
    restaurant,
    *,
    starts_at: datetime,
    ends_at: datetime,
    party_size: int,
    manage_token: uuid.UUID,
    customer_email: str,
    customer_name: str,
    base_url: str,
) -> dict:
    """Build the Resend API payload. Deliberately excludes the customer note
    (sensitive content) and all table/allocation details (reassignment may change
    them after confirmation)."""
    link = f"{base_url.rstrip('/')}/api/reservations/cancel/{manage_token}"
    tz = ZoneInfo(restaurant.timezone)
    local_start = starts_at.astimezone(tz)
    local_end = ends_at.astimezone(tz)
    subject = f"Reservation confirmed — {restaurant.name}"
    text = (
        f"Hello {customer_name},\n\n"
        f"Your reservation at {restaurant.name} is confirmed:\n\n"
        f"  Date:       {local_start:%A %d %B %Y}\n"
        f"  Time:       {local_start:%H:%M} – {local_end:%H:%M} ({restaurant.timezone})\n"
        f"  Party size: {party_size}\n\n"
        f"To cancel, open this link:\n{link}\n\n"
        f"We look forward to seeing you!\n"
    )
    safe_name = html.escape(customer_name)
    safe_restaurant = html.escape(restaurant.name)
    safe_link = html.escape(link, quote=True)
    html_body = (
        f"<p>Hello {safe_name},</p>"
        f"<p>Your reservation at <strong>{safe_restaurant}</strong> is confirmed:</p>"
        f"<ul>"
        f"<li>Date: {local_start:%A %d %B %Y}</li>"
        f"<li>Time: {local_start:%H:%M} – {local_end:%H:%M} ({restaurant.timezone})</li>"
        f"<li>Party size: {party_size}</li>"
        f"</ul>"
        f"<p>To cancel, open this link:<br><a href=\"{safe_link}\">{safe_link}</a></p>"
        f"<p>We look forward to seeing you!</p>"
    )
    return {
        "from": get_settings().resend_from_email,
        "to": [customer_email],
        "subject": subject,
        "text": text,
        "html": html_body,
    }


def send_confirmation_if_due(db: Session, reservation_id: int, base_url: str) -> bool:
    """Send the single confirmation email for an online reservation, after
    its reservation transaction committed. Returns True when the provider accepted
    an email now; False when skipped (no manage token, not active, already sent,
    no API key) or when sending failed. Never raises for email/provider issues
    and never invalidates the reservation."""
    # Sender coordination: a per-reservation TRANSACTION-scoped advisory lock,
    # NOT a row lock. The booking path locks all of the evening's reservation
    # rows FOR UPDATE, so holding a row lock across the Resend HTTP call would
    # block concurrent reservations for the same evening. The advisory lock is
    # auto-released at commit/rollback and never taken by the booking path.
    acquired = db.scalar(select(func.pg_try_advisory_xact_lock(email_lock_key(reservation_id))))
    if not acquired:
        db.rollback()
        return False  # another sender is already handling this reservation
    row = db.scalar(select(Reservation).where(Reservation.id == reservation_id))
    if row is None:
        db.rollback()
        return False
    if row.manage_token is None or row.status != "active" or row.email_sent_at is not None:
        db.rollback()  # release the advisory lock; nothing to do
        return False
    settings = get_settings()
    if not settings.resend_api_key:
        db.rollback()
        return False  # email disabled (local dev default)

    restaurant = get_restaurant_by_id(db, row.restaurant_id)
    if restaurant is None or row.customer_id is None:
        db.rollback()
        return False
    customer = db.get(Customer, row.customer_id)
    if customer is None:
        db.rollback()
        return False

    payload = _email_payload(
        restaurant,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        party_size=row.party_size,
        manage_token=row.manage_token,
        customer_email=customer.email,
        customer_name=customer.name,
        base_url=base_url,
    )
    # The advisory lock is held across the provider call on purpose: it makes the
    # send exactly-once locally (a concurrent sender fails pg_try and no-ops).
    # The Idempotency-Key additionally protects against a lost response followed
    # by a retry (Resend dedupes for 24 h).
    try:
        response = httpx.post(
            RESEND_API_URL,
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Idempotency-Key": idempotency_key(reservation_id),
            },
            json=payload,
            timeout=10.0,
        )
        response.raise_for_status()
    except Exception:
        logger.exception(
            "Confirmation email to %s failed; reservation %s stays valid",
            customer.email,
            reservation_id,
        )
        db.rollback()  # provider failure: reservation stays valid, nothing recorded
        return False
    # Conditional mark: only ever writes email_sent_at when still NULL, so a
    # concurrent cancellation/anonymization can never have its state overwritten.
    marked = cast(
        CursorResult,
        db.execute(
            update(Reservation)
            .where(Reservation.id == reservation_id, Reservation.email_sent_at.is_(None))
            .values(email_sent_at=datetime.now(timezone.utc))
        ),
    )
    if marked.rowcount != 1:
        db.rollback()
        return False
    db.commit()  # releases the advisory lock
    return True


def resolve_email_base_url(request_base_url: str) -> str | None:
    """The base URL for cancellation links in emails. PUBLIC_BASE_URL, when
    configured, always wins. In production it MUST be an HTTPS URL — never the
    incoming request host; when missing or not HTTPS, the email is skipped
    (logged) and the reservation stays valid. In development/test, the request
    base URL is used when PUBLIC_BASE_URL is not set."""
    settings = get_settings()
    configured = settings.public_base_url
    if configured:
        if settings.environment == "production" and not configured.startswith("https://"):
            logger.warning(
                "PUBLIC_BASE_URL must be HTTPS in production — skipping confirmation email"
            )
            return None
        return configured
    if settings.environment == "production":
        logger.warning(
            "PUBLIC_BASE_URL is not configured — skipping confirmation email "
            "(production links require a trusted HTTPS base URL)"
        )
        return None
    return request_base_url


def send_confirmation_task(reservation_id: int, base_url: str) -> None:
    """Background-task entry point: send the confirmation email with an
    INDEPENDENT database session, after the response has been sent. The
    reservation is already committed, so a slow/unavailable provider never delays
    the customer-facing confirmation. Any failure is logged and swallowed (ADR-0008).
    """
    from app.database.session import get_session_factory

    db = get_session_factory()()
    try:
        send_confirmation_if_due(db, reservation_id, base_url)
    except Exception:
        logger.exception("Confirmation email task failed for reservation %s", reservation_id)
    finally:
        db.close()
