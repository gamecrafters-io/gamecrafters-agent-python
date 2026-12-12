"""A trace sink that records runs as OpenTelemetry spans.

It is in the optional `opentelemetry` extra, which brings the OpenTelemetry
API; the application installs and configures an SDK:

    pip install "gamecrafters-agent[opentelemetry]"

Each span of a run's events becomes an OpenTelemetry span: the run
("invoke_agent assistant"), each model request ("chat openai/gpt-5-mini"),
each tool call ("execute_tool get_weather"), and each workflow and workflow
step. A nested run's span is a child of its tool call's span, and a run that
no other run started is a child of the span that is current when it starts.
A policy's decisions become events of the run's span.

Typical usage:

    from gamecrafters.sdk.observability import otel

    runner = sdk.Runner(trace_sinks=[otel.OpenTelemetryTraceSink()])
"""

from collections.abc import Mapping
import datetime
import threading
from typing import Any, override

from opentelemetry import trace
from opentelemetry.util import types as otel_types

from gamecrafters.sdk.observability import tracing

# The events that open a span, with the operation that names it.
_OPENING_EVENTS: Mapping[tracing.EventType, str] = {
    "run.started": "invoke_agent",
    "run.resumed": "invoke_agent",
    "model.send": "chat",
    "tool.started": "execute_tool",
    "workflow.started": "workflow",
    "step.started": "step",
}
# The events that close a span when its work succeeds or stops to wait.
_CLOSING_EVENTS = frozenset(
    {
        "run.completed",
        "run.paused",
        "model.response",
        "tool.completed",
        "workflow.completed",
        "step.completed",
    }
)
# The events that close a span when its work fails.
_FAILING_EVENTS = frozenset(
    {
        "run.failed",
        "model.error",
        "tool.failed",
        "workflow.failed",
        "step.failed",
    }
)
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)
_INSTRUMENTATION_NAME = "gamecrafters-agent"


class OpenTelemetryTraceSink(tracing.TraceSink):
    """A trace sink that turns trace events into OpenTelemetry spans.

    Span attributes carry the run's IDs, name and tags (`agent.run_id`,
    `agent.trace_id`, `agent.name`, ...), the events' details as
    `agent.data.<detail>`, with values other than text, numbers and booleans
    as previews, and the OpenTelemetry GenAI attributes that the details
    give, such as `gen_ai.request.model`, `gen_ai.tool.name` and
    `gen_ai.usage.input_tokens`.
    """

    def __init__(self, tracer: trace.Tracer | None = None):
        """Initializes the sink.

        Args:
            tracer: The OpenTelemetry tracer that makes the spans. Without
                one, the sink takes a tracer from the global tracer provider
                when it gets its first event.
        """
        self._tracer = tracer
        self._spans: dict[str, trace.Span] = {}
        self._lock = threading.Lock()

    @override
    def emit(self, event: tracing.TraceEvent) -> None:
        operation = _OPENING_EVENTS.get(event.event_type)
        if operation is not None:
            self._open(event, operation)
        elif event.event_type in _CLOSING_EVENTS:
            self._close(event, failed=False)
        elif event.event_type in _FAILING_EVENTS:
            self._close(event, failed=True)
        else:
            with self._lock:
                span = self._spans.get(event.span_id)
            if span is not None:
                span.add_event(
                    event.event_type,
                    _attributes(event),
                    timestamp=_nanoseconds(event.timestamp),
                )

    def _open(self, event: tracing.TraceEvent, operation: str) -> None:
        """Starts the span that an event opens."""
        with self._lock:
            parent = (
                None
                if event.parent_span_id is None
                else self._spans.get(event.parent_span_id)
            )
        context = None if parent is None else trace.set_span_in_context(parent)
        span = self._get_tracer().start_span(
            _span_name(event, operation),
            context=context,
            kind=trace.SpanKind.INTERNAL,
            attributes={
                "gen_ai.operation.name": operation,
                **_attributes(event),
                **_genai_attributes(event),
            },
            start_time=_nanoseconds(event.timestamp),
        )
        with self._lock:
            self._spans[event.span_id] = span

    def _close(self, event: tracing.TraceEvent, *, failed: bool) -> None:
        """Ends the span that an event closes."""
        with self._lock:
            span = self._spans.pop(event.span_id, None)
        if span is None:
            return
        span.set_attributes(_attributes(event) | _genai_attributes(event))
        if failed:
            message = str(event.data.get("message", ""))
            span.add_event(
                "exception",
                {
                    "exception.type": str(event.data.get("error_type", "")),
                    "exception.message": message,
                },
                timestamp=_nanoseconds(event.timestamp),
            )
            span.set_status(trace.Status(trace.StatusCode.ERROR, message))
        span.end(end_time=_nanoseconds(event.timestamp))

    def _get_tracer(self) -> trace.Tracer:
        """Returns the tracer, taking the global one the first time."""
        if self._tracer is None:
            self._tracer = trace.get_tracer(_INSTRUMENTATION_NAME)
        return self._tracer


def _span_name(event: tracing.TraceEvent, operation: str) -> str:
    """Returns the name of the span that an event opens."""
    match operation:
        case "chat":
            return f"chat {event.data.get('model', '')}".rstrip()
        case "execute_tool":
            return f"execute_tool {event.data.get('name', '')}".rstrip()
        case "step":
            return f"step {event.data.get('step_id', '')}".rstrip()
        case _:
            return f"{operation} {event.name}"


def _attributes(
    event: tracing.TraceEvent,
) -> dict[str, otel_types.AttributeValue]:
    """Returns the span attributes of an event."""
    attributes: dict[str, otel_types.AttributeValue] = {
        "agent.trace_id": event.trace_id,
        "agent.run_id": event.run_id,
        "agent.span_id": event.span_id,
        "agent.name": event.name,
    }
    if event.parent_run_id is not None:
        attributes["agent.parent_run_id"] = event.parent_run_id
    if event.tags:
        attributes["agent.tags"] = list(event.tags)
    for key, value in event.data.items():
        attribute = _attribute_value(value)
        if attribute is not None:
            attributes[f"agent.data.{key}"] = attribute
    return attributes


def _genai_attributes(
    event: tracing.TraceEvent,
) -> dict[str, otel_types.AttributeValue]:
    """Returns the OpenTelemetry GenAI attributes that an event gives."""
    data = event.data
    attributes: dict[str, otel_types.AttributeValue] = {}
    match event.event_type:
        case "run.started" | "run.resumed":
            attributes["gen_ai.agent.name"] = event.name
            if isinstance(data.get("model"), str):
                attributes["gen_ai.request.model"] = data["model"]
        case "model.send":
            if isinstance(data.get("model"), str):
                attributes["gen_ai.request.model"] = data["model"]
        case "model.response":
            if isinstance(data.get("response_id"), str):
                attributes["gen_ai.response.id"] = data["response_id"]
            if isinstance(data.get("finish_reason"), str):
                attributes["gen_ai.response.finish_reasons"] = [
                    data["finish_reason"]
                ]
            usage = data.get("usage")
            if isinstance(usage, dict):
                for field, attribute in (
                    ("prompt_tokens", "gen_ai.usage.input_tokens"),
                    ("completion_tokens", "gen_ai.usage.output_tokens"),
                ):
                    if isinstance(usage.get(field), int):
                        attributes[attribute] = usage[field]
        case "tool.started":
            if isinstance(data.get("name"), str):
                attributes["gen_ai.tool.name"] = data["name"]
            if isinstance(data.get("tool_call_id"), str):
                attributes["gen_ai.tool.call.id"] = data["tool_call_id"]
        case _:
            pass
    return attributes


def _attribute_value(value: Any) -> otel_types.AttributeValue | None:
    """Returns a detail as an attribute value, or None to leave it out."""
    if value is None:
        return None
    if isinstance(value, str | bool | int | float):
        return value
    return tracing.preview(value)


def _nanoseconds(timestamp: datetime.datetime) -> int:
    """Returns a time as nanoseconds since the Unix epoch."""
    return (timestamp - _EPOCH) // datetime.timedelta(microseconds=1) * 1000
