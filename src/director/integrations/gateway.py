"""Client for the Articog gateway (build guide, Phase 4/8): submit a compiled prompt as a job and poll it.

NOTE: the guide's gateway authenticates users by Supabase cookie. Service-to-service calls need an
additional server-token path on the gateway (e.g. a bearer token that also carries the user id).
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx

from director.core.errors import GatewayError
from director.domain.models import CompiledPrompt


class GatewayClient(Protocol):
    async def submit(self, prompt: CompiledPrompt) -> str: ...

    async def result(self, request_id: str) -> dict[str, Any]: ...


class HttpGatewayClient:
    def __init__(
        self, *, base_url: str, api_key: str, timeout_s: float = 30.0, client: httpx.AsyncClient | None = None
    ) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise GatewayError(f"Gateway unreachable: {exc}") from exc
        if response.status_code >= 400:
            detail = response.text[:300]
            raise GatewayError(f"Gateway returned {response.status_code}", details=detail)
        return response.json()

    async def submit(self, prompt: CompiledPrompt) -> str:
        data = await self._request("POST", f"/api/v1/{prompt.endpoint}", json=prompt.gateway_payload)
        return data["request_id"]

    async def result(self, request_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/api/v1/predictions/{request_id}/result")

    async def aclose(self) -> None:
        await self._client.aclose()
