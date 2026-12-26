import asyncio

from app.mcp.server import mcp
from app.agent.mcp_client import _exception_details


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
