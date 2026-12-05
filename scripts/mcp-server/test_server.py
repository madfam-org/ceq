import asyncio

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import server


@pytest.fixture
def catalog(monkeypatch):
    payload = {"total": 21, "templates": [{
        "id": "8781a335-59a0-4cc1-a483-20884bf0980a",
        "name": "Synthetic template",
        "category": "image",
        "workflow_json": {"test": "omit"},
        "preview_urls": ["https://example.invalid"],
    }]}
    base_client = httpx.AsyncClient

    def handle(request):
        assert request.method == "GET"
        assert str(request.url) == server.CATALOG_URL + "?limit=1"
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        return httpx.Response(200, json=payload)

    def client(**kwargs):
        assert kwargs["follow_redirects"] is False
        return base_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(server.httpx, "AsyncClient", client)
    return payload


def test_tool_contract_and_projection(catalog):
    tools = asyncio.run(server.mcp.list_tools())
    assert [tool.name for tool in tools] == ["list_public_workflow_templates"]
    assert tools[0].annotations.read_only_hint
    result = asyncio.run(server.mcp.call_tool("list_public_workflow_templates", {"limit": 1}))
    assert result.structured_content == {"total": 21, "templates": [{
        "id": "8781a335-59a0-4cc1-a483-20884bf0980a",
        "name": "Synthetic template",
        "category": "image",
    }]}


def test_inconsistent_page_refused(catalog):
    catalog["templates"] *= 2
    with pytest.raises(ToolError, match="inconsistent page"):
        asyncio.run(server.list_public_workflow_templates(1))


def test_response_size_is_bounded(catalog, monkeypatch):
    monkeypatch.setattr(server, "MAX_RESPONSE_BYTES", 1)
    with pytest.raises(ToolError, match="response limit"):
        asyncio.run(server.list_public_workflow_templates(1))


def test_invalid_requested_limit_never_reads_catalog(catalog):
    with pytest.raises(ToolError):
        asyncio.run(server.mcp.call_tool("list_public_workflow_templates", {"limit": 21}))
