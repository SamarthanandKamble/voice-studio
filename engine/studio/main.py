"""The engine. Start it with: python -m studio"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from studio.api import live, members, voices
from studio.config import ENGINE_DIR, get_settings
from studio.security import origin_allowed
from studio.services import build_services

_PAGE_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)


def migrate() -> None:
    config = Config()
    config.set_main_option("script_location", str(ENGINE_DIR / "migrations"))
    command.upgrade(config, "head")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    migrate()
    app.state.services = build_services()
    app.state.services.training.start()
    yield
    app.state.services.live.close_all()
    app.state.services.training.shutdown()


app = FastAPI(title="Voice Studio engine", version="0.2.0", lifespan=lifespan)
# Refusing other host names stops websites from reaching the engine through DNS tricks.
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", get_settings().host]
)
for module in (members, voices, live):
    app.include_router(module.router, prefix="/api")


@app.middleware("http")
async def _same_page_only(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if request.method not in ("GET", "HEAD") and not origin_allowed(request):
        return JSONResponse({"detail": "This page may not use the engine."}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = _PAGE_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# The built page (web/dist). Last, so that it never hides an API address.
if (PAGE_DIR := ENGINE_DIR.parent / "web" / "dist").is_dir():
    app.mount("/", StaticFiles(directory=PAGE_DIR, html=True))
