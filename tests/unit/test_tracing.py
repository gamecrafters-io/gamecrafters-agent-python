import asyncio
import datetime
import json
import logging

import genai
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.observability import tracing
from tests.unit import fakes


def _calculator(**fields):
    return sdk.Agent(
        name="calculator", model=fakes.MODEL, tools=[fakes.add], **fields
    )


def _addition():
    return fakes.calls_tools(
        fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}')
    )


def _traced_runner(*replies, **options):
    sink = sdk.InMemoryTraceSink()
    runner, fake = fakes.runner(*replies, trace_sinks=[sink], **options)
    return runner, fake, sink


def test_sink_receives_a_run_s_events_in_order_with_its_trace_id():
    runner, _, sink = _traced_runner(_addition(), fakes.answer("5"))

    result = runner.run(_calculator(), "What is 2 + 3?")

    events = sink.events
    assert [event.event_type for event in events] == [
        "run.started",
        "model.send",
        "model.response",
        "tool.allowed",
        "tool.started",
        "tool.completed",
        "model.send",
        "model.response",
        "run.completed",
    ]
    assert {event.trace_id for event in events} == {result.trace_id}
    assert {event.run_id for event in events} == {result.run_id}
    assert {event.name for event in events} == {"calculator"}
    assert all(event.schema_version == "1" for event in events)
    assert all(event.timestamp.tzinfo == datetime.UTC for event in events)


def test_events_form_spans_under_the_run():
    runner, _, sink = _traced_runner(_addition(), fakes.answer("5"))

    result = runner.run(_calculator(), "What is 2 + 3?")

    events = sink.events
    run_events = [events[0], events[3], events[-1]]
    assert all(event.span_id == result.run_id for event in run_events)
    assert all(event.parent_span_id is None for event in run_events)
    for opening, closing in [(1, 2), (4, 5), (6, 7)]:
        assert events[opening].span_id == events[closing].span_id
        assert events[opening].span_id != result.run_id
        assert events[opening].parent_span_id == result.run_id
    assert len({events[1].span_id, events[4].span_id, events[6].span_id}) == 3


def test_events_carry_the_details_of_requests_and_tool_calls():
    runner, _, sink = _traced_runner(_addition(), fakes.answer("5"))

    runner.run(_calculator(), "What is 2 + 3?")

    events = {event.event_type: event for event in sink.events}
    assert events["run.started"].data["model"] == fakes.MODEL
    assert events["model.send"].data["turn"] == 2
    assert events["model.response"].data["usage"]["total_tokens"] == 15
    assert events["tool.started"].data == {
        "tool_call_id": "call-1",
        "name": "add",
        "arguments": '{"a":2,"b":3}',
    }
    assert events["tool.completed"].data["result"] == "5"
    assert events["run.completed"].data["status"] == "completed"
    assert events["run.completed"].data["final_output"] == "5"


def test_run_that_raises_emits_run_failed_and_raises_the_exception():
    def explode() -> str:
        """Fails."""
        raise RuntimeError("The tool failed.")

    runner, _, sink = _traced_runner(
        fakes.calls_tools(fakes.tool_call("call-1", "explode", "{}"))
    )
    bomb = sdk.Agent(name="bomb", model=fakes.MODEL, tools=[explode])

    with pytest.raises(RuntimeError, match="The tool failed."):
        runner.run(bomb, "Go.")

    events = sink.events
    assert [event.event_type for event in events[-2:]] == [
        "tool.failed",
        "run.failed",
    ]
    assert events[-1].data == {
        "error_type": "RuntimeError",
        "message": "The tool failed.",
    }


def test_failed_request_emits_model_error():
    class _Failing(fakes.FakeProvider):
        def chat_completions_create(self, model, messages, **kwargs):
            raise genai.GenAIError("The provider is down.")

    sink = sdk.InMemoryTraceSink()
    runner = sdk.Runner(fakes.client(_Failing([])), trace_sinks=[sink])

    with pytest.raises(genai.GenAIError, match="down"):
        runner.run(_calculator(), "Hi")

    assert [event.event_type for event in sink.events] == [
        "run.started",
        "model.send",
        "model.error",
        "run.failed",
    ]


def test_run_takes_trace_ids_tags_and_metadata():
    runner, _, sink = _traced_runner(fakes.answer("Hello!"))
    assistant = _calculator(tags=["math", "shared"], metadata={"team": "a"})

    result = runner.run(
        assistant,
        "Hi",
        trace_id="trace-1",
        parent_run_id="parent-1",
        tags=["shared", "test"],
        metadata={"team": "b", "case": 7},
    )

    assert result.trace_id == "trace-1"
    assert result.parent_run_id == "parent-1"
    assert result.tags == ["math", "shared", "test"]
    assert result.metadata == {"team": "b", "case": 7}
    first = sink.events[0]
    assert first.trace_id == "trace-1"
    assert first.parent_run_id == "parent-1"
    assert first.parent_span_id == "parent-1"
    assert first.tags == ["math", "shared", "test"]
    assert first.metadata == {"team": "b", "case": 7}


def test_each_run_gets_new_ids():
    runner, _, _ = _traced_runner(fakes.answer("One."), fakes.answer("Two."))
    assistant = _calculator()

    first = runner.run(assistant, "Hi")
    second = runner.run(assistant, "Hi")

    assert first.run_id != second.run_id
    assert first.trace_id != second.trace_id


def test_events_cut_long_results_down_to_previews():
    def shout() -> str:
        """Returns a long text."""
        return "A" * 5000

    runner, _, sink = _traced_runner(
        fakes.calls_tools(fakes.tool_call("call-1", "shout", "{}")),
        fakes.answer("Loud."),
    )
    shouter = sdk.Agent(name="shouter", model=fakes.MODEL, tools=[shout])

    runner.run(shouter, "Shout.")

    (completed,) = [
        event for event in sink.events if event.event_type == "tool.completed"
    ]
    preview = completed.data["result"]
    assert len(preview) == tracing.PREVIEW_LENGTH
    assert preview.endswith("...")


def test_preview_encodes_values_that_are_not_text_as_json():
    assert tracing.preview("text") == "text"
    assert tracing.preview({"b": [1, 2]}) == '{"b":[1,2]}'
    assert tracing.preview(object()).startswith('"<object object')
    assert tracing.preview("abcdef", limit=5) == "ab..."


def test_deferred_run_emits_paused_then_resumed():
    class _Defer(sdk.ToolPolicy):
        def evaluate(self, context):
            return sdk.ToolDecision.defer("Ask me.")

    runner, _, sink = _traced_runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}')),
        fakes.answer("3"),
        policy=_Defer(),
    )
    paused = runner.run(_calculator(), "What is 1 + 2?")
    paused_events = [event.event_type for event in sink.events]
    sink.clear()

    result = runner.resume(_calculator(), paused, {"call-1": True})

    assert paused_events[-2:] == ["tool.deferred", "run.paused"]
    assert [event.event_type for event in sink.events] == [
        "run.resumed",
        "tool.allowed",
        "tool.started",
        "tool.completed",
        "model.send",
        "model.response",
        "run.completed",
    ]
    assert {event.run_id for event in sink.events} == {paused.run_id}
    assert result.run_id == paused.run_id


def test_streamed_runs_emit_the_same_events():
    runner, _, sink = _traced_runner(_addition(), fakes.answer("5"))
    streamed_runner, _, streamed_sink = _traced_runner(
        _addition(), fakes.answer("5")
    )

    runner.run(_calculator(), "What is 2 + 3?")
    list(streamed_runner.stream(_calculator(), "What is 2 + 3?"))

    assert [event.event_type for event in streamed_sink.events] == [
        event.event_type for event in sink.events
    ]


def test_async_runs_emit_the_same_events():
    runner, _, sink = _traced_runner(_addition(), fakes.answer("5"))
    async_runner, _, async_sink = _traced_runner(_addition(), fakes.answer("5"))

    runner.run(_calculator(), "What is 2 + 3?")
    asyncio.run(async_runner.arun(_calculator(), "What is 2 + 3?"))

    assert [event.event_type for event in async_sink.events] == [
        event.event_type for event in sink.events
    ]


def test_json_lines_sink_appends_one_event_per_line(tmp_path):
    path = tmp_path / "traces" / "run.jsonl"
    sink = sdk.JsonLinesTraceSink(path)
    runner, _ = fakes.runner(fakes.answer("Hello!"), trace_sinks=[sink])

    result = runner.run(_calculator(), "Hi")

    lines = path.read_text(encoding="utf-8").splitlines()
    events = [sdk.TraceEvent.model_validate_json(line) for line in lines]
    assert [event.event_type for event in events] == [
        "run.started",
        "model.send",
        "model.response",
        "run.completed",
    ]
    assert json.loads(lines[0])["run_id"] == result.run_id


def test_sink_that_fails_is_logged_and_the_run_goes_on(caplog):
    class _Broken(sdk.TraceSink):
        def emit(self, event):
            raise OSError("The disk is full.")

    working = sdk.InMemoryTraceSink()
    runner, _ = fakes.runner(
        fakes.answer("Hello!"), trace_sinks=[_Broken(), working]
    )

    with caplog.at_level(
        logging.ERROR, logger="gamecrafters.sdk.observability.tracing"
    ):
        result = runner.run(_calculator(), "Hi")

    assert result.final_output == "Hello!"
    assert len(working.events) == 4
    assert "failed on a run.started event" in caplog.text


def test_trace_events_are_frozen():
    event = sdk.TraceEvent(
        event_type="run.started",
        trace_id="t",
        run_id="r",
        span_id="r",
        name="n",
    )

    with pytest.raises(pydantic.ValidationError, match="frozen"):
        event.name = "other"
