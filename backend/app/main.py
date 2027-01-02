"""Application entrypoint: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from app.api import admin, auth, availability, health, reservations, venue
from app.api import settings as settings_api
from app.config.settings import get_settings

# Compiled customer SPA (ticket 10+): `npm run build` in frontend/ produces
# this directory. Backend-only development and tests work without it.
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _frontend_index() -> Path | None:
    """The SPA entry document, or None when the frontend was never built."""
    index = FRONTEND_DIST / "index.html"
    return index if index.is_file() else None


def create_app() -> FastAPI:
    """Build the FastAPI app, mount all routers, and map request-validation
    failures to HTTP 400 with field errors (the API contract uses 400 for
    invalid input, not 422). The session middleware provides the HTTP-only
    signed cookie that carries the staff session (ADR-0010, no JWT)."""
    settings = get_settings()
    if settings.environment == "production" and _frontend_index() is None:
        # Fail clearly: a packaged production runtime must ship its frontend.
        raise RuntimeError(
            "ENVIRONMENT=production requires the built SPA at frontend/dist — "
            "run `npm ci && npm run build` in frontend/ before starting."
        )

    app = FastAPI(title="Restaurant Booking System")

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"detail": jsonable_encoder(exc.errors())})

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

    # API, health and docs routes are registered FIRST so the SPA catch-all
    # below can never shadow them.
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(availability.router)
    app.include_router(reservations.router)
    app.include_router(venue.router)
    app.include_router(admin.router)
    app.include_router(settings_api.router)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        """Serve the compiled Svelte SPA (ticket 10+): existing files from
        frontend/dist, index.html for client-side routes (deep links and
        refreshes), JSON 404 for unknown /api paths and missing assets.
        Registered last, so it only sees paths no API route matched."""
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        index = _frontend_index()
        if index is None:
            # Backend-only development/tests: the API still works, the SPA
            # answers with a clear 503 instead of a routing error.
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "Frontend is not built — run `npm ci && npm run build` "
                    "in frontend/ (the API under /api is available)."
                },
            )
        candidate = (FRONTEND_DIST / full_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(FRONTEND_DIST.resolve()):
            return FileResponse(candidate)
        if "." in full_path.rsplit("/", 1)[-1]:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        return FileResponse(index)

    return app


app = create_app()
