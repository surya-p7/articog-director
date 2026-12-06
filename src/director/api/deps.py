from __future__ import annotations

import secrets
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from director.container import Container
from director.core.errors import Unauthorized

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class Principal:
    tenant_id: str


def get_container(request: Request) -> Container:
    return request.app.state.container


async def get_principal(
    container: Container = Depends(get_container), api_key: str | None = Depends(_api_key_header)
) -> Principal:
    keys = container.settings.api_key_map
    if not keys:
        if container.settings.env in ("local", "test"):
            return Principal(tenant_id="local")
        raise Unauthorized("Authentication is not configured.")
    if not api_key:
        raise Unauthorized("Missing X-API-Key header.")
    matched: str | None = None
    for key, tenant in keys.items():  # compare against all keys: no early exit timing signal
        if secrets.compare_digest(key.encode(), api_key.encode()):
            matched = tenant
    if matched is None:
        raise Unauthorized("Invalid API key.")
    return Principal(tenant_id=matched)
