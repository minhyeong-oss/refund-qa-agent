from mcp.server.fastmcp import FastMCP

from . import sources
from .config import Unavailable

mcp = FastMCP("refund-acceptance")


@mcp.tool()
def read_report() -> dict:
    """Read the configured, shared Notion page."""
    try:
        return sources.read_notion()
    except Unavailable as exc:
        return {"error": str(exc)}


@mcp.tool()
def retrieve_criteria(report: str, expiry_revision: str, scene: str = "") -> dict:
    """Return approved source passages, scene, version and source URI."""
    if expiry_revision not in ("R1", "R2") or len(report) > 5000:
        return {"error": "보고 또는 버전을 확인해 주세요."}
    try:
        return {"rules": [r.model_dump() for r in sources.retrieve(report, expiry_revision, scene or None)]}
    except Unavailable as exc:
        return {"error": str(exc)}


@mcp.tool()
async def run_approved_plan(plan_id: str, build: str) -> dict:
    """Execute a reviewed plan against the local synthetic checkout."""
    from .runner import inspect_build
    try:
        return await inspect_build(plan_id, build)
    except ValueError as exc:
        return {"error": str(exc)}


if __name__ == "__main__":
    mcp.run(transport="stdio")
