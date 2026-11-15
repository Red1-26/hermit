"""Provide a common ``Server`` import for MCP SDK 1.x and 2.x."""

from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as Server

    SDK_VARIANT = "mcp>=2 (MCPServer)"
except ImportError:  # mcp < 2
    from mcp.server.fastmcp import FastMCP as Server  # type: ignore[no-redef]

    SDK_VARIANT = "mcp<2 (FastMCP)"

__all__ = ["Server", "SDK_VARIANT"]
