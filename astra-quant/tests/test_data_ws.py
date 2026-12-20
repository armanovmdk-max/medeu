import asyncio
import json

import websockets

from astra.core.config import Settings
from astra.data.registry import build_adapters
from astra.data.ws import WsState, ws_messages


async def test_ws_reconnects_after_drop():
    connections = {"n": 0}

    async def handler(ws):
        connections["n"] += 1
        await ws.send(json.dumps({"conn": connections["n"]}))
        if connections["n"] == 1:
            await ws.close()  # simulate a dropped connection
            return
        await ws.wait_closed()

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        state = WsState()
        got = []
        gen = ws_messages(f"ws://127.0.0.1:{port}", state=state, max_backoff=0.1)
        async for m in gen:
            got.append(m["conn"])
            if len(got) == 2:
                break
        await gen.aclose()
    assert got == [1, 2] and state.reconnects == 1


async def test_binance_stream_parsing_with_local_server():
    sent_path = {}

    async def handler(ws):
        sent_path["p"] = ws.request.path
        await ws.send(json.dumps({"stream": "btcusdt@bookTicker",
                                  "data": {"s": "BTCUSDT", "b": "100.5", "a": "100.6"}}))
        await ws.send(json.dumps({"stream": "x", "data": {"s": "OTHER", "b": "1", "a": "2"}}))
        await ws.wait_closed()

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        a = build_adapters(Settings(binance_ws_url=f"ws://127.0.0.1:{port}"))["binance"]
        gen = a.stream_quotes(["BTC/USDT"])
        q = await asyncio.wait_for(gen.__anext__(), 5)
        await gen.aclose()
    assert sent_path["p"] == "/stream?streams=btcusdt@bookTicker"
    assert q.symbol == "BTC/USDT" and str(q.bid) == "100.5" and q.source == "binance:ws:bookTicker"


async def test_kraken_stream_subscribes():
    received = {}

    async def handler(ws):
        received["sub"] = json.loads(await ws.recv())
        await ws.send(json.dumps({"channel": "heartbeat"}))
        await ws.send(json.dumps({"channel": "ticker", "type": "update",
                                  "data": [{"symbol": "BTC/USD", "bid": 1.0, "ask": 1.1, "last": 1.05}]}))
        await ws.wait_closed()

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        a = build_adapters(Settings())["kraken"]
        a.ws_url = f"ws://127.0.0.1:{port}"
        gen = a.stream_quotes(["BTC/USD"])
        q = await asyncio.wait_for(gen.__anext__(), 5)
        await gen.aclose()
    assert received["sub"]["params"] == {"channel": "ticker", "symbol": ["BTC/USD"]}
    assert q.last is not None and q.ask > q.bid
