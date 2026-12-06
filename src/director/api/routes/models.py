from __future__ import annotations

from fastapi import APIRouter, Depends

from director.api.deps import Principal, get_container, get_principal
from director.container import Container
from director.models.spec import ModelSpec

router = APIRouter(tags=["models"])


@router.get("/models", response_model=list[ModelSpec])
async def list_models(
    _: Principal = Depends(get_principal), container: Container = Depends(get_container)
) -> list[ModelSpec]:
    return container.registry.list()
