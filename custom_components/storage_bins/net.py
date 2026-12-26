"""Taking in an answer from another device (the printer, the AI server) without letting it fill the memory."""
from __future__ import annotations

import json

import aiohttp

PRINTER_ANSWER_MAX = 1024 * 1024      # a printer's answer to "what do you take" is tens of kilobytes at most
AI_ANSWER_MAX = 256 * 1024            # a name and a list of things
MODEL_LIST_MAX = 2 * 1024 * 1024      # an AI server's list of models


async def read_capped(resp: aiohttp.ClientResponse, limit: int) -> bytes:
    """The whole answer, or aiohttp.ClientError as soon as it is longer than limit bytes."""
    data = bytearray()
    async for chunk in resp.content.iter_chunked(65536):
        data += chunk
        if len(data) > limit:
            raise aiohttp.ClientError("the answer is too long")
    return bytes(data)


async def json_capped(resp: aiohttp.ClientResponse, limit: int):
    """The answer as JSON. ValueError when it is not JSON, aiohttp.ClientError when it is too long."""
    return json.loads(await read_capped(resp, limit))
