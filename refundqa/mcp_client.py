import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from .config import ROOT, Unavailable


async def call(name, **arguments):
    # Only the small MCP worker inherits connector settings. They are never
    # included in the planner prompt or returned to the browser.
    allowed = ("REFUND_", "AWS_", "BEDROCK_", "NOTION_", "PLAYWRIGHT_", "PG")
    env = {k: v for k, v in os.environ.items() if k.startswith(allowed) or k in
           {"HOME", "PATH", "LANG", "TMPDIR", "DATABASE_URL", "SSL_CERT_FILE", "XDG_CACHE_HOME"}}
    server = StdioServerParameters(command=sys.executable, args=["-m", "refundqa.mcp_server"], cwd=ROOT, env=env)
    try:
        async with asyncio.timeout(90):
            async with stdio_client(server) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    response = await session.call_tool(name, arguments)
                    if response.isError:
                        raise ValueError("MCP call failed")
                    payload = response.structuredContent
                    if payload is None:
                        payload = json.loads(response.content[0].text)
    except Exception as exc:
        raise Unavailable("MCP 도구를 실행할 수 없습니다. 서버 또는 브라우저 설정을 확인해 주세요.") from exc
    if "error" in payload:
        raise Unavailable(payload["error"])
    return payload
