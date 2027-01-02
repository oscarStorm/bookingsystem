"""Application entrypoint: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`."""

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from app.api import admin, auth, availability, health, reservations
from app.api import settings as settings_api
from app.config.settings import get_settings


def create_app() -> FastAPI:
    """Build the FastAPI app, mount all routers, and map request-validation
    failures to HTTP 400 with field errors (the API contract uses 400 for
    invalid input, not 422). The session middleware provides the HTTP-only
    signed cookie that carries the staff session (ADR-0010, no JWT)."""
    app = FastAPI(title="Restaurant Booking System")

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"detail": jsonable_encoder(exc.errors())})

    settings = get_settings()
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="session",
        max_age=8 * 60 * 60,  # 8 hours
        same_site="lax",
        # Secure cookies automatically in production (served over HTTPS);
        # local development stays on plain HTTP.
        https_only=settings.environment == "production",
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(availability.router)
    app.include_router(reservations.router)
    app.include_router(admin.router)
    app.include_router(settings_api.router)
    return app


app = create_app()
