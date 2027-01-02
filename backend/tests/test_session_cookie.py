"""Session cookie policy (ticket 06, ADR-0010): the HTTP-only session cookie
must be marked Secure automatically when ENVIRONMENT=production, while local
development keeps plain HTTP."""

from starlette.middleware.sessions import SessionMiddleware

import app.main as main_mod
from app.config.settings import Settings


def _session_middleware_kwargs(app) -> dict:
    for middleware in app.user_middleware:
        if middleware.cls is SessionMiddleware:
            return middleware.kwargs
    raise AssertionError("SessionMiddleware not registered")


def _settings(environment: str) -> Settings:
    return Settings(
        environment=environment,  # type: ignore[arg-type]
        database_url="postgresql://u:p@localhost/db",
        secret_key="test-secret",
    )


def test_secure_cookie_in_production(monkeypatch, tmp_path):
    monkeypatch.setattr(main_mod, "get_settings", lambda: _settings("production"))
    # ticket 10: production requires the built SPA at frontend/dist — provide a
    # fake one so create_app() does not fail fast here.
    (tmp_path / "index.html").write_text("<!doctype html>")
    monkeypatch.setattr(main_mod, "FRONTEND_DIST", tmp_path)
    kwargs = _session_middleware_kwargs(main_mod.create_app())
    assert kwargs["https_only"] is True


def test_plain_http_cookie_in_development(monkeypatch):
    monkeypatch.setattr(main_mod, "get_settings", lambda: _settings("development"))
    kwargs = _session_middleware_kwargs(main_mod.create_app())
    assert kwargs["https_only"] is False


def test_plain_http_cookie_in_test(monkeypatch):
    monkeypatch.setattr(main_mod, "get_settings", lambda: _settings("test"))
    kwargs = _session_middleware_kwargs(main_mod.create_app())
    assert kwargs["https_only"] is False
