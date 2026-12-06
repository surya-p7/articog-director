"""Bounded request buffering before FastAPI parses JSON, including chunked bodies."""
from __future__ import annotations

import asyncio

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from director.core.logging import request_id_var


class BodyGuardMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int, timeout_s: float) -> None:
        self.app, self.max_bytes, self.timeout_s = app, max_bytes, timeout_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def protected_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in (
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cache-control", b"no-store"),
                ):
                    if name not in present:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        async def reject(status: int, code: str, message: str) -> None:
            response = JSONResponse(
                {"error": {"code": code, "message": message, "details": None,
                           "request_id": request_id_var.get()}},
                status_code=status,
            )
            await response(scope, receive, protected_send)

        headers = scope.get("headers", [])
        lengths = [value for name, value in headers if name.lower() == b"content-length"]
        encodings = [value for name, value in headers if name.lower() == b"content-encoding"]
        transfer = [value for name, value in headers if name.lower() == b"transfer-encoding"]
        declared = None
        if lengths:
            if len(lengths) != 1 or transfer or len(lengths[0]) > 20 or not lengths[0].isdigit():
                await reject(400, "invalid_content_length", "Invalid request body length.")
                return
            declared = int(lengths[0])
            if declared > self.max_bytes:
                await reject(413, "request_too_large", "Request body exceeds the configured limit.")
                return
        if encodings and (len(encodings) != 1 or encodings[0].strip().lower() != b"identity"):
            await reject(415, "unsupported_content_encoding", "Compressed request bodies are not supported.")
            return

        body = bytearray()
        try:
            async with asyncio.timeout(self.timeout_s):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > self.max_bytes:
                        await reject(413, "request_too_large", "Request body exceeds the configured limit.")
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await reject(408, "request_body_timeout", "Request body read deadline exceeded.")
            return
        if declared is not None and declared != len(body):
            await reject(400, "invalid_content_length", "Invalid request body length.")
            return

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, protected_send)
