from __future__ import annotations

from fastapi import APIRouter, Depends

from director.api.deps import get_container
from director.container import Container
from director.core.errors import StorageUnavailable

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(container: Container = Depends(get_container)) -> dict[str, str]:
    """Readiness: confirm configured plan storage is available."""
    if not await container.ready():
        raise StorageUnavailable("Plan storage is not ready.")
    return {"status": "ready"}
