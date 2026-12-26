import json
import os
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import settings


class MCPToolError(RuntimeError):
    pass


def _exception_details(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(_exception_details(error) for error in exc.exceptions)
    return str(exc).strip() or type(exc).__name__


class MCPClient:
    def __init__(self, token: str, base_url: str | None = None):
        self.token = token
        self.base_url = base_url or settings.mcp_server_url
        if self.base_url is None:
            vercel_url = (
                os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
                or os.getenv("VERCEL_URL")
            )
            self.base_url = (
                f"https://{vercel_url}/mcp"
                if vercel_url
                else "http://127.0.0.1:8001/mcp"
            )

    @asynccontextmanager
    async def session(self):
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx.AsyncClient(headers=headers, timeout=30) as http_client:
            async with streamable_http_client(self.base_url, http_client=http_client) as (read, write, _):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    yield client

    async def call(self, name: str, arguments: dict | None = None) -> dict:
        try:
            async with self.session() as client:
                result = await client.call_tool(name, arguments or {})
        except Exception as exc:
            detail = _exception_details(exc)
            raise MCPToolError(
                f"MCP operation '{name}' at {self.base_url} failed: {detail}"
            ) from exc
        if result.isError:
            text = " ".join(
                block.text for block in result.content if hasattr(block, "text")
            )
            raise MCPToolError(text or "MCP tool returned an error")
        parsed_blocks = []
        for block in result.content:
            if hasattr(block, "text"):
                try:
                    parsed = json.loads(block.text)
                    if isinstance(parsed, dict) and set(parsed) == {"result"} and isinstance(parsed["result"], list):
                        parsed_blocks.extend(parsed["result"])
                    else:
                        parsed_blocks.append(parsed)
                except json.JSONDecodeError:
                    parsed_blocks.append({"text": block.text})
        if name == "search_restaurants":
            return parsed_blocks
        if len(parsed_blocks) == 1:
            return parsed_blocks[0]
        if parsed_blocks:
            return {"results": parsed_blocks}
        return {"text": ""}

