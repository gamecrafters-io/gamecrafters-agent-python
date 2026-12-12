import asyncio
import datetime

import pydantic
import pytest

from gamecrafters import sdk
from tests.unit import fakes


def _two_additions():
    return fakes.calls_tools(
        fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}'),
        fakes.tool_call("call-2", "add", '{"a": 3, "b": 4}'),
    )


def _calculator():
    return sdk.Agent(name="calculator", model=fakes.MODEL, tools=[fakes.add])


def test_steps_match_the_responses_and_tool_messages_in_order():
    runner, _ = fakes.runner(_two_additions(), fakes.answer("3 and 7"))

    result = runner.run(_calculator(), "Add 1 + 2 and 3 + 4.")

    assert [step.type for step in result.steps] == [
        "model_response",
        "tool_call",
        "tool_call",
        "model_response",
    ]
    model_steps = [
        step for step in result.steps if isinstance(step, sdk.ModelResponseStep)
    ]
    assert [step.response_id for step in model_steps] == [
        response.id for response in result.responses
    ]
    tool_steps = [
        step for step in result.steps if isinstance(step, sdk.ToolCallStep)
    ]
    tool_messages = [
        message
        for message in result.new_messages
        if isinstance(message, sdk.ToolMessage)
    ]
    assert [(step.tool_call_id, step.name) for step in tool_steps] == [
        (message.tool_call_id, message.name) for message in tool_messages
    ]
    assert [message.content for message in tool_messages] == ["3", "7"]
    assert all(step.outcome == "completed" for step in tool_steps)
    assert all(step.run_id is None for step in tool_steps)


def test_steps_have_ordered_utc_times():
    runner, _ = fakes.runner(_two_additions(), fakes.answer("3 and 7"))

    result = runner.run(_calculator(), "Add 1 + 2 and 3 + 4.")

    for step in result.steps:
        assert step.started_at.tzinfo == datetime.UTC
        assert step.started_at <= step.ended_at
    for earlier, later in zip(result.steps, result.steps[1:]):
        assert earlier.ended_at <= later.started_at


def test_run_makes_one_request_per_turn_with_the_tool_definitions():
    runner, fake = fakes.runner(_two_additions(), fakes.answer("3 and 7"))

    runner.run(_calculator(), "Add 1 + 2 and 3 + 4.")

    assert len(fake.requests) == 2
    for request in fake.requests:
        assert [tool["function"]["name"] for tool in request["tools"]] == [
            "add"
        ]
        assert "max_turns" not in request
    assert [message["role"] for message in fake.requests[1]["messages"]] == [
        "user",
        "assistant",
        "tool",
        "tool",
    ]


def test_agent_without_tools_sends_no_tool_definitions():
    runner, fake = fakes.runner(fakes.answer("Hello!"))

    runner.run(sdk.Agent(name="assistant", model=fakes.MODEL), "Hi")

    assert "tools" not in fake.requests[0]


def test_run_validates_every_call_before_running_any():
    ran = []

    def record(text: str) -> str:
        """Records text.

        Args:
            text: The text.
        """
        ran.append(text)
        return "Recorded."

    runner, _ = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "record", '{"text": "first"}'),
            fakes.tool_call("call-2", "record", '{"text": 3}'),
        )
    )
    recorder = sdk.Agent(name="recorder", model=fakes.MODEL, tools=[record])

    with pytest.raises(ValueError, match="Invalid arguments for tool 'record'"):
        runner.run(recorder, "Record two things.")

    assert not ran


def test_tool_exceptions_propagate_and_leave_the_session_unchanged():
    def explode() -> str:
        """Fails."""
        raise RuntimeError("The tool failed.")

    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "explode", "{}"))
    )
    session = sdk.Session()
    bomb = sdk.Agent(name="bomb", model=fakes.MODEL, tools=[explode])

    with pytest.raises(RuntimeError, match="The tool failed."):
        runner.run(bomb, "Go.", session=session)

    assert session.read().revision == 0


def test_tool_definitions_in_the_openai_format_go_as_they_are():
    definition = {
        "type": "function",
        "function": {
            "name": "lookup",
            "description": "Looks something up.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    runner, fake = fakes.runner(fakes.answer("Nothing to look up."))

    runner.run(
        sdk.Agent(
            name="calculator", model=fakes.MODEL, tools=[fakes.add, definition]
        ),
        "Hi",
    )

    assert [tool["function"]["name"] for tool in fake.requests[0]["tools"]] == [
        "add",
        "lookup",
    ]


def test_steps_come_back_from_json():
    runner, _ = fakes.runner(_two_additions(), fakes.answer("3 and 7"))
    result = runner.run(_calculator(), "Add 1 + 2 and 3 + 4.")

    loaded = sdk.RunResult.model_validate_json(result.model_dump_json())

    assert loaded.steps == result.steps
    assert loaded.responses == result.responses
    assert loaded.run_id == result.run_id


def test_arun_records_the_same_steps():
    runner, _ = fakes.runner(_two_additions(), fakes.answer("3 and 7"))

    result = asyncio.run(runner.arun(_calculator(), "Add 1 + 2 and 3 + 4."))

    assert [step.type for step in result.steps] == [
        "model_response",
        "tool_call",
        "tool_call",
        "model_response",
    ]


def test_step_validates_as_the_model_of_its_type():
    adapter = pydantic.TypeAdapter(sdk.RunStep)
    now = datetime.datetime.now(datetime.UTC)

    step = adapter.validate_python(
        {
            "type": "tool_call",
            "started_at": now,
            "ended_at": now,
            "tool_call_id": "call-1",
            "name": "add",
            "outcome": "denied",
        }
    )

    assert isinstance(step, sdk.ToolCallStep)


def test_runner_rejects_a_negative_max_depth():
    with pytest.raises(ValueError, match="max_depth must be at least 0"):
        sdk.Runner(fakes.client(fakes.FakeProvider([])), max_depth=-1)
