"""Ticket 10: the backend serves the compiled Svelte SPA from frontend/dist.

API, health and docs routes are registered before the SPA catch-all, so they
keep their normal behaviour; unknown /api paths and missing assets keep JSON
404s; client-side routes (e.g. /cancel/{token}) serve index.html so deep
links and refreshes work. Without a built frontend the API still works and
the SPA answers 503; in production a missing frontend fails fast at startup.
"""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database.session import get_db
from app.main import app, create_app


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def dist(tmp_path, monkeypatch):
    """A fake compiled frontend: index.html + one asset + one public file."""
    import app.main as main_module

    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><title>SPA</title><div id=app></div>")
    (dist_dir / "assets" / "app.js").write_text("console.log('app')")
    (dist_dir / "forrest.webp").write_bytes(b"RIFFfake")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", dist_dir)
    return dist_dir


def test_spa_serves_index_for_root_and_client_routes(client, dist):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "SPA" in response.text
    # deep link (e.g. a cancellation link) survives a refresh
    response = client.get(f"/cancel/{uuid.uuid4()}")
    assert response.status_code == 200
    assert "SPA" in response.text


def test_spa_serves_existing_assets_and_public_files(client, dist):
    response = client.get("/assets/app.js")
    assert response.status_code == 200
    assert "console.log" in response.text
    response = client.get("/forrest.webp")
    assert response.status_code == 200


def test_missing_asset_and_unknown_api_path_keep_json_404(client, dist):
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/assets/missing.js").json() == {"detail": "Not Found"}
    assert client.get("/api/no-such-endpoint").status_code == 404
    assert client.get("/api/no-such-endpoint").json() == {"detail": "Not Found"}


def test_api_routes_still_work_with_frontend_present(client, dist, db_session):
    assert client.get("/health").json() == {"status": "ok"}
    # availability 404s only when unconfigured — not shadowed by the SPA
    assert client.get("/api/availability", params={"date": "2027-01-05", "party_size": 2}).status_code in (200, 404)


def test_without_frontend_build_api_works_and_spa_is_503(client, tmp_path, monkeypatch):
    import app.main as main_module

    monkeypatch.setattr(main_module, "FRONTEND_DIST", tmp_path / "no-dist")
    assert client.get("/health").status_code == 200
    response = client.get("/")
    assert response.status_code == 503
    assert "not built" in response.json()["detail"]
    # unknown API paths still JSON 404 (not swallowed by the SPA fallback)
    assert client.get("/api/nope").status_code == 404


def test_production_fails_fast_without_frontend_build(tmp_path, monkeypatch):
    import app.main as main_module

    class FakeSettings:
        environment = "production"
        secret_key = "test-secret"

    monkeypatch.setattr(main_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(main_module, "FRONTEND_DIST", tmp_path / "no-dist")
    with pytest.raises(RuntimeError, match="frontend/dist"):
        create_app()


def test_production_starts_when_frontend_is_built(dist, monkeypatch):
    import app.main as main_module

    class FakeSettings:
        environment = "production"
        secret_key = "test-secret"

    monkeypatch.setattr(main_module, "get_settings", lambda: FakeSettings())
    built_app = create_app()  # must not raise: dist/index.html exists
    assert built_app is not None
