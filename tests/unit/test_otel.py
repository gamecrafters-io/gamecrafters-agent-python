from opentelemetry import trace
from opentelemetry.sdk import trace as sdk_trace
from opentelemetry.sdk.trace import export
from opentelemetry.sdk.trace.export import in_memory_span_exporter
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.observability import otel
from tests.unit import fakes


@pytest.fixture(name="spans")
def _spans():
    """Yields a tracer and the exporter that keeps its finished spans."""
    exporter = in_memory_span_exporter.InMemorySpanExporter()
    provider = sdk_trace.TracerProvider()
    provider.add_span_processor(export.SimpleSpanProcessor(exporter))
    yield provider.get_tracer("test"), exporter
    provider.shutdown()


def _calculator():
    return sdk.Agent(name="calculator", model=fakes.MODEL, tools=[fakes.add])


def _addition():
    return fakes.calls_tools(
        fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}')
    )


def _by_name(exporter):
    return {span.name: span for span in exporter.get_finished_spans()}


def test_run_becomes_a_span_with_request_and_tool_spans(spans):
    tracer, exporter = spans
    runner, _ = fakes.runner(
        _addition(),
        fakes.answer("5"),
        trace_sinks=[otel.OpenTelemetryTraceSink(tracer)],
    )

    result = runner.run(_calculator(), "What is 2 + 3?")

    finished = exporter.get_finished_spans()
    assert [span.name for span in finished] == [
        "chat openai/fake-model",
        "execute_tool add",
        "chat openai/fake-model",
        "invoke_agent calculator",
    ]
    root = finished[-1]
    assert root.parent is None
    for child in finished[:-1]:
        assert child.parent is not None
        assert child.parent.span_id == root.context.span_id
        assert child.context.trace_id == root.context.trace_id
    assert root.attributes["agent.run_id"] == result.run_id
    assert root.attributes["agent.trace_id"] == result.trace_id
    assert root.attributes["gen_ai.operation.name"] == "invoke_agent"
    assert root.attributes["gen_ai.agent.name"] == "calculator"
    assert root.attributes["agent.data.status"] == "completed"
    tool = finished[1]
    assert tool.attributes["gen_ai.tool.name"] == "add"
    assert tool.attributes["gen_ai.tool.call.id"] == "call-1"
    assert tool.attributes["agent.name"] == "calculator"
    assert tool.attributes["agent.data.result"] == "5"
    chat = finished[0]
    assert chat.attributes["gen_ai.request.model"] == fakes.MODEL
    assert chat.attributes["gen_ai.usage.input_tokens"] == 10
    assert chat.attributes["gen_ai.usage.output_tokens"] == 5
    assert chat.attributes["gen_ai.response.finish_reasons"] == ("tool_calls",)
    assert all(
        span.status.status_code is trace.StatusCode.UNSET for span in finished
    )


def test_policy_decisions_become_events_of_the_run_span(spans):
    tracer, exporter = spans
    runner, _ = fakes.runner(
        _addition(),
        fakes.answer("5"),
        trace_sinks=[otel.OpenTelemetryTraceSink(tracer)],
    )

    runner.run(_calculator(), "What is 2 + 3?")

    root = _by_name(exporter)["invoke_agent calculator"]
    assert [event.name for event in root.events] == ["tool.allowed"]
    assert root.events[0].attributes["agent.data.name"] == "add"


def test_failures_set_the_error_status(spans):
    tracer, exporter = spans

    def explode() -> str:
        """Fails."""
        raise RuntimeError("The tool failed.")

    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "explode", "{}")),
        trace_sinks=[otel.OpenTelemetryTraceSink(tracer)],
    )
    bomb = sdk.Agent(name="bomb", model=fakes.MODEL, tools=[explode])

    with pytest.raises(RuntimeError):
        runner.run(bomb, "Go.")

    finished = _by_name(exporter)
    for name in ("execute_tool explode", "invoke_agent bomb"):
        span = finished[name]
        assert span.status.status_code is trace.StatusCode.ERROR
        assert span.status.description == "The tool failed."
        (exception,) = [
            event for event in span.events if event.name == "exception"
        ]
        assert exception.attributes["exception.type"] == "RuntimeError"


def test_run_is_a_child_of_the_current_span(spans):
    tracer, exporter = spans
    runner, _ = fakes.runner(
        fakes.answer("Hello!"),
        trace_sinks=[otel.OpenTelemetryTraceSink(tracer)],
    )

    with tracer.start_as_current_span("request") as request:
        runner.run(_calculator(), "Hi")

    root = _by_name(exporter)["invoke_agent calculator"]
    assert root.parent is not None
    assert root.parent.span_id == request.get_span_context().span_id


def test_nested_run_is_a_child_of_its_tool_call_span(spans):
    tracer, exporter = spans
    researcher = sdk.Agent(name="researcher", model=fakes.MODEL)
    manager = sdk.Agent(
        name="manager",
        model=fakes.MODEL,
        tools=[sdk.agent_tool(researcher)],
    )
    runner, _ = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "researcher", '{"input": "Find it."}')
        ),
        fakes.answer("Found it."),
        fakes.answer("The researcher found it."),
        trace_sinks=[otel.OpenTelemetryTraceSink(tracer)],
    )

    runner.run(manager, "Ask the researcher.")

    finished = _by_name(exporter)
    nested = finished["invoke_agent researcher"]
    tool = finished["execute_tool researcher"]
    assert nested.parent is not None
    assert nested.parent.span_id == tool.context.span_id
    assert nested.attributes["agent.parent_run_id"] == (
        finished["invoke_agent manager"].attributes["agent.run_id"]
    )


class _Counter(pydantic.BaseModel):
    """A workflow state that counts."""

    count: int = 0


def test_workflow_and_steps_become_spans(spans):
    tracer, exporter = spans
    workflow = sdk.Workflow(_Counter, name="counter")
    workflow.add_step("increment", lambda state: {"count": state.count + 1})
    workflow.connect(sdk.START, "increment")
    workflow.connect(
        "increment",
        ["increment", sdk.END],
        condition=lambda state: sdk.END if state.count == 2 else "increment",
    )

    workflow.run(_Counter(), trace_sinks=[otel.OpenTelemetryTraceSink(tracer)])

    finished = exporter.get_finished_spans()
    assert [span.name for span in finished] == [
        "step increment",
        "step increment",
        "workflow counter",
    ]
    assert all(
        span.parent is not None
        and span.parent.span_id == finished[-1].context.span_id
        for span in finished[:-1]
    )
