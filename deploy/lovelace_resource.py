"""Points the Lovelace resource for a card at <url>?v=<version>, creating it if missing.

Usage: lovelace_resource.py <url> <version>. Reads HA_URL and HA_TOKEN from the environment.
"""
import asyncio
import json
import os
import sys

import aiohttp


async def main(url: str, version: str) -> None:
    ws_url = os.environ["HA_URL"].replace("http", "ws", 1) + "/api/websocket"
    async with aiohttp.ClientSession() as session, session.ws_connect(ws_url) as ws:
        await ws.receive_json()
        await ws.send_json({"type": "auth", "access_token": os.environ["HA_TOKEN"]})
        assert (await ws.receive_json())["type"] == "auth_ok", "HA refused the token"
        ids = iter(range(1, 100))

        async def ask(msg: dict):
            n = next(ids)
            await ws.send_json({"id": n, **msg})
            while True:
                r = await ws.receive_json()
                if r.get("id") == n:
                    if not r.get("success"):
                        raise SystemExit("%s failed: %s" % (msg["type"], r.get("error")))
                    return r["result"]

        wanted = "%s?v=%s" % (url, version)
        found = [r for r in await ask({"type": "lovelace/resources"}) if r["url"].split("?")[0] == url]
        if not found:
            await ask({"type": "lovelace/resources/create", "res_type": "module", "url": wanted})
            print("resource created:", wanted)
        elif found[0]["url"] != wanted:
            await ask({"type": "lovelace/resources/update", "resource_id": found[0]["id"], "res_type": "module", "url": wanted})
            print("resource updated:", wanted)
        else:
            print("resource current:", wanted)


asyncio.run(main(sys.argv[1], sys.argv[2]))
