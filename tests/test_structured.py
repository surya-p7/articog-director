import pytest
from pydantic import BaseModel

from director.core.errors import LLMOutputInvalid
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
