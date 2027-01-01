"""DTOs for staff authentication (ticket 06, ADR-0010): email + password
login against the HTTP-only cookie session."""

from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    """Staff login credentials."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=255)


class StaffResponse(BaseModel):
    """The logged-in staff user (never includes the password hash)."""

    id: int
    restaurant_id: int
    name: str
    email: str
    role: str
