"""Application entrypoint: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`."""

from fastapi import FastAPI

from app.api import availability, health


def create_app() -> FastAPI:
    """Build the FastAPI app and mount all routers."""
    app = FastAPI(title="Restaurant Booking System")
    app.include_router(health.router)
    app.include_router(availability.router)
    return app


app = create_app()
