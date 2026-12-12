import asyncio
import threading
from typing import Any

import pytest

from gamecrafters import sdk
from tests.unit import fakes

_SEARCH_PARAMETERS = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


class _Search(sdk.SchemaTool):
    """A schema tool that records its calls and returns its result."""

    name = "search"
    description = "Searches the documentation."
    parameters = _SEARCH_PARAMETERS

    def __init__(self, result: Any = "found 2 pages"):
        self.result = result
        self.calls: list[dict[str, Any]] = []
        self.threads: list[int] = []

    def call(self, arguments):
        self.calls.append(arguments)
        self.threads.append(threading.get_ident())
        return self.result


def _searches(arguments='{"query": "mcp"}'):
    """Returns the fake's replies: a call of the search tool, then an answer."""
    return (
        fakes.calls_tools(fakes.tool_call("call-1", "search", arguments)),
        fakes.answer("Two pages."),
    )


def _assistant(*tools):
    return sdk.Agent(name="assistant", model=fakes.MODEL, tools=list(tools))


def test_schema_tool_definition_gives_its_name_description_and_parameters():
    search = _Search()

    definition = search.definition()

    assert definition == {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Searches the documentation.",
            "parameters": _SEARCH_PARAMETERS,
        },
    }
    # The definition holds a copy of the schema, which a caller can change.
    definition["function"]["parameters"]["required"].append("page")
    assert search.parameters["required"] == ["query"]


def test_schema_tool_without_a_description_leaves_it_out():
    class Ping(sdk.SchemaTool):
        """A schema tool without a description."""

        name = "ping"
        parameters = {"type": "object", "properties": {}}

        def call(self, arguments):
            return "pong"

    assert Ping().definition() == {
        "type": "function",
        "function": {
            "name": "ping",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    assert Ping().metadata == sdk.ToolMetadata()
    assert repr(Ping()) == "<Ping 'ping'>"


def test_schema_tool_needs_a_name_parameters_and_a_call():
    class Unfinished(sdk.SchemaTool):  # pylint: disable=abstract-method
        """A schema tool without parameters or a call."""

        name = "unfinished"

    with pytest.raises(TypeError, match="abstract"):
        # pylint: disable-next=abstract-class-instantiated
        Unfinished()  # type: ignore[abstract]


def test_agent_keeps_its_schema_tools_as_they_are():
    search = _Search()

    assistant = _assistant(search)

    assert assistant.tools[0] is search


def test_run_calls_a_schema_tool_with_the_model_arguments():
    search = _Search()
    runner, fake = fakes.runner(*_searches())

    result = runner.run(_assistant(search), "Find the MCP docs.")

    assert search.calls == [{"query": "mcp"}]
    assert fake.requests[0]["tools"] == [search.definition()]
    assert fake.requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "name": "search",
        "content": "found 2 pages",
    }
    assert result.final_output == "Two pages."
    assert fakes.tool_outcomes(result) == ["completed"]


def test_run_sends_a_result_that_is_not_text_as_json():
    search = _Search(result={"pages": 2, "titles": ["MCP", "Tools"]})
    runner, fake = fakes.runner(*_searches())

    runner.run(_assistant(search), "Find the MCP docs.")

    assert fake.requests[1]["messages"][-1]["content"] == (
        '{"pages":2,"titles":["MCP","Tools"]}'
    )


def test_run_refuses_arguments_that_are_not_an_object():
    search = _Search()
    runner, _ = fakes.runner(*_searches("[1, 2]"))

    with pytest.raises(ValueError, match="Invalid arguments for tool 'search'"):
        runner.run(_assistant(search), "Find the MCP docs.")

    assert not search.calls


def test_run_refuses_two_tools_of_one_name():
    def search(query: str) -> str:
        return query

    runner, _ = fakes.runner(fakes.answer("Hi."))

    with pytest.raises(
        ValueError, match="More than one tool is named 'search'"
    ):
        runner.run(_assistant(search, _Search()), "Hi")


def test_arun_awaits_the_acall_of_a_schema_tool():
    class AsyncSearch(_Search):
        """A search tool whose calls an async run must await."""

        def call(self, arguments):
            raise AssertionError("An async run must await acall.")

        async def acall(self, arguments):
            self.calls.append(arguments)
            await asyncio.sleep(0)
            return "found while awaiting"

    search = AsyncSearch()
    runner, fake = fakes.runner(*_searches())

    asyncio.run(runner.arun(_assistant(search), "Find the MCP docs."))

    assert search.calls == [{"query": "mcp"}]
    assert fake.requests[1]["messages"][-1]["content"] == (
        "found while awaiting"
    )


def test_arun_runs_call_in_a_worker_thread_by_default():
    search = _Search()
    runner, _ = fakes.runner(*_searches())

    result = asyncio.run(runner.arun(_assistant(search), "Find the MCP docs."))

    assert search.calls == [{"query": "mcp"}]
    assert search.threads[0] != threading.get_ident()
    assert result.final_output == "Two pages."


def test_stream_runs_schema_tools():
    search = _Search()
    runner, _ = fakes.runner(*_searches())

    events = list(runner.stream(_assistant(search), "Find the MCP docs."))

    assert [
        event.message.content
        for event in events
        if isinstance(event, sdk.ToolResultEvent)
    ] == ["found 2 pages"]
    assert isinstance(events[-1], sdk.RunResultEvent)
    assert events[-1].result.final_output == "Two pages."


def test_policies_read_the_metadata_of_schema_tools():
    class DeleteFile(sdk.SchemaTool):
        """A tool whose calls need approval."""

        name = "delete_file"
        parameters = {
            "type": "object",
            "properties": {"path": {"type": "string"}},
        }
        metadata = sdk.ToolMetadata(risk_level="high", requires_approval=True)

        def __init__(self):
            self.calls = []

        def call(self, arguments):
            self.calls.append(arguments)
            return "deleted"

    delete_file = DeleteFile()
    runner, _ = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "delete_file", '{"path": "a.log"}')
        ),
        fakes.answer("Deleted."),
        policy=sdk.RequireApproval(),
    )
    janitor = sdk.Agent(name="janitor", model=fakes.MODEL, tools=[delete_file])

    paused = runner.run(janitor, "Delete a.log.")

    assert paused.status == "requires_input"
    assert [
        (call.name, call.arguments) for call in paused.pending_tool_calls
    ] == [("delete_file", {"path": "a.log"})]
    assert not delete_file.calls

    result = runner.resume(janitor, paused, {"call-1": True})

    assert delete_file.calls == [{"path": "a.log"}]
    assert result.final_output == "Deleted."
