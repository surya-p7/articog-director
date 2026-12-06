from __future__ import annotations

import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from director import __version__
from director.api.body_guard import BodyGuardMiddleware
from director.api.errors import register_exception_handlers
from director.api.middleware import RequestContextMiddleware
from director.api.routes import health, models, plans, projects
from director.container import Container, build_container
from director.core.config import Settings, get_settings
from director.core.logging import configure_logging
from director.core.metrics import Metrics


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
    app.state.metrics = Metrics() if settings.metrics_enabled else None

    if settings.metrics_enabled:
        assert settings.metrics_token is not None
        expected = ('Bearer ' + settings.metrics_token.get_secret_value()).encode()

        @app.get('/metrics', include_in_schema=False)
        async def scrape(request: Request) -> Response:
            supplied = request.headers.get('authorization', '').encode()
            if not secrets.compare_digest(supplied, expected):
                return Response(status_code=401, headers={'WWW-Authenticate': 'Bearer'})
            return Response(app.state.metrics.render(), media_type='text/plain; version=0.0.4; charset=utf-8',
                            headers={'Cache-Control': 'no-store'})

    app.add_middleware(BodyGuardMiddleware, max_bytes=settings.max_request_bytes,
                       timeout_s=settings.request_body_timeout_s)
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
    app.include_router(projects.router, prefix="/v1")
    return app
