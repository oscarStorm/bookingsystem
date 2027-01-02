"""DTOs for the staff admin reservation API (ticket 06): per-date evening
list, staff create (phone/walk-in) with recorded overrides, cancel, lock."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.schemas.reservation import MAX_CUSTOMER_NOTE_LENGTH, AllocatedTable

MAX_OVERRIDE_REASON_LENGTH = 500
MAX_NOTE_LENGTH = 2000


class AdminReservationCreate(BaseModel):
    """Staff-created reservation (phone or walk-in). May depart from the
    online policies — seating windows, slot grid, duration, online party-size
    limit, max seatings per table — when `override_reason` explains why; the
    kitchen cutoff, closing time, capacity, buffer and conflicts are never
    overridable (enforced by the service, not the schema)."""

    source: Literal["phone", "walk_in"]
    starts_at: datetime  # any time; need not be on the slot grid
    party_size: int = Field(ge=1)
    duration_minutes: int | None = Field(default=None, ge=1)  # default: booking rules
    name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, min_length=3, max_length=50)
    customer_note: str | None = Field(default=None, max_length=MAX_CUSTOMER_NOTE_LENGTH)
    override_reason: str | None = Field(default=None, max_length=MAX_OVERRIDE_REASON_LENGTH)


class MoveRequest(BaseModel):
    """Staff move (ADR-0006): the target allocation as a list of table ids —
    a single table or one same-enclave combination."""

    table_ids: list[int] = Field(min_length=1)


class TableNoteCreate(BaseModel):
    """A staff note on a table; expires_at is optional and must be future."""

    content: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)
    expires_at: datetime | None = None


class TableNoteResponse(BaseModel):
    id: int
    table_id: int
    staff_id: int
    content: str
    created_at: datetime
    expires_at: datetime | None


class CustomerContact(BaseModel):
    """The reservation's customer contact (absent for anonymous walk-ins)."""

    id: int
    name: str
    email: str
    phone: str


class AdminReservationResponse(BaseModel):
    """One reservation in the admin per-date list / after a staff action."""

    id: int
    starts_at: datetime
    ends_at: datetime
    party_size: int
    status: str
    source: str
    is_locked: bool
    customer_note: str | None
    override_reason: str | None
    customer: CustomerContact | None  # None for anonymous walk-ins
    tables: list[AllocatedTable]
    created_at: datetime
