from __future__ import annotations

import logging
import re
from time import perf_counter
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from director.core.logging import request_id_var

logger = logging.getLogger("director.access")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request id (honouring a sane inbound X-Request-ID), echoes it, logs each request."""

    async def dispatch(self, request: Request, call_next) -> Response:
        inbound = request.headers.get("x-request-id", "")
        request_id = inbound if _SAFE_ID.match(inbound) else uuid4().hex
        token = request_id_var.set(request_id)
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            logger.info(
                "request",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": status,
                        "ms": round((perf_counter() - start) * 1000, 1),
                    }
                },
            )
            request_id_var.reset(token)
