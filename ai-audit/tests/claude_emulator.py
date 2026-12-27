"""Local emulator of the Anthropic Messages API for tests.

It answers with prepared data and checks the shape of requests. It proves that
our client, limits, agents and safety rules work; it does NOT prove the quality
of recognition or that the live API accepts the requests (see `test_live.py`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2

Reply = dict[str, Any]  # {"json": obj} | {"tool": (name, input)} | {"status": 429, ...} | {"stop": "refusal"}


def sse(events: list[tuple[str, dict]]) -> bytes:
    return "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d}, ensure_ascii=False)}\n\n" for n, d in events).encode()


class Emulator(httpx2.AsyncBaseTransport):
    def __init__(self, reply: Callable[[dict], Reply], usage: tuple[int, int] = (1000, 200)):
        self.reply, self.usage = reply, usage
        self.requests: list[dict] = []
        self.headers: list[dict] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.headers.append(dict(request.headers))
        if request.url.path == "/v1/models":
            cap = {"supported": True}
            return httpx2.Response(200, json={"data": [{"type": "model", "id": "claude-opus-5-6", "display_name": "Claude Opus 5.6", "created_at": "2026-01-01T00:00:00Z", "max_input_tokens": 1000000, "max_tokens": 128000,
                                                         "capabilities": {"structured_outputs": cap, "image_input": cap, "effort": {"supported": True}}}], "has_more": False, "first_id": None, "last_id": None})
        body = json.loads(await request.aread())
        self.requests.append(body)
        assert body["stream"] is True and body["messages"][0]["role"] == "user"
        assert "thinking" not in body and "temperature" not in body and "tool_choice" not in body
        r = self.reply(body)
        if "status" in r:
            return httpx2.Response(r["status"], headers=r.get("headers", {}), json={"type": "error", "error": {"type": r.get("type", "api_error"), "message": r.get("message", "error")}})
        n_in, n_out = self.usage
        stop = r.get("stop") or ("tool_use" if "tool" in r else "end_turn")
        ev: list[tuple[str, dict]] = [("message_start", {"message": {"id": "msg_test", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None,
                                                                    "usage": {"input_tokens": n_in, "output_tokens": 1, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}})]
        if "tool" in r:
            name, args = r["tool"]
            ev += [("content_block_start", {"index": 0, "content_block": {"type": "tool_use", "id": f"toolu_{len(self.requests)}", "name": name, "input": {}}}),
                   ("content_block_delta", {"index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps(args)}}), ("content_block_stop", {"index": 0})]
        elif "json" in r or "text" in r:
            text = r["text"] if "text" in r else json.dumps(r["json"], ensure_ascii=False)
            ev += [("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}), ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": text}}),
                   ("content_block_stop", {"index": 0})]
        ev += [("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": n_out}}), ("message_stop", {})]
        return httpx2.Response(200, headers={"content-type": "text/event-stream", "request-id": "req_test"}, content=sse(ev))


def fields(body: dict) -> set[str]:
    """Which answer is expected: names of the schema fields."""
    return set(body["output_config"]["format"]["schema"]["properties"])


def prompt(body: dict) -> str:
    c = body["messages"][0]["content"]
    return "\n".join(b.get("text", "") for b in c if b["type"] == "text")
