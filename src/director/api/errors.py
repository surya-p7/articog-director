from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from director.core.errors import AdmissionRejected, DomainError
from director.core.logging import request_id_var
from director.core.metrics import REASONS, bounded, current_metrics

logger = logging.getLogger(__name__)


def _body(code: str, message: str, details: object = None) -> dict:
    return {
        "error": {"code": code, "message": message, "details": details, "request_id": request_id_var.get()}
    }


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, AdmissionRejected) else None
        metrics = current_metrics.get()
        if metrics is not None and isinstance(exc, AdmissionRejected):
            metrics.admission.labels(bounded(exc.details['reason'], REASONS)).inc()
        return JSONResponse(_body(exc.code, exc.message, exc.details), status_code=exc.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(_body("validation_error", "Request validation failed.", details), status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled error", extra={"fields": {"error_type": type(exc).__name__}})
        return JSONResponse(_body("internal_error", "Internal server error."), status_code=500)
