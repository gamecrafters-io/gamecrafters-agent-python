"""MCP: the tools of Model Context Protocol servers, as tools of agents.

`MCPClient` connects to an MCP server: one that it starts as a subprocess and
talks to over stdio, or one that it reaches over Streamable HTTP. Its `tools`
are the server's tools as `SchemaTool`s, which give the model the server's
JSON Schemas as they are and run their calls on the server.

Typical usage:

    from gamecrafters.sdk.tools import mcp

    with mcp.MCPClient(command="uvx", args=["mcp-server-time"]) as client:
        assistant = sdk.Agent(
            name="assistant", model="openai/gpt-5-mini", tools=client.tools()
        )
        result = sdk.Runner().run(assistant, "What time is it in Tokyo?")

A client keeps its connection in an event loop of its own, on a background
thread, so that sync runs, async runs and other threads can share it.
`async with` connects and closes it without blocking the caller's event loop.

The module needs the `mcp` extra: `pip install "gamecrafters-agent[mcp]"`.
"""

from collections.abc import AsyncGenerator, Iterable, Mapping, Sequence
import contextlib
import dataclasses
import functools
import importlib.metadata
import os
import re
import threading
from typing import Any, Self

from anyio import from_thread
from anyio import to_thread
import httpx2
import mcp
from mcp import client as mcp_client
from mcp.client import streamable_http
import pydantic_core

from gamecrafters.sdk.utilities import tools as tools_lib

# The timeouts of the HTTP client that reaches a server over HTTP, as the MCP
# SDK gives the HTTP clients that it makes itself: 30 seconds to connect and
# send, and five minutes to read, since a server may keep a response stream
# open.
HTTP_TIMEOUT = 30.0
HTTP_READ_TIMEOUT = 300.0

# The characters that providers take in tool names.
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]+")
# Binary data, such as an image's, stays out of a result's text, which a model
# reads as tokens rather than as the image or file that the data encodes.
_BINARY_FIELDS: dict[str, Any] = {"data": True, "resource": {"blob": True}}


@dataclasses.dataclass(frozen=True)
class _Connection:
    """A client's connection to its server.

    Attributes:
        exit_stack: The stack that closes the connection, then the portal.
        portal: The portal to the event loop that the connection lives in.
        client: The MCP SDK's client, connected to the server.
        tools: The server's tools, as it listed them on connecting.
    """

    exit_stack: contextlib.ExitStack
    portal: from_thread.BlockingPortal
    client: mcp.Client
    tools: list[mcp.Tool]


class MCPClient:
    """A connection to an MCP server, which offers the server's tools.

    A client connects with `connect`, `aconnect`, `with` or `async with`, and
    can connect again after it closes. It is safe to share between threads.

    Attributes:
        name: The name of the server, which prefixes the names of its tools
            when `tools` is asked to.
    """

    def __init__(
        self,
        *,
        command: str | None = None,
        args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        server_url: str | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        name: str | None = None,
    ):
        """Initializes the client, which does not connect yet.

        Args:
            command: The command that starts the server, such as "npx", to
                talk to it over stdio.
            args: The arguments of the command.
            env: Environment variables of the server process, which add to
                the few that the MCP SDK passes on, such as PATH.
            cwd: The working directory of the server process, or None for
                the caller's.
            server_url: The URL of a running server, such as
                "http://127.0.0.1:8000/mcp", to talk to it over Streamable
                HTTP.
            headers: HTTP headers to send with every request to the server,
                such as for authentication.
            timeout: The most seconds to wait for each response of the
                server, or None to wait as long as it takes.
            name: The name of the server. Without one, the client goes by the
                command or the URL.

        Raises:
            ValueError: Neither or both of `command` and `server_url` are
                given, the URL is not an http:// or https:// URL, or
                `timeout` is not positive.
        """
        server: mcp.StdioServerParameters | str
        if command is not None and server_url is None:
            server = mcp.StdioServerParameters(
                command=command,
                args=list(args),
                env=None if env is None else dict(env),
                cwd=None if cwd is None else os.fspath(cwd),
            )
            default_name = command
        elif server_url is not None and command is None:
            if not server_url.startswith(("http://", "https://")):
                raise ValueError(
                    "The server URL must be an http:// or https:// URL, got"
                    f" {server_url!r}."
                )
            server = server_url
            default_name = server_url
        else:
            raise ValueError(
                "Give either the command that starts the server over stdio or"
                " the URL of a running server, not both."
            )
        if timeout is not None and timeout <= 0:
            raise ValueError(f"timeout must be positive, got {timeout}.")
        self.name = name or default_name
        self._server = server
        self._headers = None if headers is None else dict(headers)
        self._timeout = timeout
        self._lock = threading.Lock()
        self._connection: _Connection | None = None

    @property
    def connected(self) -> bool:
        """Whether the client is connected to its server."""
        return self._connection is not None

    def connect(self) -> None:
        """Starts or reaches the server, and lists its tools.

        The connection lives in an event loop on a background thread until
        `close`. An error of starting or reaching the server propagates as
        the MCP SDK raises it.

        Raises:
            RuntimeError: The client is already connected.
        """
        with self._lock:
            if self._connection is not None:
                raise RuntimeError(
                    f"MCP client {self.name!r} is already connected."
                )
            with contextlib.ExitStack() as exit_stack:
                portal = exit_stack.enter_context(
                    from_thread.start_blocking_portal(
                        name=f"MCPClient {self.name}"
                    )
                )
                client, tools = exit_stack.enter_context(
                    portal.wrap_async_context_manager(self._session())
                )
                # Connected: close() now closes the stack, rather than the
                # end of this block.
                self._connection = _Connection(
                    exit_stack=exit_stack.pop_all(),
                    portal=portal,
                    client=client,
                    tools=tools,
                )

    async def aconnect(self) -> None:
        """Connects without blocking the event loop; see `connect`."""
        await to_thread.run_sync(self.connect)

    def close(self) -> None:
        """Disconnects from the server, stopping a server that it started.

        Closing a client that is not connected does nothing.
        """
        with self._lock:
            connection, self._connection = self._connection, None
        if connection is not None:
            connection.exit_stack.close()

    async def aclose(self) -> None:
        """Disconnects without blocking the event loop; see `close`."""
        await to_thread.run_sync(self.close)

    def __enter__(self) -> Self:
        self.connect()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    async def __aenter__(self) -> Self:
        await self.aconnect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def list_tools(self) -> list[mcp.Tool]:
        """Returns the server's tools, as it listed them on connecting.

        Raises:
            RuntimeError: The client is not connected.
        """
        return list(self._connected().tools)

    def tools(
        self,
        allowed_tools: Iterable[str] | None = None,
        *,
        use_tool_prefix: bool = False,
        metadata: tools_lib.ToolMetadata | None = None,
    ) -> list[MCPTool]:
        """Returns the server's tools, for agents' `tools`.

        Args:
            allowed_tools: The names of the only tools to return, as the
                server names them, or None for every tool.
            use_tool_prefix: Whether to name each tool "<name>__<tool>",
                after the client's name, so that tools of the same name on
                different servers can meet in one agent.
            metadata: What tool policies know about the tools, or None for
                the defaults: low risk and no approval needed.

        Returns:
            The tools, in the server's order, which run their calls on the
            server while the client is connected.

        Raises:
            RuntimeError: The client is not connected.
            ValueError: The server has no tool of a name in `allowed_tools`,
                or `use_tool_prefix` is set and the client's name has
                characters that tool names cannot have.
        """
        listed = self.list_tools()
        if allowed_tools is not None:
            allowed = set(allowed_tools)
            unknown = sorted(allowed.difference(tool.name for tool in listed))
            if unknown:
                raise ValueError(
                    f"MCP server {self.name!r} has no tools named {unknown}."
                )
            listed = [tool for tool in listed if tool.name in allowed]
        if use_tool_prefix and not _TOOL_NAME.fullmatch(self.name):
            raise ValueError(
                "Tool names can have only letters, digits, underscores and"
                f" hyphens, so the client's name {self.name!r} cannot prefix"
                " them; give the client another name."
            )
        tools = []
        for tool in listed:
            name = f"{self.name}__{tool.name}" if use_tool_prefix else None
            tools.append(MCPTool(self, tool, name=name, metadata=metadata))
        return tools

    def call_tool(
        self, name: str, arguments: Mapping[str, Any] | None = None
    ) -> str:
        """Runs a tool on the server.

        Args:
            name: The name of the tool, as the server names it.
            arguments: The arguments of the call, which the server validates.

        Returns:
            The result as text, or the error that the server reported in its
            result, such as for invalid arguments, for the model to read and
            try again.

        Raises:
            RuntimeError: The client is not connected.
            mcp.MCPError: The server answered the request with a protocol
                error, rather than with a result.
        """
        connection = self._connected()
        # mypy cannot pick between the overloads of call() for arguments
        # that hold Any.
        text: str = connection.portal.call(
            _call_tool, connection.client, name, _copy(arguments)
        )
        return text

    async def acall_tool(
        self, name: str, arguments: Mapping[str, Any] | None = None
    ) -> str:
        """Runs a tool on the server without blocking the event loop.

        Takes the same arguments, and raises the same errors, as
        `call_tool`. Cancelling the caller cancels the call.

        Returns:
            The result as text, as `call_tool` returns it.
        """
        connection = self._connected()
        return await connection.portal.call_async(
            _call_tool, connection.client, name, _copy(arguments)
        )

    @contextlib.asynccontextmanager
    async def _session(
        self,
    ) -> AsyncGenerator[tuple[mcp.Client, list[mcp.Tool]]]:
        """Connects the MCP SDK's client, in the portal's event loop.

        Yields:
            The connected client, and the server's tools.
        """
        async with contextlib.AsyncExitStack() as stack:
            server: mcp.StdioServerParameters | mcp_client.Transport
            if isinstance(self._server, str):
                # The MCP SDK sends a caller's headers through an HTTP client
                # that the caller makes.
                http_client = await stack.enter_async_context(
                    httpx2.AsyncClient(
                        headers=self._headers,
                        timeout=httpx2.Timeout(
                            HTTP_TIMEOUT,
                            read=self._timeout or HTTP_READ_TIMEOUT,
                        ),
                    )
                )
                server = streamable_http.streamable_http_client(
                    self._server, http_client=http_client
                )
            else:
                server = self._server
            client = await stack.enter_async_context(
                mcp.Client(
                    server,
                    read_timeout_seconds=self._timeout,
                    client_info=_client_info(),
                )
            )
            yield client, await _list_tools(client)

    def _connected(self) -> _Connection:
        """Returns the client's connection.

        Raises:
            RuntimeError: The client is not connected.
        """
        connection = self._connection
        if connection is None:
            raise RuntimeError(f"MCP client {self.name!r} is not connected.")
        return connection

    def __repr__(self) -> str:
        return f"<MCPClient {self.name!r}>"


class MCPTool(tools_lib.SchemaTool):
    """A tool of an MCP server, which runs its calls on the server.

    `MCPClient.tools` makes them. The model gets the server's JSON Schema of
    the tool as it is, and the server validates the arguments of each call:
    an error that the server reports, such as for invalid arguments, goes
    back to the model as the call's result.

    Attributes:
        client: The client of the server that runs the tool.
        tool: The tool as the server lists it.
    """

    def __init__(
        self,
        client: MCPClient,
        tool: mcp.Tool,
        *,
        name: str | None = None,
        metadata: tools_lib.ToolMetadata | None = None,
    ):
        """Initializes the tool.

        Args:
            client: The client of the server that runs the tool.
            tool: The tool as the server lists it.
            name: The name to offer the tool under, in place of the server's
                name for it.
            metadata: What tool policies know about the tool, or None for the
                defaults.
        """
        self.client = client
        self.tool = tool
        self._name = name or tool.name
        self._metadata = (
            tools_lib.ToolMetadata() if metadata is None else metadata
        )

    @property
    def name(self) -> str:
        """The name that the model calls the tool by."""
        return self._name

    @property
    def description(self) -> str | None:
        """The server's description of the tool, or None."""
        return self.tool.description

    @property
    def parameters(self) -> dict[str, Any]:
        """The server's JSON Schema of the tool's arguments."""
        return self.tool.input_schema

    @property
    def metadata(self) -> tools_lib.ToolMetadata:
        """What tool policies know about the tool."""
        return self._metadata

    def call(self, arguments: dict[str, Any]) -> str:
        """Runs a call of the tool on the server; see `MCPClient.call_tool`."""
        return self.client.call_tool(self.tool.name, arguments)

    async def acall(self, arguments: dict[str, Any]) -> str:
        """Runs a call without blocking; see `MCPClient.acall_tool`."""
        return await self.client.acall_tool(self.tool.name, arguments)


@functools.cache
def _client_info() -> mcp.types.Implementation:
    """Returns how clients introduce themselves: the package and its version."""
    return mcp.types.Implementation(
        name="gamecrafters-agent",
        version=importlib.metadata.version("gamecrafters-agent"),
    )


async def _list_tools(client: mcp.Client) -> list[mcp.Tool]:
    """Returns every tool of a server, whose listing may come in pages."""
    tools: list[mcp.Tool] = []
    cursor: str | None = None
    while True:
        page = await client.list_tools(cursor=cursor)
        tools.extend(page.tools)
        cursor = page.next_cursor
        if cursor is None:
            return tools


async def _call_tool(
    client: mcp.Client, name: str, arguments: dict[str, Any] | None
) -> str:
    """Runs a tool on a server, and returns its result as text."""
    return _result_text(await client.call_tool(name, arguments))


def _result_text(result: mcp.types.CallToolResult) -> str:
    """Returns the text of a tool call's result, for its tool message.

    The text of each content block, one block per line, and any other block,
    such as an image, as JSON without its binary data; or the structured
    content as JSON, when the result has no blocks. The JSON is compact, as
    genai encodes a function's result.
    """
    if not result.content and result.structured_content is not None:
        return pydantic_core.to_json(result.structured_content).decode()
    parts = []
    for block in result.content:
        if isinstance(block, mcp.types.TextContent):
            parts.append(block.text)
        elif isinstance(block, mcp.types.EmbeddedResource) and isinstance(
            block.resource, mcp.types.TextResourceContents
        ):
            parts.append(block.resource.text)
        else:
            parts.append(
                block.model_dump_json(
                    by_alias=True, exclude_none=True, exclude=_BINARY_FIELDS
                )
            )
    return "\n".join(parts)


def _copy(arguments: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Returns a call's arguments as a dict of their own, or None."""
    return None if arguments is None else dict(arguments)
