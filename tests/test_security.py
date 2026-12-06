import asyncio

import httpx
import pytest

from director.app import create_app
from director.core.config import Settings


async def test_large_body_rejected_before_processing(settings, headers):
    app = create_app(settings.model_copy(update={"max_request_bytes": 1024}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/v1/plans", content=b"x" * 1025, headers=headers)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "request_too_large"
        assert response.headers["x-request-id"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"


async def test_chunked_body_is_bounded(settings, headers):
    app = create_app(settings.model_copy(update={"max_request_bytes": 1024}))

    async def chunks():
        yield b"x" * 600
        yield b"y" * 600

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/v1/plans", content=chunks(), headers=headers)
        assert response.status_code == 413


async def test_body_timeout_and_encoding(settings, headers):
    app = create_app(settings.model_copy(update={"request_body_timeout_s": 0.01}))

    async def slow():
        yield b"x"
        await asyncio.sleep(1)
        yield b"y"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/v1/plans", content=slow(), headers=headers)
        assert response.status_code == 408
        response = await client.post("/v1/plans", content=b"x", headers=headers | {"Content-Encoding": "gzip"})
        assert response.status_code == 415


async def test_normal_request_and_security_headers(client, idea, headers):
    response = await client.post("/v1/plans", json=idea, headers=headers)
    assert response.status_code == 201
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert (await client.get("/healthz")).status_code == 200


def test_duplicate_keys_rejected():
    with pytest.raises(ValueError, match="Duplicate API key"):
        Settings(_env_file=None, api_keys="a:same,b:same")


def test_production_guards():
    base = dict(_env_file=None, env="production", llm_provider="openai",
                api_keys="tenant:" + "k" * 32, storage_backend="postgres",
                database_url="postgresql://example.invalid/db", admission_enabled=True)
    assert Settings(**base).env == "production"
    for update in (
        {"storage_backend": "memory"},
        {"admission_enabled": False},
        {"api_keys": "a:short"},
        {"cors_origins": "*"},
        {"cors_origins": "http://example.invalid"},
        {"llm_base_url": "http://example.invalid/v1"},
    ):
        with pytest.raises(ValueError):
            Settings(**(base | update))
