"""MCP transport wiring (Phase 7-9)."""

from mongodb_mcp_py.transport.fastmcp_server import build_fastmcp_server
from mongodb_mcp_py.transport.operational import add_operational_routes

__all__ = ["add_operational_routes", "build_fastmcp_server"]
