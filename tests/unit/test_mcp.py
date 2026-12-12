import asyncio
from collections.abc import Iterator
import os
import sys
import threading
import time
import types

import genai
import mcp
import pytest
import uvicorn

from gamecrafters import sdk
from gamecrafters.sdk.tools import mcp as mcp_lib
from tests.unit import fakes
from tests.unit import mcp_server

# The test server's script, which a client starts over stdio with the Python
# that runs the tests.
_SERVER = mcp_server.__file__
_TOOL_NAMES = ["add", "move", "fail", "getenv", "getcwd", "authorization"]

_list_tools = mcp_lib._list_tools  # pylint: disable=protected-access
_result_text = mcp_lib._result_text  # pylint: disable=protected-access


def _connect(name="calculator", **options):
    """Returns a client of the test server over stdio, not connected yet."""
    return mcp_lib.MCPClient(
        command=sys.executable, args=[_SERVER], name=name, **options
    )


@pytest.fixture(name="calculator", scope="module")
def _calculator() -> Iterator[mcp_lib.MCPClient]:
    """Yields a client of the test server, which the module's tests share."""
    with _connect() as calculator:
        yield calculator


@pytest.fixture(name="server_url")
def _server_url() -> Iterator[str]:
    """Serves a test server over Streamable HTTP, and yields its URL."""
    http_server = uvicorn.Server(
        uvicorn.Config(
            mcp_server.build().streamable_http_app(),
            host="127.0.0.1",
            port=0,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=http_server.run)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not http_server.started:
            assert thread.is_alive(), "The test server stopped."
            assert time.monotonic() < deadline, "The test server is not up."
            time.sleep(0.01)
        port = http_server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        http_server.should_exit = True
        thread.join()


def multiply(a: int, b: int) -> dict[str, int]:
    """Multiplies two numbers.

    Args:
        a: The first number.
        b: The second number.
    """
    return {"product": a * b}


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({}, "Give either the command"),
        (
            {"command": "python", "server_url": "http://127.0.0.1:8000/mcp"},
            "Give either the command",
        ),
        ({"server_url": "127.0.0.1:8000/mcp"}, "must be an http:// or https"),
        ({"command": "python", "timeout": 0}, "timeout must be positive"),
    ],
)
def test_client_refuses_options_that_cannot_work(options, message):
    with pytest.raises(ValueError, match=message):
        mcp_lib.MCPClient(**options)


def test_client_has_nothing_to_offer_before_it_connects():
    calculator = mcp_lib.MCPClient(command="calculator-server", name="calc")
    not_connected = "MCP client 'calc' is not connected."

    assert not calculator.connected
    for offer in (
        calculator.list_tools,
        calculator.tools,
        lambda: calculator.call_tool("add", {"a": 1, "b": 2}),
    ):
        with pytest.raises(RuntimeError, match=not_connected):
            offer()
    with pytest.raises(RuntimeError, match=not_connected):
        asyncio.run(calculator.acall_tool("add", {"a": 1, "b": 2}))
    # Closing a client that is not connected does nothing.
    calculator.close()


def test_client_lists_every_page_of_tools():
    class PagedClient:
        """A client of a server that lists its tools in two pages."""

        def __init__(self):
            self.cursors = []

        async def list_tools(self, cursor=None):
            self.cursors.append(cursor)
            names, next_cursor = {
                None: (["add", "move"], "page-2"),
                "page-2": (["fail"], None),
            }[cursor]
            tools = [
                mcp.Tool(name=name, input_schema={"type": "object"})
                for name in names
            ]
            return types.SimpleNamespace(tools=tools, next_cursor=next_cursor)

    paged = PagedClient()

    listed = asyncio.run(_list_tools(paged))  # type: ignore[arg-type]

    assert [tool.name for tool in listed] == ["add", "move", "fail"]
    assert paged.cursors == [None, "page-2"]


def test_result_text_joins_the_text_of_every_block():
    result = mcp.types.CallToolResult(
        content=[
            mcp.types.TextContent(text="first"),
            mcp.types.EmbeddedResource(
                resource=mcp.types.TextResourceContents(
                    uri="file:///notes.txt", text="second"
                )
            ),
        ]
    )

    assert _result_text(result) == "first\nsecond"


def test_result_text_leaves_binary_data_out():
    result = mcp.types.CallToolResult(
        content=[
            mcp.types.ImageContent(data="iVBORw0KGgo=", mime_type="image/png"),
            mcp.types.EmbeddedResource(
                resource=mcp.types.BlobResourceContents(
                    uri="file:///logo.png",
                    blob="iVBORw0KGgo=",
                    mime_type="image/png",
                )
            ),
        ]
    )

    assert _result_text(result).splitlines() == [
        '{"type":"image","mimeType":"image/png"}',
        '{"type":"resource","resource":'
        '{"uri":"file:///logo.png","mimeType":"image/png"}}',
    ]


def test_result_text_falls_back_on_the_structured_content():
    result = mcp.types.CallToolResult(content=[], structured_content={"sum": 3})

    assert _result_text(result) == '{"sum":3}'


def test_client_lists_and_runs_the_tools_of_its_server(calculator):
    assert [tool.name for tool in calculator.list_tools()] == _TOOL_NAMES
    assert calculator.call_tool("add", {"a": 1, "b": 2}) == "3"
    # Errors go back as text, for the model to read and try again.
    assert "Input should be 'north' or 'south'" in calculator.call_tool(
        "move", {"direction": "east"}
    )
    assert calculator.call_tool("fail") == (
        "Error executing tool fail: out of order"
    )
    assert "subtract" in calculator.call_tool("subtract", {"a": 1})


def test_client_runs_calls_at_once_without_blocking(calculator):
    async def add_up():
        return await asyncio.gather(
            *(
                calculator.acall_tool("add", {"a": number, "b": number})
                for number in range(3)
            )
        )

    assert asyncio.run(add_up()) == ["0", "2", "4"]


def test_client_offers_the_tools_asked_for_under_the_names_asked_for(
    calculator,
):
    add, move = calculator.tools(["move", "add"], use_tool_prefix=True)
    schema = {tool.name: tool for tool in calculator.list_tools()}[
        "move"
    ].input_schema

    # The tools keep the server's order, and run by the server's names.
    assert [add.name, move.name] == ["calculator__add", "calculator__move"]
    assert add.call({"a": 2, "b": 3}) == "5"
    assert asyncio.run(move.acall({"direction": "north"})) == "moved 1 north"
    assert add.metadata == sdk.ToolMetadata()
    assert repr(move) == "<MCPTool 'calculator__move'>"
    # The model gets the server's schema as it is, enum and default included.
    assert move.definition() == {
        "type": "function",
        "function": {
            "name": "calculator__move",
            "description": "Moves a number of steps.",
            "parameters": schema,
        },
    }
    assert schema["properties"]["direction"]["enum"] == ["north", "south"]
    assert schema["properties"]["steps"]["default"] == 1


def test_client_gives_its_tools_the_metadata_given(calculator):
    metadata = sdk.ToolMetadata(risk_level="medium", requires_approval=True)

    (add,) = calculator.tools(["add"], metadata=metadata)

    assert add.name == "add"
    assert add.metadata is metadata


def test_client_refuses_tools_that_it_cannot_offer():
    # Without a name, the client goes by its command.
    with mcp_lib.MCPClient(command=sys.executable, args=[_SERVER]) as unnamed:
        with pytest.raises(ValueError, match=r"no tools named \['subtract'\]"):
            unnamed.tools(["add", "subtract"])
        with pytest.raises(ValueError, match="cannot prefix them"):
            unnamed.tools(use_tool_prefix=True)

    assert unnamed.name == sys.executable


def test_client_starts_its_server_with_the_environment_and_directory_given(
    tmp_path,
):
    with _connect(env={"CALCULATOR_MODE": "test"}, cwd=tmp_path) as calculator:
        mode = calculator.call_tool("getenv", {"name": "CALCULATOR_MODE"})
        path = calculator.call_tool("getenv", {"name": "PATH"})
        cwd = calculator.call_tool("getcwd")

    assert mode == "test"
    assert os.path.samefile(cwd, tmp_path)
    # The variables given add to the few that the MCP SDK passes on.
    assert path


def test_client_connects_again_after_it_closes():
    calculator = _connect(name="reconnecting")

    calculator.connect()
    try:
        with pytest.raises(RuntimeError, match="already connected"):
            calculator.connect()
    finally:
        calculator.close()

    # Closing stops the thread of the connection's event loop.
    assert not calculator.connected
    assert "MCPClient reconnecting" not in [
        thread.name for thread in threading.enumerate()
    ]

    async def add_again():
        async with calculator:
            return await calculator.acall_tool("add", {"a": 1, "b": 1})

    assert asyncio.run(add_again()) == "2"
    assert not calculator.connected


def test_client_sends_its_headers_to_an_http_server(server_url):
    with mcp_lib.MCPClient(
        server_url=server_url,
        headers={"Authorization": "Bearer test-token"},
        timeout=30,
    ) as calculator:
        authorization = calculator.call_tool("authorization")
        added = calculator.call_tool("add", {"a": 1, "b": 2})

    # Without a name, the client goes by its server's URL.
    assert calculator.name == server_url
    assert authorization == "Bearer test-token"
    assert added == "3"


def test_run_runs_the_tools_of_an_mcp_server_beside_functions(calculator):
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}'),
            fakes.tool_call("call-2", "multiply", '{"a": 2, "b": 3}'),
            fakes.tool_call("call-3", "fail", "{}"),
        ),
        fakes.answer("5 and 6"),
    )
    tools = calculator.tools(["add", "fail"])
    assistant = sdk.Agent(
        name="assistant", model=fakes.MODEL, tools=[multiply, *tools]
    )

    result = runner.run(assistant, "Add and multiply 2 and 3.")

    assert fake.requests[0]["tools"] == [
        *genai.Tools([multiply]).definitions(),
        *(tool.definition() for tool in tools),
    ]
    # The results go back in the order of the calls, an MCP tool's as its
    # text, errors included.
    assert fake.requests[1]["messages"][-3:] == [
        {
            "role": "tool",
            "tool_call_id": "call-1",
            "name": "add",
            "content": "5",
        },
        {
            "role": "tool",
            "tool_call_id": "call-2",
            "name": "multiply",
            "content": '{"product":6}',
        },
        {
            "role": "tool",
            "tool_call_id": "call-3",
            "name": "fail",
            "content": "Error executing tool fail: out of order",
        },
    ]
    assert result.final_output == "5 and 6"


def test_arun_runs_the_tools_of_an_mcp_server(calculator):
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "calculator__add", '{"a": 1, "b": 2}')
        ),
        fakes.answer("3"),
    )
    assistant = sdk.Agent(
        name="assistant",
        model=fakes.MODEL,
        tools=calculator.tools(["add"], use_tool_prefix=True),
    )

    result = asyncio.run(runner.arun(assistant, "Add 1 and 2."))

    assert fake.requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "name": "calculator__add",
        "content": "3",
    }
    assert result.final_output == "3"
