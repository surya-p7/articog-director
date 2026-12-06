from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from director import __version__
from director.api.errors import register_exception_handlers
from director.api.middleware import RequestContextMiddleware
from director.api.routes import health, models, plans
from director.container import Container, build_container
from director.core.config import Settings, get_settings
from director.core.logging import configure_logging


def create_app(settings: Settings | None = None, *, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)
    container = container or build_container(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            await container.start()
            yield
        finally:
            await container.aclose()

    production = settings.env == "production"
    app = FastAPI(
        title="Articog Director",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None,
        openapi_url=None if production else "/openapi.json",
    )
    app.state.container = container

    app.add_middleware(RequestContextMiddleware)
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST"],
            allow_headers=["X-API-Key", "Content-Type", "X-Request-ID", "Idempotency-Key"],
        )
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(models.router, prefix="/v1")
    app.include_router(plans.router, prefix="/v1")
    return app
