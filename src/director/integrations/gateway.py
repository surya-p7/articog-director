"""Legacy Gateway transport scaffold, not wired to the application.

The endpoint and response conventions here originate in the build guide, not a
verified Gateway implementation. In particular, a bearer token alone does not
establish tenant identity, credit authorization or submission idempotency.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Protocol

import httpx

from director.core.errors import GatewayError, GatewayOutcomeUnknown, GatewayResponseInvalid
from director.domain.models import CompiledPrompt

_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,255}")
MAX_RESPONSE_BYTES = 1024 * 1024


class GatewayClient(Protocol):
    async def submit(self, prompt: CompiledPrompt) -> str: ...

    async def result(self, request_id: str) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def _safe_segment(value: str) -> str:
    if not isinstance(value, str) or not _SEGMENT.fullmatch(value):
        raise GatewayError("Invalid Gateway path identifier.")
    return value


class HttpGatewayClient:
    """Unwired transport for offline contract development; no automatic submission retries."""

    def __init__(
        self, *, base_url: str, api_key: str, timeout_s: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if timeout_s <= 0 or not float("-inf") < timeout_s < float("inf"):
            raise ValueError("Gateway timeout must be positive and finite")
        self._timeout = timeout_s
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            follow_redirects=False,
            trust_env=False,
        )

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        submitting = method == "POST"
        try:
            async with asyncio.timeout(self._timeout):
                async with self._client.stream(method, url, follow_redirects=False, **kwargs) as response:
                    if not 200 <= response.status_code < 300:
                        # Do not expose upstream bodies, URLs, headers or exception text.
                        details = {"upstream_status": response.status_code}
                        if submitting:
                            raise GatewayOutcomeUnknown("Gateway submission outcome is unknown.", details=details)
                        raise GatewayError("Gateway result request failed.", details=details)
                    # Ask for an uncompressed response, and reject compressed responses
                    # rather than expanding an unbounded compressed body in the client.
                    encoding = response.headers.get("content-encoding", "identity").strip().lower()
                    if encoding != "identity":
                        raise GatewayResponseInvalid("Unsupported Gateway response encoding.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise GatewayResponseInvalid("Gateway response exceeds the size limit.")
                        body.extend(chunk)
            data = json.loads(body)
            if not isinstance(data, dict):
                raise GatewayResponseInvalid("Gateway response must be a JSON object.")
            return data
        except GatewayResponseInvalid:
            if submitting:
                raise GatewayOutcomeUnknown("Gateway submission outcome is unknown.") from None
            raise
        except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
            if submitting:
                raise GatewayOutcomeUnknown("Gateway submission outcome is unknown.") from None
            raise GatewayResponseInvalid("Gateway result could not be retrieved or decoded.") from None

    async def submit(self, prompt: CompiledPrompt) -> str:
        endpoint = _safe_segment(prompt.endpoint)
        data = await self._request(
            "POST", f"/api/v1/{endpoint}", json=prompt.gateway_payload,
            headers={"Accept-Encoding": "identity"},
        )
        request_id = data.get("request_id")
        try:
            return _safe_segment(request_id)
        except GatewayError:
            # A successful HTTP response without a usable ID is still ambiguous.
            raise GatewayOutcomeUnknown("Gateway submission did not return a usable identifier.") from None

    async def result(self, request_id: str) -> dict[str, Any]:
        identifier = _safe_segment(request_id)
        return await self._request(
            "GET", f"/api/v1/predictions/{identifier}/result",
            headers={"Accept-Encoding": "identity"},
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class MuapiPilotClient(HttpGatewayClient):
    """Explicit operator-owned MuAPI account; NOT Articog's private Gateway.

    Fixed public origin, documented x-api-key auth, no automatic paid retry.
    This adapter is not injected into the customer API or generation worker.
    """

    def __init__(self, *, api_key: str, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not api_key.strip() or "\r" in api_key or "\n" in api_key:
            raise ValueError("A valid MuAPI key is required")
        client = httpx.AsyncClient(
            base_url="https://api.muapi.ai", headers={"x-api-key": api_key},
            timeout=timeout_s, follow_redirects=False, trust_env=False, transport=transport,
        )
        super().__init__(base_url="https://api.muapi.ai", api_key=api_key, timeout_s=timeout_s, client=client)
        self._owns_client = True

    async def submit_pilot(self, endpoint: str, payload: dict[str, Any]) -> str:
        if endpoint not in ("nano-banana", "seedance-2.5-text-to-video", "seedance-2.5-image-to-video"):
            raise GatewayError("Unsupported MuAPI pilot endpoint.")
        data = await self._request(
            "POST", f"/api/v1/{endpoint}", json=payload, headers={"Accept-Encoding": "identity"},
        )
        try:
            return _safe_segment(data.get("request_id"))
        except GatewayError:
            raise GatewayOutcomeUnknown("MuAPI submission did not return a usable identifier.") from None
