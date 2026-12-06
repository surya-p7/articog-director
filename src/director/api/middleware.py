from __future__ import annotations

import logging
import re
from time import perf_counter
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from director.core.logging import request_id_var
from director.core.metrics import METHODS, ROUTES, bounded, current_metrics

logger = logging.getLogger("director.access")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request id (honouring a sane inbound X-Request-ID), echoes it, logs each request."""

    async def dispatch(self, request: Request, call_next) -> Response:
        inbound = request.headers.get("x-request-id", "")
        request_id = inbound if _SAFE_ID.fullmatch(inbound) else uuid4().hex
        token = request_id_var.set(request_id)
        metrics = getattr(request.app.state, 'metrics', None)
        if request.url.path == '/metrics':
            metrics = None
        metrics_token = current_metrics.set(metrics)
        if metrics is not None:
            metrics.http_active.inc()
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            elapsed = perf_counter() - start
            route = bounded(getattr(request.scope.get('route'), 'path', ''), ROUTES)
            if metrics is not None:
                metrics.observe_http(request.method, route, status, elapsed)
                metrics.http_active.dec()
            current_metrics.reset(metrics_token)
            logger.info(
                "request",
                extra={
                    "fields": {
                        "method": bounded(request.method, METHODS),
                        "route": route,
                        "status": status,
                        "ms": round(elapsed * 1000, 1),
                    }
                },
            )
            request_id_var.reset(token)
