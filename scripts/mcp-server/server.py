"""Local tool access to metadata from CEQ's anonymous workflow library."""

import asyncio
from typing import Annotated
from uuid import UUID

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

CATALOG_URL = "https://api.ceq.lol/v1/templates/"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
mcp = MCPServer("CEQ Public Templates")


class TemplateSummary(BaseModel, strict=True):
    id: UUID
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)


class TemplateCatalog(BaseModel, strict=True):
    total: int = Field(ge=0)
    templates: list[TemplateSummary]


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True))
async def list_public_workflow_templates(
    limit: Annotated[int, Field(ge=1, le=20)] = 10,
) -> TemplateCatalog:
    """List public CEQ workflow template IDs, names and categories."""
    body = bytearray()
    try:
        async with asyncio.timeout(10):
            async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                async with client.stream("GET", CATALOG_URL, params={"limit": limit}) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise ToolError("The CEQ public catalog exceeded its response limit.")
                        body.extend(chunk)
        catalog = TemplateCatalog.model_validate_json(body)
    except (httpx.HTTPError, TimeoutError):
        raise ToolError("The CEQ public catalog is unavailable.") from None
    except ValidationError:
        raise ToolError("The CEQ public catalog returned an unexpected format.") from None
    if len(catalog.templates) > min(limit, catalog.total):
        raise ToolError("The CEQ public catalog returned an inconsistent page.")
    return catalog


if __name__ == "__main__":
    mcp.run(transport="stdio")
