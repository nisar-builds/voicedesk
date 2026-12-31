"""Serving the built React app from the same origin as the API.

Only used by the Docker image. In development Vite serves the pages and
proxies the API, which is why this module is a no-op when `web/dist` is not
there — running `uvicorn` from a checkout must not require a frontend build.

Same origin matters for more than tidiness: the microphone permission is
granted per origin, and a cross-origin setup would ask for it again on a page
the caller has already trusted, as well as putting a CORS preflight in front
of every turn.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

__all__ = ["mount_frontend"]

log = logging.getLogger("voicedesk.web")

# Anything the API owns. A request that starts with one of these is never
# answered with index.html, so a typo in a fetch URL gets an honest 404
# instead of a page that cannot explain itself.
API_PREFIXES = ("/api", "/text", "/voice", "/ws", "/health", "/docs", "/openapi.json", "/redoc")


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    """Serve `dist` at `/`, falling back to index.html for client routes."""
    index = dist / "index.html"
    if not index.is_file():
        log.info("no frontend build at %s — serving the API only", dist)
        return False

    assets = dist / "assets"
    if assets.is_dir():
        # Hashed filenames, so they can be cached hard.
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(request: Request, path: str) -> FileResponse:
        if any(request.url.path.startswith(p) for p in API_PREFIXES):
            # Let FastAPI's own 404 answer, rather than returning a page with
            # a 200 that a fetch() will try to parse as JSON.
            raise HTTPException(status_code=404, detail="Not found")

        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        return FileResponse(index)

    log.info("serving the frontend from %s", dist)
    return True
