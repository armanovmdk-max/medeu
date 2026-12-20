import json

import httpx
import pytest
from pydantic import BaseModel

from astra.ai.provider import (
    AIResponseError, AIUnavailable, DisabledProvider, OpenAICompatibleProvider, build_ai,
)
from astra.core.config import Settings


class Out(BaseModel):
    summary: str
    n: int


def chat(content: str, status: int = 200):
    return httpx.Response(status, json={"choices": [{"message": {"content": content}}]})


def provider(responses):
    calls = []

    def handle(req):
        calls.append(json.loads(req.content))
        return responses.pop(0)

    p = OpenAICompatibleProvider("test", "http://ai.test/v1", "m", api_key="KEY123",
                                 transport=httpx.MockTransport(handle))
    return p, calls


async def test_disabled():
    with pytest.raises(AIUnavailable):
        await DisabledProvider().complete_json("s", "u", Out)


async def test_valid_json_and_request_shape():
    p, calls = provider([chat('{"summary": "ok", "n": 2}')])
    out = await p.complete_json("sys", "user", Out)
    assert out == Out(summary="ok", n=2)
    body = calls[0]
    assert body["temperature"] == 0 and body["response_format"] == {"type": "json_object"}
    assert "schema" in body["messages"][0]["content"]


async def test_invalid_then_valid_retries():
    p, calls = provider([chat("not json"), chat('{"summary": "x", "n": 1}')])
    assert (await p.complete_json("s", "u", Out)).n == 1
    assert len(calls) == 2 and "invalid" in calls[1]["messages"][-1]["content"]


async def test_schema_violation_exhausts():
    p, _ = provider([chat('{"summary": 1}'), chat('{"n": "x"}')])
    with pytest.raises(AIResponseError):
        await p.complete_json("s", "u", Out)


async def test_http_error_is_unavailable_and_redacted():
    p, _ = provider([httpx.Response(401, text="bad api_key=KEY123")])
    with pytest.raises(AIUnavailable) as e:
        await p.complete_json("s", "u", Out)
    assert "KEY123" not in str(e.value)


def test_build_ai_variants():
    assert not build_ai(Settings(ai_provider="none")).enabled
    assert build_ai(Settings(ai_provider="local")).name == "local"
    assert not build_ai(Settings(ai_provider="openai_compatible")).enabled  # missing url/model
    p = build_ai(Settings(ai_provider="astra", ai_base_url="http://x/v1", ai_model="m"))
    assert p.enabled and p.model == "m"
