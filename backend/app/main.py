"""Application entrypoint: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`."""

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import availability, health, reservations


def create_app() -> FastAPI:
    """Build the FastAPI app, mount all routers, and map request-validation
    failures to HTTP 400 with field errors (the API contract uses 400 for
    invalid input, not 422)."""
    app = FastAPI(title="Restaurant Booking System")

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"detail": jsonable_encoder(exc.errors())})

    app.include_router(health.router)
    app.include_router(availability.router)
    app.include_router(reservations.router)
    return app


app = create_app()
