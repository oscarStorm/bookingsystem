"""DTOs for the customer write path: creating reservations and the public
manage-token cancellation endpoints (ticket 04)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

MAX_CUSTOMER_NOTE_LENGTH = 1000


class ReservationCreate(BaseModel):
    """Online booking request. Email is contact info, not an identity
    (ADR-0007); a dedicated customer row is created per reservation."""

    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    phone: str = Field(min_length=3, max_length=50)
    party_size: int = Field(ge=1)
    starts_at: datetime  # one of the slots returned by GET /api/availability
    customer_note: str | None = Field(default=None, max_length=MAX_CUSTOMER_NOTE_LENGTH)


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
