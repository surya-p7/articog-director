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
# Match only known route shapes. Included FastAPI routers may not expose a
# route object to the outer middleware, depending on the framework version.
# Never return the raw path or interpolate a client-supplied identifier.
_STATIC_ROUTES = frozenset(route for route in ROUTES if "{" not in route)
_PLAN_ROUTE = re.compile(r"/v1/plans/[^/]+")
_RECOMPILE_ROUTE = re.compile(r"/v1/plans/[^/]+/recompile")
_KEYFRAME_ROUTE = re.compile(r"/v1/plans/[^/]+/keyframes")
_REVISION_ROUTE = re.compile(r"/v1/plans/[^/]+/revise-shot")
_PROJECT_ROUTE = re.compile(r"/v1/projects/[^/]+")


def metric_route(path: str) -> str:
    if path in _STATIC_ROUTES:
        return path
    if _PLAN_ROUTE.fullmatch(path):
        return "/v1/plans/{plan_id}"
    if _RECOMPILE_ROUTE.fullmatch(path):
        return "/v1/plans/{plan_id}/recompile"
    if _KEYFRAME_ROUTE.fullmatch(path):
        return "/v1/plans/{plan_id}/keyframes"
    if _REVISION_ROUTE.fullmatch(path):
        return "/v1/plans/{plan_id}/revise-shot"
    if _PROJECT_ROUTE.fullmatch(path):
        return "/v1/projects/{project_id}"
    return "other"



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
            route = metric_route(request.url.path)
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
