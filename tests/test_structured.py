import pytest
from pydantic import BaseModel

from director.core.errors import LLMError, LLMOutputInvalid, LLMOutputRetryable, LLMRefusal
from director.llm.base import LLMRequest, generate_structured


class Out(BaseModel):
    n: int


class Scripted:
    provider, model = "scripted", "s"

    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    async def complete_json(self, request):
        self.seen.append(request.user)
        return self.answers.pop(0)

    async def aclose(self): ...


def req():
    return LLMRequest(stage="t", system="s", user="u", schema=Out)


async def test_repairs_invalid_output_and_feeds_back_the_error():
    client = Scripted([{"n": "not a number"}, {"n": 3}])
    result = await generate_structured(client, req(), max_attempts=3)
    assert result.n == 3
    assert "rejected" in client.seen[1]


async def test_post_check_failure_triggers_repair():
    client = Scripted([{"n": 1}, {"n": 5}])

    def post(o: Out) -> Out:
        if o.n < 3:
            raise ValueError("n must be at least 3")
        return o

    assert (await generate_structured(client, req(), max_attempts=2, post=post)).n == 5
    assert "n must be at least 3" in client.seen[1]


async def test_gives_up_after_max_attempts():
    client = Scripted([{"n": "x"}] * 2)
    with pytest.raises(LLMOutputInvalid):
        await generate_structured(client, req(), max_attempts=2)


class FailingScripted(Scripted):
    async def complete_json(self, request):
        answer = await super().complete_json(request)
        if isinstance(answer, Exception):
            raise answer
        return answer


async def test_repairs_provider_parse_failure():
    client = FailingScripted([LLMOutputRetryable("private raw data"), {"n": 7}])
    assert (await generate_structured(client, req(), max_attempts=2)).n == 7
    assert "malformed" in client.seen[1]
    assert "private raw data" not in client.seen[1]


@pytest.mark.parametrize("error", [LLMRefusal("refused"), LLMError("transport")])
async def test_nonrepairable_provider_error_is_not_retried(error):
    client = FailingScripted([error, {"n": 7}])
    with pytest.raises(type(error)):
        await generate_structured(client, req(), max_attempts=3)
    assert len(client.seen) == 1


async def test_exhausted_repair_does_not_expose_raw_output(caplog):
    client = FailingScripted([{"n": "private-secret"}] * 2)
    with pytest.raises(LLMOutputInvalid) as caught:
        await generate_structured(client, req(), max_attempts=2)
    assert caught.value.details == {"stage": "t", "attempts": 2}
    assert "private-secret" not in caplog.text
    assert "private-secret" not in client.seen[1]
