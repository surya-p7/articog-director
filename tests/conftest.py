from __future__ import annotations

import httpx
import pytest

from director.app import create_app
from director.core.config import Settings
from director.domain.models import Asset, IdeaRequest


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        llm_provider="fake",
        api_keys="acme:key-acme,beta:key-beta",
        log_json=False,
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def headers() -> dict[str, str]:
    return {"X-API-Key": "key-acme"}


def make_asset(id: str, role: str = "product", label: str | None = None, **kw) -> dict:
    return {"id": id, "url": f"https://files.articog.in/{id}.png", "role": role, "label": label or id, **kw}


@pytest.fixture
def idea() -> dict:
    return {
        "idea": "A 20 second summer ad for our cold brew coffee can",
        "platform": "tiktok",
        "duration_seconds": 20,
        "assets": [
            make_asset("can1", "product", "our cold brew can", description="matte teal aluminium can")
        ],
    }


@pytest.fixture
def idea_model(idea) -> IdeaRequest:
    return IdeaRequest.model_validate(idea)


__all__ = ["Asset", "make_asset"]
