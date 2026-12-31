"""Serving the built frontend.

These matter because the failure they guard against is silent: a catch-all
that swallows `/api/...` returns index.html with a 200, and the page then
fails to parse HTML as JSON somewhere far from the cause.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web import mount_frontend


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    build = tmp_path / "dist"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html><title>VoiceDesk</title>")
    (build / "assets" / "index-abc123.js").write_text("console.log(1)")
    (build / "favicon.svg").write_text("<svg/>")
    return build


def _app(dist: Path) -> tuple[FastAPI, bool]:
    app = FastAPI()

    @app.get("/api/thing")
    async def thing() -> dict[str, str]:
        return {"ok": "yes"}

    mounted = mount_frontend(app, dist)
    return app, mounted


def test_missing_build_is_not_an_error(tmp_path: Path) -> None:
    """A checkout with no frontend build still runs the API."""
    app, mounted = _app(tmp_path / "nothing-here")
    assert mounted is False
    with TestClient(app) as client:
        assert client.get("/api/thing").json() == {"ok": "yes"}


def test_serves_the_page_at_the_root(dist: Path) -> None:
    app, mounted = _app(dist)
    assert mounted is True
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "VoiceDesk" in response.text


def test_client_routes_get_the_page(dist: Path) -> None:
    """/staff is a React route, not a file — it must still load."""
    with TestClient(_app(dist)[0]) as client:
        assert "VoiceDesk" in client.get("/staff").text


def test_real_files_are_served_as_themselves(dist: Path) -> None:
    with TestClient(_app(dist)[0]) as client:
        assert client.get("/favicon.svg").text == "<svg/>"
        assert "console.log" in client.get("/assets/index-abc123.js").text


def test_api_routes_are_not_swallowed(dist: Path) -> None:
    """The whole point: the catch-all must not shadow the API."""
    with TestClient(_app(dist)[0]) as client:
        assert client.get("/api/thing").json() == {"ok": "yes"}


def test_unknown_api_paths_404_rather_than_returning_html(dist: Path) -> None:
    """A fetch to a mistyped API URL should fail honestly."""
    with TestClient(_app(dist)[0]) as client:
        response = client.get("/api/nope")
        assert response.status_code == 404
        assert "<!doctype html>" not in response.text.lower()


def test_cannot_escape_the_build_directory(dist: Path) -> None:
    """A traversal attempt gets the page, not a file from the image."""
    secret = dist.parent / "secret.txt"
    secret.write_text("do not serve me")
    with TestClient(_app(dist)[0]) as client:
        response = client.get("/../secret.txt")
        assert "do not serve me" not in response.text
