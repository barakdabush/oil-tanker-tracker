import asyncio
import websockets
import json
import os

import pytest

@pytest.mark.skipif(not os.environ.get("AIS_API_KEY"), reason="needs AIS_API_KEY")
async def test_connection():
    url = "wss://stream.aisstream.io/v0/stream"
    api_key = os.environ["AIS_API_KEY"]
    
    print(f"Connecting to {url}...")
    try:
        async with websockets.connect(url, open_timeout=10) as ws:
            print("Connected! Sending subscription...")
            msg = {
                "APIKey": api_key,
                "BoundingBoxes": [[[90, -180], [-90, 180]]]
            }
            await ws.send(json.dumps(msg))
            print("Message sent. Waiting for response...")
            response = await asyncio.wait_for(ws.recv(), timeout=10)
            print(f"Received response: {response[:100]}...")
    except Exception as e:
        print(f"Connection failed: {type(e).__name__} - {e}")

if __name__ == "__main__":
    asyncio.run(test_connection())
