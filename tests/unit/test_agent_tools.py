import asyncio
import json

from genai.framework import chat
import pydantic
import pytest

from gamecrafters import sdk
from tests.unit import fakes


class _Capital(pydantic.BaseModel):
    """A country's capital city."""

    country: str
    city: str


def _asks(name, task, call_id="call-1"):
    return fakes.calls_tools(
        fakes.tool_call(call_id, name, json.dumps({"input": task}))
    )


def _researcher(**fields):
    return sdk.Agent(
        name="researcher",
        model=fakes.MODEL,
        instructions="Research carefully.",
        **fields,
    )


def _manager(*tools):
    return sdk.Agent(name="manager", model=fakes.MODEL, tools=list(tools))


def test_agent_tool_takes_the_agent_s_name_by_default():
    researcher = _researcher()

    tool = sdk.agent_tool(researcher)

    assert tool.agent is researcher
    assert tool.name == "researcher"
    assert tool.description == (
        "Gives a task to the researcher agent and returns its answer."
    )
    assert tool.metadata == sdk.ToolMetadata()


def test_agent_tool_describes_a_text_input():
    tool = sdk.agent_tool(
        _researcher(), name="research", description="Researches a topic."
    )

    definition = tool.function_tool().definition()

    assert definition["function"]["name"] == "research"
    assert definition["function"]["description"] == "Researches a topic."
    parameters = definition["function"]["parameters"]
    assert parameters["properties"]["input"]["type"] == "string"
    assert parameters["required"] == ["input"]


def test_call_runs_the_agent_in_a_nested_run():
    sink = sdk.InMemoryTraceSink()
    runner, fake = fakes.runner(
        _asks("researcher", "What is the capital of France?"),
        fakes.answer("Paris."),
        fakes.answer("The capital is Paris."),
        trace_sinks=[sink],
    )

    result = runner.run(
        _manager(sdk.agent_tool(_researcher())), "Ask about France."
    )

    assert result.final_output == "The capital is Paris."
    assert fake.requests[1]["messages"] == [
        {"role": "system", "content": "Research carefully."},
        {"role": "user", "content": "What is the capital of France?"},
    ]
    assert result.new_messages[1] == sdk.ToolMessage(
        tool_call_id="call-1", name="researcher", content="Paris."
    )
    (step,) = [
        step for step in result.steps if isinstance(step, sdk.ToolCallStep)
    ]
    assert step.run_id is not None
    assert step.run_id != result.run_id
    nested = [event for event in sink.events if event.run_id == step.run_id]
    assert [event.event_type for event in nested] == [
        "run.started",
        "model.send",
        "model.response",
        "run.completed",
    ]
    assert {event.trace_id for event in nested} == {result.trace_id}
    assert {event.parent_run_id for event in nested} == {result.run_id}
    (tool_started,) = [
        event for event in sink.events if event.event_type == "tool.started"
    ]
    assert nested[0].parent_span_id == tool_started.span_id
    assert nested[0].data["depth"] == 1


def test_nested_usage_adds_to_the_parent_s():
    runner, _ = fakes.runner(
        _asks("researcher", "Find it."),
        fakes.answer("Found."),
        fakes.answer("Done."),
    )

    result = runner.run(_manager(sdk.agent_tool(_researcher())), "Go.")

    assert len(result.responses) == 2
    assert result.usage == chat.CompletionUsage(
        prompt_tokens=30,
        completion_tokens=15,
        total_tokens=45,
        prompt_tokens_details=chat.PromptTokensDetails(cached_tokens=12),
    )


def test_agent_with_an_output_type_answers_with_json():
    runner, fake = fakes.runner(
        _asks("researcher", "France?"),
        fakes.answer('{"country": "France", "city": "Paris"}'),
        fakes.answer("Paris."),
    )

    runner.run(
        _manager(sdk.agent_tool(_researcher(output_type=_Capital))), "Go."
    )

    assert json.loads(fake.requests[2]["messages"][-1]["content"]) == {
        "country": "France",
        "city": "Paris",
    }


def test_deny_all_on_the_parent_run_stops_the_agent_tool():
    runner, fake = fakes.runner(
        _asks("researcher", "Find it."),
        fakes.answer("I could not ask."),
        policy=sdk.DenyAll(),
    )

    result = runner.run(_manager(sdk.agent_tool(_researcher())), "Go.")

    assert len(fake.requests) == 2
    assert fakes.tool_outcomes(result) == ["denied"]


def test_parent_policy_also_decides_the_nested_run_s_tools():
    searched = []

    def search(query: str) -> str:
        """Searches the web.

        Args:
            query: The query.
        """
        searched.append(query)
        return "Results."

    runner, fake = fakes.runner(
        _asks("researcher", "Find it."),
        fakes.calls_tools(
            fakes.tool_call("call-9", "search", '{"query": "it"}')
        ),
        fakes.answer("I may not search."),
        fakes.answer("The researcher could not search."),
        policy=sdk.AllowList(["researcher"]),
    )
    researcher = _researcher(tools=[search])

    result = runner.run(_manager(sdk.agent_tool(researcher)), "Go.")

    assert not searched
    denial = json.loads(fake.requests[2]["messages"][-1]["content"])
    assert denial["reason"] == "The tool is not on the allowlist."
    assert result.final_output == "The researcher could not search."


def test_agents_that_call_each_other_stop_at_the_depth_limit():
    ping = sdk.Agent(name="ping", model=fakes.MODEL)
    pong = sdk.Agent(
        name="pong", model=fakes.MODEL, tools=[sdk.agent_tool(ping)]
    )
    ping.tools = [*ping.tools, sdk.agent_tool(pong)]
    runner, fake = fakes.runner(
        _asks("pong", "Ping."),
        _asks("ping", "Pong."),
        _asks("pong", "Ping."),
        max_depth=2,
    )

    with pytest.raises(sdk.MaxDepthExceededError, match="3 levels deep"):
        runner.run(ping, "Start.")

    assert len(fake.requests) == 3


def test_nested_run_that_cannot_finish_answers_with_an_error():
    @sdk.tool_metadata(requires_approval=True)
    def delete_file(path: str) -> str:
        """Deletes a file.

        Args:
            path: The file.
        """
        return path

    runner, fake = fakes.runner(
        _asks("janitor", "Delete a.log."),
        fakes.calls_tools(
            fakes.tool_call("call-9", "delete_file", '{"path": "a.log"}')
        ),
        fakes.answer("The janitor needs approval."),
        policy=sdk.RequireApproval(),
    )
    janitor = sdk.Agent(name="janitor", model=fakes.MODEL, tools=[delete_file])

    result = runner.run(_manager(sdk.agent_tool(janitor)), "Clean up.")

    assert result.status == "completed"
    content = json.loads(fake.requests[2]["messages"][-1]["content"])
    assert content == {
        "error": "The janitor agent stopped before it answered.",
        "status": "requires_input",
    }


def test_arun_runs_nested_runs_without_blocking():
    runner, _ = fakes.runner(
        _asks("researcher", "Find it."),
        fakes.answer("Found."),
        fakes.answer("Done."),
    )

    result = asyncio.run(
        runner.arun(_manager(sdk.agent_tool(_researcher())), "Go.")
    )

    assert result.final_output == "Done."
    assert result.new_messages[1].content == "Found."


def test_agent_tool_placeholder_refuses_to_run_outside_a_runner():
    function = sdk.agent_tool(_researcher()).function_tool()

    with pytest.raises(NotImplementedError, match="nested runs"):
        function(input="Find it.")
