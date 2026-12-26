"""A stream that stays open but stops sending must be connected again."""

import asyncio
import json

import websockets

from app.services import ais_ingestion


async def test_a_silent_stream_is_connected_again(monkeypatch):
    connections = []

    async def server(ws):
        connections.append(ws)
        await ws.recv()  # The subscription
        await ws.send(json.dumps({"MessageType": "Other", "number": len(connections)}))
        await ws.wait_closed()  # Open and answering pings, but silent

    received = []

    async def process(msg):
        received.append(msg["number"])

    async def stream():
        await ais_ingestion._run_stream_loop(
            "test", ais_ingestion._connect_and_consume_aisstream, initial_backoff=0.01
        )

    monkeypatch.setattr(ais_ingestion, "AIS_STREAM_SILENCE_SECONDS", 0.2)
    monkeypatch.setattr(ais_ingestion, "_process_message", process)
    async with websockets.serve(server, "127.0.0.1", 0) as running:
        port = running.sockets[0].getsockname()[1]
        monkeypatch.setattr(ais_ingestion.settings, "AIS_WS_URL", f"ws://127.0.0.1:{port}")
        task = asyncio.create_task(stream())
        for _ in range(100):
            if len(received) >= 2:
                break
            await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert received[:2] == [1, 2]
