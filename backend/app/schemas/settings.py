"""DTOs for the staff admin settings API (ticket 12): restaurant record,
booking rules, per-weekday opening hours, and tables. All endpoints require a
staff session; update payloads use partial (PATCH) semantics."""

from datetime import time

from pydantic import BaseModel, Field, field_validator

# Upper bounds mirror the service-level caps (services/settings.py) — values
# beyond them overflow date arithmetic or are operationally meaningless.
MAX_BOOKING_HORIZON_DAYS = 3650
MAX_DURATION_OR_BUFFER_MINUTES = 10080
MAX_SLOT_INTERVAL_MINUTES = 1440


def _reject_timezone(value: time, field: str) -> time:
    """Settings times are restaurant-local wall-clock times; a timezone suffix
    like 17:30:00Z is invalid (the timezone lives on the restaurant record)."""
    if value.tzinfo is not None:
        raise ValueError(f"{field} must be a restaurant-local time without a timezone")
    return value


class RestaurantSettingsUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)  # IANA name
    booking_horizon_days: int | None = Field(default=None, ge=1, le=MAX_BOOKING_HORIZON_DAYS)


class RestaurantSettingsResponse(BaseModel):
    id: int
    name: str
    timezone: str
    booking_horizon_days: int


class BookingRulesUpdate(BaseModel):
    """Partial update of the booking rules; unset fields keep their values.
    Field-level bounds are validated here (400 via the app's validation
    handler); cross-field rules live in the service."""

    slot_interval_minutes: int | None = Field(default=None, ge=1, le=MAX_SLOT_INTERVAL_MINUTES)
    reservation_duration_minutes: int | None = Field(
        default=None, ge=1, le=MAX_DURATION_OR_BUFFER_MINUTES
    )
    buffer_minutes: int | None = Field(default=None, ge=0, le=MAX_DURATION_OR_BUFFER_MINUTES)
    max_online_party_size: int | None = Field(default=None, ge=1)
    first_seating_start: time | None = None
    first_seating_last_start: time | None = None
    max_seatings_per_table: int | None = Field(default=None, ge=1)

    @field_validator("first_seating_start", "first_seating_last_start")
    @classmethod
    def _local_time(cls, value: time | None, info) -> time | None:
        if value is not None:
            _reject_timezone(value, info.field_name)
        return value


class BookingRulesResponse(BaseModel):
    id: int
    restaurant_id: int
    slot_interval_minutes: int
    reservation_duration_minutes: int
    buffer_minutes: int
    max_online_party_size: int
    first_seating_start: time
    first_seating_last_start: time
    max_seatings_per_table: int


class OpeningHoursUpsert(BaseModel):
    """One weekday's hours in restaurant-local time. close_time <= open_time
    means closing on the following day (00:00 = next midnight, ADR-0004)."""

    open_time: time
    kitchen_close_time: time
    close_time: time

    @field_validator("open_time", "kitchen_close_time", "close_time")
    @classmethod
    def _local_time(cls, value: time, info) -> time:
        return _reject_timezone(value, info.field_name)


class OpeningHoursResponse(BaseModel):
    """One weekday; all three times null means the weekday is closed."""

    day_of_week: int  # 0 = Monday … 6 = Sunday
    open_time: time | None
    kitchen_close_time: time | None
    close_time: time | None


class TableCreate(BaseModel):
    table_number: int = Field(ge=1)
    capacity: int = Field(ge=1)
    enclave_id: int | None = None  # NULL = the table cannot be combined
    allocation_priority: int = 0
    is_active: bool = True


class TableUpdate(BaseModel):
    """Partial table update. `clear_enclave: true` sets enclave_id back to NULL
    (takes precedence over enclave_id)."""

    table_number: int | None = Field(default=None, ge=1)
    capacity: int | None = Field(default=None, ge=1)
    enclave_id: int | None = None
    clear_enclave: bool = False
    allocation_priority: int | None = None
    is_active: bool | None = None


class TableResponse(BaseModel):
    id: int
    table_number: int
    capacity: int
    enclave_id: int | None
    allocation_priority: int
    is_active: bool
