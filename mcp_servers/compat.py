"""Compatibility imports for supported MCP server API versions."""

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:
    from mcp.server.mcpserver import MCPServer as FastMCP


__all__ = ["FastMCP"]
