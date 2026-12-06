import httpx
import pytest

from director.core.errors import GatewayError
from director.domain.models import CompiledPrompt
from director.integrations.gateway import HttpGatewayClient


def compiled() -> CompiledPrompt:
    return CompiledPrompt(
        shot_index=1,
        model_id="seedance-2.5",
        mode="text_to_video",
        endpoint="seedance-2.5-text-to-video",
        prompt="p",
        gateway_payload={"prompt": "p"},
        duration_seconds=5,
    )


def client_with(handler) -> HttpGatewayClient:
    http = httpx.AsyncClient(base_url="http://gw", transport=httpx.MockTransport(handler))
    return HttpGatewayClient(base_url="http://gw", api_key="k", client=http)


async def test_submit_posts_to_the_endpoint_and_returns_request_id():
    def handler(request: httpx.Request):
        assert request.url.path == "/api/v1/seedance-2.5-text-to-video"
        return httpx.Response(200, json={"request_id": "r1", "status": "processing"})

    assert await client_with(handler).submit(compiled()) == "r1"


async def test_gateway_errors_are_wrapped():
    gw = client_with(lambda r: httpx.Response(402, text="Not enough credits"))
    with pytest.raises(GatewayError):
        await gw.submit(compiled())
