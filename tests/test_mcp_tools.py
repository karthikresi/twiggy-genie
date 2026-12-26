import asyncio

from app.mcp.server import mcp
from app.agent.mcp_client import MCPClient, _exception_details
from app.mcp.server import _transport_security_settings


def test_exact_eight_mcp_tools_are_registered():
    tools = asyncio.run(mcp.list_tools())
    names = {tool.name for tool in tools}
    assert names == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }


def test_nested_mcp_transport_errors_include_root_cause():
    error = ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [ExceptionGroup("transport cleanup failed", [ConnectionError("connection refused")])],
    )
    assert _exception_details(error) == "connection refused"


def test_vercel_mcp_client_uses_public_production_domain(monkeypatch):
    monkeypatch.setattr("app.agent.mcp_client.settings.mcp_server_url", None)
    monkeypatch.setenv("VERCEL_URL", "protected-deployment.vercel.app")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "twiggy-genie.vercel.app")

    assert MCPClient("token").base_url == "https://twiggy-genie.vercel.app/mcp"


def test_mcp_transport_security_allows_vercel_production_host(monkeypatch):
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "twiggy-genie.vercel.app")

    security = _transport_security_settings()

    assert security.enable_dns_rebinding_protection
    assert "twiggy-genie.vercel.app" in security.allowed_hosts
    assert "https://twiggy-genie.vercel.app" in security.allowed_origins
