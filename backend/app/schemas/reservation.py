"""DTOs for the customer write path: creating reservations and the public
manage-token cancellation endpoints (ticket 04)."""

import re
import uuid
from datetime import datetime

import phonenumbers
from pydantic import BaseModel, EmailStr, Field, field_validator

MAX_CUSTOMER_NOTE_LENGTH = 1000

# Ticket 10 phone rules: Danish numbers are exactly eight national digits
# excluding +45 (libphonenumber's validity metadata is stricter than the Danish
# plan we accept, so DK is checked by length, not by is_valid_number). All
# other countries must arrive as a full international number and are
# validated against their numbering plan. Storage is always E.164.
_DK_CALLING_CODE = "45"
_PHONE_SEPARATORS = re.compile(r"[()\s-]")
_PHONE_CHARS = re.compile(r"\+?[0-9]+")
_DK_NATIONAL = re.compile(r"[0-9]{8}")

PHONE_ERROR = (
    "Enter a valid phone number: Danish numbers are exactly 8 digits "
    "(optionally prefixed +45); other countries need the full international "
    "number in E.164 format (leading +)."
)


def normalize_phone(raw: str) -> str:
    """Validate and normalize a phone string to E.164 for storage.

    Accepts `12345678`, `12 34 56 78` and `+45 12 34 56 78` (all ->
    `+4512345678`, prefix applied once); unprefixed input is interpreted as
    Danish. International input must be a valid number for its country.
    Raises ValueError with a field-friendly message otherwise.
    """
    compact = _PHONE_SEPARATORS.sub("", raw.strip())
    if not _PHONE_CHARS.fullmatch(compact):
        raise ValueError(PHONE_ERROR)
    if compact.startswith("+"):
        try:
            parsed = phonenumbers.parse(compact, None)
        except phonenumbers.NumberParseException as exc:
            raise ValueError(PHONE_ERROR) from exc
        if phonenumbers.region_code_for_number(parsed) == "DK":
            national = str(parsed.national_number)
            if len(national) != 8:
                raise ValueError(PHONE_ERROR)
            return f"+{_DK_CALLING_CODE}{national}"
        if not phonenumbers.is_valid_number(parsed):
            raise ValueError(PHONE_ERROR)
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    # Unprefixed input is Danish: exactly eight national digits.
    if _DK_NATIONAL.fullmatch(compact):
        return f"+{_DK_CALLING_CODE}{compact}"
    raise ValueError(PHONE_ERROR)


class ReservationCreate(BaseModel):
    """Online booking request. Email is contact info, not an identity
    (ADR-0007); a dedicated customer row is created per reservation."""

    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    phone: str = Field(min_length=3, max_length=50)
    party_size: int = Field(ge=1)
    starts_at: datetime  # one of the slots returned by GET /api/availability
    customer_note: str | None = Field(default=None, max_length=MAX_CUSTOMER_NOTE_LENGTH)

    @field_validator("phone")
    @classmethod
    def _valid_phone(cls, value: str) -> str:
        """Ticket 10: the public API enforces the same phone rules as the
        customer form; invalid input is a 400 phone field error and creates
        no reservation. Valid input is stored normalized to E.164."""
        return normalize_phone(value)


class AllocatedTable(BaseModel):
    table_id: int
    table_number: int


class ReservationResponse(BaseModel):
    id: int
    starts_at: datetime
    ends_at: datetime
    party_size: int
    status: str
    source: str
    customer_note: str | None
    tables: list[AllocatedTable]
    manage_token: uuid.UUID | None  # secret bearer capability for cancellation
    cancellation_link: str | None


class ConflictResponse(BaseModel):
    """409 body: the slot is gone; these slots are still bookable."""

    detail: str
    alternative_slots: list[datetime]
