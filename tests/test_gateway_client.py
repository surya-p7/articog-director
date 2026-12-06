import asyncio

import httpx
import pytest

from director.core.errors import GatewayError, GatewayOutcomeUnknown, GatewayResponseInvalid
from director.domain.models import CompiledPrompt
from director.integrations.gateway import MAX_RESPONSE_BYTES, HttpGatewayClient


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


def client_with(handler, *, timeout_s=30) -> HttpGatewayClient:
    http = httpx.AsyncClient(base_url="http://gw", transport=httpx.MockTransport(handler))
    return HttpGatewayClient(base_url="http://gw", api_key="k", timeout_s=timeout_s, client=http)


async def test_submit_posts_to_the_endpoint_and_returns_request_id():
    def handler(request: httpx.Request):
        assert request.url.path == "/api/v1/seedance-2.5-text-to-video"
        return httpx.Response(200, json={"request_id": "r1", "status": "processing"})

    assert await client_with(handler).submit(compiled()) == "r1"


async def test_gateway_errors_are_wrapped():
    gw = client_with(lambda r: httpx.Response(402, text="Not enough credits"))
    with pytest.raises(GatewayError):
        await gw.submit(compiled())


@pytest.mark.parametrize("status", [302, 400, 402, 429, 500, 503])
async def test_submit_http_failure_is_uncertain_sanitized_and_not_retried(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text="secret upstream body", headers={"Location": "https://private.invalid/"})

    gw = client_with(handler)
    with pytest.raises(GatewayOutcomeUnknown) as caught:
        await gw.submit(compiled())
    assert caught.value.details == {"upstream_status": status}
    assert "secret" not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.parametrize("payload", [{}, {"request_id": ""}, {"request_id": 123}, {"request_id": "../x"}, []])
async def test_invalid_submission_receipt_is_uncertain(payload):
    gw = client_with(lambda r: httpx.Response(200, json=payload))
    with pytest.raises(GatewayOutcomeUnknown):
        await gw.submit(compiled())


async def test_invalid_json_submission_is_uncertain():
    gw = client_with(lambda r: httpx.Response(200, content=b"private invalid response"))
    with pytest.raises(GatewayOutcomeUnknown) as caught:
        await gw.submit(compiled())
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("value", ["../other", "a/b", "https://other.invalid", "a?x=1", "%2f", "", ".."])
async def test_path_injection_blocked_before_network(value):
    def forbidden(request):
        pytest.fail("Invalid identifier must not reach the transport")

    gw = client_with(forbidden)
    with pytest.raises(GatewayError) as caught:
        await gw.submit(compiled().model_copy(update={"endpoint": value}))
    assert not isinstance(caught.value, GatewayOutcomeUnknown)
    with pytest.raises(GatewayError):
        await gw.result(value)


async def test_transport_failure_does_not_leak_or_retry():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("secret upstream token", request=request)

    gw = client_with(handler)
    with pytest.raises(GatewayOutcomeUnknown) as caught:
        await gw.submit(compiled())
    assert "secret" not in str(caught.value)
    assert len(calls) == 1


async def test_overall_deadline_even_for_injected_client():
    async def handler(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json={"request_id": "r1"})

    with pytest.raises(GatewayOutcomeUnknown):
        await client_with(handler, timeout_s=0.01).submit(compiled())


async def test_result_contract_and_invalid_shape():
    def handler(request):
        assert request.url.path == "/api/v1/predictions/r1/result"
        return httpx.Response(200, json={"status": "processing"})

    assert await client_with(handler).result("r1") == {"status": "processing"}
    with pytest.raises(GatewayResponseInvalid):
        await client_with(lambda r: httpx.Response(200, json=[])).result("r1")


async def test_large_response_is_rejected():
    gw = client_with(lambda r: httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)))
    with pytest.raises(GatewayResponseInvalid):
        await gw.result("r1")


async def test_compressed_response_is_rejected():
    import gzip

    gw = client_with(lambda r: httpx.Response(
        200, content=gzip.compress(b'{"status":"processing"}'), headers={"Content-Encoding": "gzip"},
    ))
    with pytest.raises(GatewayResponseInvalid):
        await gw.result("r1")


async def test_injected_transport_is_caller_owned():
    async with httpx.AsyncClient(base_url="http://gw") as http:
        gw = HttpGatewayClient(base_url="http://gw", api_key="k", client=http)
        await gw.aclose()
        assert not http.is_closed
