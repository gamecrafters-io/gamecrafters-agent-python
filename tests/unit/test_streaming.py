import asyncio

from genai.framework import chat
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.agents import streaming
from tests.unit import fakes


class _Calculator:
    """A calculator agent, and the additions that it ran."""

    def __init__(self):
        self.ran: list[tuple[int, int]] = []

        def add(a: int, b: int) -> int:
            """Adds two numbers.

            Args:
                a: The first number.
                b: The second number.
            """
            self.ran.append((a, b))
            return a + b

        self.agent = sdk.Agent(
            name="calculator", model=fakes.MODEL, tools=[add]
        )


def _replies():
    return [
        fakes.calls_tools(
            fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}'),
            content="Let me add.",
        ),
        fakes.answer("2 + 3 = 5", reasoning="Easy."),
    ]


def _summary(result):
    return (
        result.status,
        result.final_output,
        result.messages,
        result.new_messages,
        result.usage,
        [response.choices for response in result.responses],
    )


def test_join_chunks_rebuilds_the_completion():
    message = fakes.calls_tools(
        fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}'),
        fakes.tool_call("call-2", "add", '{"a": 4, "b": 5}'),
        content="Adding.",
    )
    message.reasoning_content = "Two sums."

    joined = streaming.join_chunks(fakes.chunks("id-1", "m", message))

    assert joined == fakes.completion("id-1", "m", message)


def test_join_chunks_keeps_the_last_extra_content_of_a_tool_call():
    chunk = chat.ChatCompletionChunk(
        id="id-1",
        created=0,
        model="m",
        choices=[
            chat.StreamChoice(
                index=0,
                delta=chat.ChoiceDelta(
                    tool_calls=[
                        chat.ChoiceDeltaToolCall(
                            index=0,
                            id="call-1",
                            function=chat.ChoiceDeltaFunction(
                                name="add", arguments="{}"
                            ),
                            extra_content={"google": {"thought": "x"}},
                        )
                    ]
                ),
            )
        ],
    )

    joined = streaming.join_chunks([chunk])

    (tool_call,) = joined.choices[0].message.tool_calls or []
    assert tool_call.extra_content == {"google": {"thought": "x"}}
    assert joined.choices[0].message.role == "assistant"


def test_join_chunks_rejects_an_empty_stream():
    with pytest.raises(ValueError, match="without chunks"):
        streaming.join_chunks([])


def test_stream_yields_deltas_tool_calls_results_and_the_result():
    calculator = _Calculator()
    runner, _ = fakes.runner(*_replies())

    events = list(runner.stream(calculator.agent, "What is 2 + 3?"))

    assert [event.type for event in events] == [
        "text_delta",
        "text_delta",
        "tool_call",
        "tool_result",
        "reasoning_delta",
        "reasoning_delta",
        "text_delta",
        "text_delta",
        "run_result",
    ]
    texts = [
        event.delta for event in events if isinstance(event, sdk.TextDeltaEvent)
    ]
    assert "".join(texts) == "Let me add.2 + 3 = 5"
    assert isinstance(events[2], sdk.ToolCallEvent)
    assert events[2].tool_call == fakes.tool_call(
        "call-1", "add", '{"a": 2, "b": 3}'
    )
    assert isinstance(events[3], sdk.ToolResultEvent)
    assert events[3].message == sdk.ToolMessage(
        tool_call_id="call-1", name="add", content="5"
    )
    assert isinstance(events[-1], sdk.RunResultEvent)
    assert events[-1].result.final_output == "2 + 3 = 5"
    assert calculator.ran == [(2, 3)]


def test_streamed_and_unstreamed_runs_are_equal():
    streamed_runner, _ = fakes.runner(*_replies())
    runner, _ = fakes.runner(*_replies())

    *_, last = streamed_runner.stream(_Calculator().agent, "What is 2 + 3?")
    result = runner.run(_Calculator().agent, "What is 2 + 3?")

    assert isinstance(last, sdk.RunResultEvent)
    assert _summary(last.result) == _summary(result)


def test_astream_equals_arun():
    async def collect():
        streamed_runner, _ = fakes.runner(*_replies())
        runner, _ = fakes.runner(*_replies())
        events = [
            event
            async for event in streamed_runner.astream(
                _Calculator().agent, "What is 2 + 3?"
            )
        ]
        result = await runner.arun(_Calculator().agent, "What is 2 + 3?")
        return events, result

    events, result = asyncio.run(collect())

    assert [event.type for event in events][-1] == "run_result"
    assert _summary(events[-1].result) == _summary(result)


def test_closing_the_stream_stops_the_run():
    calculator = _Calculator()
    runner, fake = fakes.runner(*_replies())
    session = sdk.Session()
    events = runner.stream(calculator.agent, "What is 2 + 3?", session=session)

    first = next(events)
    events.close()

    assert first == sdk.TextDeltaEvent(delta="Let m")
    assert len(fake.requests) == 1
    assert fake.streams_closed == 1
    assert not calculator.ran
    assert session.read().revision == 0


def test_closing_the_async_stream_stops_the_run():
    calculator = _Calculator()
    runner, fake = fakes.runner(*_replies())

    async def take_first():
        events = runner.astream(calculator.agent, "What is 2 + 3?")
        first = await anext(events)
        await events.aclose()
        return first

    first = asyncio.run(take_first())

    assert first == sdk.TextDeltaEvent(delta="Let m")
    assert len(fake.requests) == 1
    assert not calculator.ran


def test_stream_writes_the_session_when_it_ends():
    calculator = _Calculator()
    runner, _ = fakes.runner(*_replies())
    session = sdk.Session()

    *_, last = runner.stream(
        calculator.agent, "What is 2 + 3?", session=session
    )

    assert isinstance(last, sdk.RunResultEvent)
    assert session.get_messages() == last.result.messages


def test_stream_raises_the_errors_of_the_run():
    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "subtract", "{}"))
    )

    with pytest.raises(ValueError, match="Cannot run tool 'subtract'"):
        list(runner.stream(_Calculator().agent, "What is 3 - 2?"))


def test_stream_events_validate_as_the_model_of_their_type():
    adapter = pydantic.TypeAdapter(sdk.StreamEvent)

    event = adapter.validate_python({"type": "text_delta", "delta": "Hi"})

    assert event == sdk.TextDeltaEvent(delta="Hi")
