"""The MCP server of the tests, which serves over stdio when run as a script.

It logs only what goes wrong, to its stderr.
"""

import os
from typing import Literal

from mcp.server import mcpserver
from mcp.server.mcpserver import exceptions


def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


def move(direction: Literal["north", "south"], steps: int = 1) -> str:
    """Moves a number of steps."""
    return f"moved {steps} {direction}"


def fail() -> str:
    """Fails every time."""
    # The server reports a ToolError's message, and for any other error only
    # that the tool failed.
    raise exceptions.ToolError("out of order")


def getenv(name: str) -> str:
    """Reads an environment variable of the server."""
    return os.environ.get(name, "")


def getcwd() -> str:
    """Reads the working directory of the server."""
    return os.getcwd()


def authorization(ctx: mcpserver.Context) -> str:
    """Reads the Authorization header of the request, over HTTP."""
    request = ctx.request_context.request
    if request is None:
        return ""
    return str(request.headers.get("authorization", ""))


def build() -> mcpserver.MCPServer:
    """Returns a new test server, with its tools in this order."""
    server = mcpserver.MCPServer("calculator", log_level="WARNING")
    for tool in (add, move, fail, getenv, getcwd, authorization):
        server.tool()(tool)
    return server


if __name__ == "__main__":
    build().run()
