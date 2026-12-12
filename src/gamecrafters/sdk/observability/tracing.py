"""Tracing: structured events for runs, model requests and tool calls.

Runs and workflows emit `TraceEvent`s to the trace sinks of their runner or
call, after aisuite's `tracing` package: `run.started`, `model.send`,
`tool.started`, and so on. Every run has a run ID and a trace ID; a nested
run, such as an agent tool's, shares its parent's trace ID and names its
parent's run ID, so the events of related runs can be put together.

Events come in spans: a run, each model request and each tool call has a
span ID, and its events name it. Events that open a span (`run.started`,
`model.send`, `tool.started`) are matched by events that close it
(`run.completed`, `model.response`, `tool.completed`, or their failures).

Tool arguments, results and outputs appear as previews of at most
`PREVIEW_LENGTH` characters.

Typical usage:

    sink = sdk.JsonLinesTraceSink("traces.jsonl")
    runner = sdk.Runner(trace_sinks=[sink])
"""

import abc
from collections.abc import Iterable, Mapping
import datetime
import logging
import os
import pathlib
import threading
from typing import Any, Literal, TypeAlias
import uuid

import pydantic

# The version of the events' format, which changes when a field's meaning
# does.
TRACE_SCHEMA_VERSION = "1"

# The most characters of a preview.
PREVIEW_LENGTH = 2000

# The kinds of events.
EventType: TypeAlias = Literal[
    "run.started",
    "run.resumed",
    "run.paused",
    "run.completed",
    "run.failed",
    "model.send",
    "model.response",
    "model.error",
    "tool.allowed",
    "tool.denied",
    "tool.deferred",
    "tool.started",
    "tool.completed",
    "tool.failed",
    "workflow.started",
    "workflow.completed",
    "workflow.failed",
    "step.started",
    "step.completed",
    "step.failed",
]

_ANY_ADAPTER: pydantic.TypeAdapter[Any] = pydantic.TypeAdapter(Any)
_LOGGER = logging.getLogger(__name__)


def new_id() -> str:
    """Returns a new random ID for a run, a trace, a span or an event."""
    return uuid.uuid4().hex


def now() -> datetime.datetime:
    """Returns the current time in UTC."""
    return datetime.datetime.now(datetime.UTC)


def preview(value: Any, limit: int = PREVIEW_LENGTH) -> str:
    """Returns a value as text of at most `limit` characters.

    Args:
        value: A string, kept as is, or any other value, encoded as JSON with
            the string form of what JSON cannot encode.
        limit: The most characters to return.

    Returns:
        The text, cut short with "..." when it is longer than `limit`.
    """
    if isinstance(value, str):
        text = value
    else:
        text = _ANY_ADAPTER.dump_json(value, fallback=str).decode()
    if len(text) <= limit:
        return text
    return text[: max(limit - 3, 0)] + "..."


class TraceEvent(pydantic.BaseModel):
    """Something that happened in a run or a workflow.

    Attributes:
        schema_version: The version of the events' format.
        event_id: The ID of the event.
        event_type: What happened, such as "tool.completed".
        timestamp: When it happened, in UTC.
        trace_id: The ID of the trace, which related runs share.
        run_id: The ID of the run or workflow run.
        parent_run_id: The ID of the run that started this one, or None.
        span_id: The ID of the span: the run's own ID for events about the
            whole run, or the ID of a model request, tool call or step.
        parent_span_id: The ID of the span that the span belongs to, or None
            for a run that no other run started.
        name: The name of the agent or workflow.
        tags: The run's tags.
        metadata: The run's metadata.
        data: Details of the event, such as a tool's name and a preview of
            its result.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    schema_version: str = TRACE_SCHEMA_VERSION
    event_id: str = pydantic.Field(default_factory=new_id)
    event_type: EventType
    timestamp: datetime.datetime = pydantic.Field(default_factory=now)
    trace_id: str
    run_id: str
    parent_run_id: str | None = None
    span_id: str
    parent_span_id: str | None = None
    name: str
    tags: list[str] = pydantic.Field(default_factory=list)
    metadata: dict[str, Any] = pydantic.Field(default_factory=dict)
    data: dict[str, Any] = pydantic.Field(default_factory=dict)


class TraceSink(abc.ABC):
    """A destination for trace events.

    Runs call `emit` from the thread or task that runs them, so a sink that
    runners share between threads must be safe to call from several threads
    at once. An exception that a sink raises is logged, and the run goes on.
    """

    @abc.abstractmethod
    def emit(self, event: TraceEvent) -> None:
        """Records an event.

        Args:
            event: The event.
        """


class InMemoryTraceSink(TraceSink):
    """A trace sink that keeps the events in memory, as for tests."""

    def __init__(self) -> None:
        """Initializes the sink with no events."""
        self._events: list[TraceEvent] = []
        self._lock = threading.Lock()

    @property
    def events(self) -> list[TraceEvent]:
        """A copy of the events so far, oldest first."""
        with self._lock:
            return list(self._events)

    def emit(self, event: TraceEvent) -> None:
        """Keeps an event."""
        with self._lock:
            self._events.append(event)

    def clear(self) -> None:
        """Forgets every event."""
        with self._lock:
            self._events.clear()


class JsonLinesTraceSink(TraceSink):
    """A trace sink that appends each event to a file as a line of JSON.

    `TraceEvent.model_validate_json` reads a line back.

    Attributes:
        path: The file, which the first event creates, folders included.
    """

    def __init__(self, path: str | os.PathLike[str]):
        """Initializes the sink.

        Args:
            path: The file to append to.
        """
        self.path = pathlib.Path(path)
        self._lock = threading.Lock()

    def emit(self, event: TraceEvent) -> None:
        """Appends an event to the file."""
        line = event.model_dump_json() + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)


class Tracer:
    """The trace events of one run, and the sinks that they go to.

    Runners and workflows make one per run; it fills in the fields that all
    of the run's events share.

    Attributes:
        trace_id: The ID of the trace.
        run_id: The ID of the run, which is also the ID of the run's span.
        parent_run_id: The ID of the run that started this one, or None.
        parent_span_id: The span of the parent run that started this one,
            such as its tool call's, or None.
        name: The name of the agent or workflow.
        tags: The run's tags.
        metadata: The run's metadata.
    """

    def __init__(
        self,
        sinks: Iterable[TraceSink],
        *,
        name: str,
        trace_id: str | None = None,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        parent_span_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ):
        """Initializes the tracer.

        Args:
            sinks: The sinks that get the events.
            name: The name of the agent or workflow.
            trace_id: The ID of the trace, or None for a new one.
            run_id: The ID of the run, or None for a new one.
            parent_run_id: The ID of the run that started this one, or None.
            parent_span_id: The span of the parent run that started this one,
                or None.
            tags: The run's tags.
            metadata: The run's metadata.
        """
        self._sinks = tuple(sinks)
        self.name = name
        self.trace_id = new_id() if trace_id is None else trace_id
        self.run_id = new_id() if run_id is None else run_id
        self.parent_run_id = parent_run_id
        self.parent_span_id = parent_span_id
        self.tags = list(tags)
        self.metadata = dict(metadata or {})

    def child(
        self,
        *,
        name: str,
        parent_span_id: str,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> Tracer:
        """Returns the tracer of a run that this run starts.

        Args:
            name: The name of the nested agent or workflow.
            parent_span_id: The span of this run that starts the nested run,
                such as a tool call's.
            tags: The nested run's tags.
            metadata: The nested run's metadata.

        Returns:
            A tracer with the same sinks and trace ID, a new run ID, and this
            run as its parent.
        """
        return Tracer(
            self._sinks,
            name=name,
            trace_id=self.trace_id,
            parent_run_id=self.run_id,
            parent_span_id=parent_span_id,
            tags=tags,
            metadata=metadata,
        )

    def emit(
        self,
        event_type: EventType,
        data: Mapping[str, Any] | None = None,
        *,
        span_id: str | None = None,
    ) -> None:
        """Emits an event to every sink.

        Args:
            event_type: What happened.
            data: Details of the event.
            span_id: The span of a model request, tool call or step, which
                belongs to the run's span, or None for an event about the
                whole run.
        """
        if not self._sinks:
            return
        if span_id is None:
            span_id, parent_span_id = self.run_id, self.parent_span_id
        else:
            parent_span_id = self.run_id
        event = TraceEvent(
            event_type=event_type,
            trace_id=self.trace_id,
            run_id=self.run_id,
            parent_run_id=self.parent_run_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            name=self.name,
            tags=self.tags,
            metadata=self.metadata,
            data=dict(data or {}),
        )
        for sink in self._sinks:
            try:
                sink.emit(event)
            except Exception:  # pylint: disable=broad-exception-caught
                # Tracing records a run; it must not stop it.
                _LOGGER.exception(
                    "Trace sink %r failed on a %s event.", sink, event_type
                )


def error_data(error: BaseException) -> dict[str, str]:
    """Returns the details of a failure event for an exception."""
    return {"error_type": type(error).__name__, "message": str(error)}
