"""Runs agents: their requests to the model and the tool calls in between.

A run sends the agent's instructions, the conversation so far, and its input
to the agent's model. While the model calls tools, the run validates each
call, asks the runner's policy about it, runs the calls that the policy
allows, and sends their results back. It ends when the model answers, when
it has made as many requests as the runner allows, or when the policy leaves
calls to the caller, and returns a `RunResult`.

Typical usage:

    runner = sdk.Runner()
    result = runner.run(assistant, "Is it warm in Paris?")
    print(result.final_output)

`arun` runs an agent without blocking the event loop:

    result = await runner.arun(assistant, "Is it warm in Paris?")

`stream` and `astream` yield the run's events as they happen, ending with
its result:

    for event in runner.stream(assistant, "Is it warm in Paris?"):
        ...

A run whose policy deferred tool calls ends with status "requires_input";
`resume` and `aresume` go on with the caller's decisions.
"""

from collections.abc import (
    AsyncGenerator,
    Generator,
    Iterable,
    Mapping,
    Sequence,
)
import contextlib
import dataclasses
from typing import Any, TypeAlias, assert_never

import genai
from genai.framework import chat
from genai.framework import converter
from genai.utilities import structured_output
from genai.utilities import tooling
import pydantic

from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.agents import policies
from gamecrafters.sdk.agents import results
from gamecrafters.sdk.agents import streaming
from gamecrafters.sdk.errors import errors
from gamecrafters.sdk.framework import messages as messages_lib
from gamecrafters.sdk.framework import parsers
from gamecrafters.sdk.observability import tracing
from gamecrafters.sdk.sessions import sessions
from gamecrafters.sdk.utilities import tools as tools_lib

DEFAULT_MAX_TURNS = 10
DEFAULT_MAX_DEPTH = 5

# The input of a run: the text of the user's message, or the messages to add to
# the conversation, in any form that `messages.to_message` takes.
RunInput: TypeAlias = str | Sequence[messages_lib.MessageLike]

# The decisions that `Runner.resume` takes, by tool call ID: True to run a
# call, False to deny it, or a decision that allows or denies it.
Decisions: TypeAlias = Mapping[str, bool | policies.ToolDecision]

# Request parameters that runs set, which model settings must not repeat.
_RUNNER_PARAMETERS = frozenset(
    {"messages", "max_turns", "model", "stream", "tools"}
)

_ANY_ADAPTER: pydantic.TypeAdapter[Any] = pydantic.TypeAdapter(Any)


@dataclasses.dataclass(frozen=True)
class _Request:
    """An effect: send a request, and send back its completion."""

    model: str
    messages: list[dict[str, Any]]
    tools: tooling.Tools | None
    response_format: structured_output.ResponseFormat | None
    settings: dict[str, Any]


@dataclasses.dataclass(frozen=True)
class _Decide:
    """An effect: ask the policy about a call, and send back its decision."""

    context: policies.ToolCallContext


@dataclasses.dataclass(frozen=True)
class _CallFunction:
    """An effect: run a function tool's call, and send back its result."""

    tools: tooling.Tools
    tool_call: chat.ChatCompletionMessageToolCall


@dataclasses.dataclass(frozen=True)
class _CallSchemaTool:
    """An effect: run a schema tool's call, and send back its result."""

    tool: tools_lib.SchemaTool
    arguments: dict[str, Any]


@dataclasses.dataclass(frozen=True)
class _CallAgent:
    """An effect: run an agent tool's call, and send back the nested result.

    Attributes:
        tool: The agent tool.
        task: The call's input, the nested run's user message.
        depth: The depth of the run that makes the call.
        tracer: The tracer of the run that makes the call.
        span_id: The span of the call, which the nested run belongs to.
    """

    tool: agents.AgentTool
    task: str
    depth: int
    tracer: tracing.Tracer
    span_id: str


@dataclasses.dataclass(frozen=True)
class _Save:
    """An effect: append messages to a session, and send back its revision."""

    session: sessions.BaseSession
    messages: list[messages_lib.Message]
    revision: int


@dataclasses.dataclass(frozen=True)
class _Notify:
    """An effect: hand a streaming caller an event, and send back None."""

    event: streaming.StreamEvent


_Effect: TypeAlias = (
    _Request
    | _Decide
    | _CallFunction
    | _CallSchemaTool
    | _CallAgent
    | _Save
    | _Notify
)
# A run's loop: it yields effects, takes back their results, and returns the
# run's result.
_Loop: TypeAlias = Generator[_Effect, Any, results.RunResult]


@dataclasses.dataclass(frozen=True)
class _Call:
    """A tool call whose arguments are valid for its tool.

    Attributes:
        tool_call: The call, as the model made it.
        arguments: The arguments, by parameter name: validated for a Python
            function or an agent, and as the model gave them for a schema
            tool, which validates them itself.
        agent_tool: The agent tool that the call names, or None.
        schema_tool: The schema tool that the call names, or None.
        metadata: What the tool's metadata says about it.
    """

    tool_call: chat.ChatCompletionMessageToolCall
    arguments: dict[str, Any]
    agent_tool: agents.AgentTool | None
    schema_tool: tools_lib.SchemaTool | None
    metadata: tools_lib.ToolMetadata

    @property
    def id(self) -> str:
        """The ID of the call."""
        return self.tool_call.id

    @property
    def name(self) -> str:
        """The name of the tool."""
        return self.tool_call.function.name


class _Toolbox:
    """An agent's tools: their definitions, and how to run their calls.

    Attributes:
        tools: The genai `Tools` that describe the tools, agent tools and
            schema tools included, and run the function tools' calls.
    """

    def __init__(self, agent: agents.Agent):
        """Describes an agent's tools.

        Raises:
            TypeError: A tool cannot be described to the model.
            ValueError: Two tools have the same name.
        """
        described: list[tooling.Tool] = []
        self._agent_tools: dict[str, agents.AgentTool] = {}
        self._schema_tools: dict[str, tools_lib.SchemaTool] = {}
        self._metadata: dict[str, tools_lib.ToolMetadata] = {}
        for tool in agent.tools:
            if isinstance(tool, agents.AgentTool):
                described.append(tool.function_tool())
                self._agent_tools[tool.name] = tool
                self._metadata[tool.name] = tool.metadata
            elif isinstance(tool, tools_lib.SchemaTool):
                described.append(tool.definition())
                self._schema_tools[tool.name] = tool
                self._metadata[tool.name] = tool.metadata
            else:
                described.append(tool)
                name = _function_name(tool)
                if name is not None:
                    self._metadata[name] = tools_lib.get_tool_metadata(tool)
        self.tools = tooling.Tools(described)
        self._has_tools = bool(described)

    def request_tools(self) -> tooling.Tools | None:
        """Returns the tools to send with a request, or None for no tools."""
        return self.tools if self._has_tools else None

    def prepare(self, tool_call: chat.ChatCompletionMessageToolCall) -> _Call:
        """Validates a call's arguments for its tool.

        Raises:
            ValueError: The call names no Python function, agent or schema
                tool of the tools, or its arguments are not valid for it,
                which for a schema tool means not a JSON object.
        """
        schema_tool = self._schema_tools.get(tool_call.function.name)
        if schema_tool is not None:
            return _Call(
                tool_call=tool_call,
                arguments=_schema_arguments(schema_tool, tool_call),
                agent_tool=None,
                schema_tool=schema_tool,
                metadata=schema_tool.metadata,
            )
        # genai 0.0.3 validates a call only on the way to running it, and
        # its private _prepare is that validation alone.
        prepared = self.tools._prepare(  # pylint: disable=protected-access
            tool_call
        )
        return _Call(
            tool_call=tool_call,
            arguments=prepared.arguments,
            agent_tool=self._agent_tools.get(prepared.name),
            schema_tool=None,
            metadata=self._metadata.get(
                prepared.name, tools_lib.ToolMetadata()
            ),
        )


class _Run:
    """One run of an agent: its state, and the loop that advances it.

    The loop is a generator that yields effects (requests, policy questions,
    tool calls, nested runs, session writes and stream events) for a driver
    to carry out, and takes back their results. The sync, async and
    streaming drivers of `Runner` share it.

    Attributes:
        agent: The agent that runs.
        tracer: The run's tracer.
        depth: How many agent tools' nested runs this run is below a run
            that a caller started.
    """

    def __init__(
        self,
        agent: agents.Agent,
        *,
        max_turns: int,
        tracer: tracing.Tracer,
        conversation: list[messages_lib.Message],
        unsaved_start: int,
        session: sessions.BaseSession | None,
        session_revision: int,
        input_messages: Sequence[messages_lib.Message] = (),
        depth: int = 0,
        new_messages: Sequence[messages_lib.Message] = (),
        responses: Sequence[chat.ChatCompletion] = (),
        steps: Sequence[results.RunStep] = (),
        usage: chat.CompletionUsage | None = None,
        decisions: Mapping[str, policies.ToolDecision] | None = None,
    ):
        """Initializes the run.

        Args:
            agent: The agent that runs.
            max_turns: The most requests that the run makes.
            tracer: The run's tracer.
            conversation: The conversation so far: the session's history,
                the input, and the messages of the run before it resumed.
            unsaved_start: Where the messages that the session lacks start
                in the conversation.
            session: The session to write to when the run ends, or None.
            session_revision: The session's revision that the run read.
            input_messages: The run's input, for its trace.
            depth: How many nested runs this run is below a caller's run.
            new_messages: The messages that the run added before it resumed.
            responses: The responses of the run before it resumed.
            steps: The steps of the run before it resumed.
            usage: The usage of the run before it resumed.
            decisions: The caller's decisions on the pending calls of a run
                that resumes, or None for a run that starts.

        Raises:
            TypeError: The agent's model settings repeat a parameter that
                runs set, or a tool cannot be described to the model.
            ValueError: Two of the agent's tools have the same name.
        """
        _check_settings(agent)
        self.agent = agent
        self.tracer = tracer
        self.depth = depth
        self._toolbox = _Toolbox(agent)
        self._max_turns = max_turns
        self._conversation = conversation
        self._unsaved_start = unsaved_start
        self._session = session
        self._session_revision = session_revision
        self._input_messages = list(input_messages)
        self._new_messages = list(new_messages)
        self._responses = list(responses)
        self._steps = list(steps)
        self._usage = usage
        self._decisions = decisions
        self._pending: list[results.PendingToolCall] = []

    def loop(self) -> _Loop:
        """Runs until the run ends, yielding effects for a driver.

        Returns:
            The result of the run.
        """
        if self._decisions is None:
            self.tracer.emit("run.started", self._start_data())
        else:
            self.tracer.emit("run.resumed", {"model": self.agent.model})
        try:
            if self._decisions is not None:
                yield from self._answer_pending(self._decisions)
            while True:
                message = yield from self._request()
                if message is None or not message.tool_calls:
                    return (yield from self._finish("completed"))
                if len(self._responses) >= self._max_turns:
                    return (yield from self._finish("max_turns_exceeded"))
                calls = [
                    self._toolbox.prepare(tool_call)
                    for tool_call in message.tool_calls
                ]
                for call in calls:
                    yield _Notify(
                        streaming.ToolCallEvent(tool_call=call.tool_call)
                    )
                decisions = []
                for call in calls:
                    decision = yield _Decide(self._context(call))
                    decisions.append(self._check_decision(call, decision))
                for call, decision in zip(calls, decisions, strict=True):
                    if decision.action == "defer":
                        self._pending.append(_pending(call, decision))
                    else:
                        yield from self._answer(call, decision)
                if self._pending:
                    return (yield from self._finish("requires_input"))
        except BaseException as e:
            self.tracer.emit("run.failed", tracing.error_data(e))
            raise

    def _request(
        self,
    ) -> Generator[_Effect, Any, messages_lib.AssistantMessage | None]:
        """Sends the next request and adds the model's message.

        Returns:
            The model's message, or None for a response without choices.
        """
        settings = dict(self.agent.model_settings)
        # A text agent may still set a response format in its settings.
        response_format = settings.pop("response_format", None)
        request = _Request(
            model=self.agent.model,
            messages=self._request_messages(),
            tools=self._toolbox.request_tools(),
            response_format=self.agent.output_type or response_format,
            settings=settings,
        )
        span_id = tracing.new_id()
        self.tracer.emit(
            "model.send",
            {
                "model": request.model,
                "turn": len(self._responses) + 1,
                "message_count": len(request.messages),
            },
            span_id=span_id,
        )
        started_at = tracing.now()
        try:
            response = yield request
        except BaseException as e:
            self.tracer.emit(
                "model.error", tracing.error_data(e), span_id=span_id
            )
            raise
        self._responses.append(response)
        self._steps.append(
            results.ModelResponseStep(
                started_at=started_at,
                ended_at=tracing.now(),
                response_id=response.id,
            )
        )
        self._usage = _add_usage(self._usage, response.usage)
        message = None
        if response.choices:
            converted = messages_lib.to_message(response.choices[0].message)
            self._add(converted)
            if isinstance(converted, messages_lib.AssistantMessage):
                message = converted
        self.tracer.emit(
            "model.response",
            _response_data(response, message),
            span_id=span_id,
        )
        return message

    def _request_messages(self) -> list[dict[str, Any]]:
        """Returns the messages of the next request, as OpenAI dicts.

        The agent's instructions come first as a system message, unless it
        has none, then the conversation.
        """
        conversation: list[messages_lib.Message] = list(self._conversation)
        if self.agent.instructions:
            conversation.insert(
                0, messages_lib.SystemMessage(content=self.agent.instructions)
            )
        return [
            message.model_dump(exclude_none=True) for message in conversation
        ]

    def _context(self, call: _Call) -> policies.ToolCallContext:
        """Returns what the policy knows about a call."""
        return policies.ToolCallContext(
            agent=self.agent,
            tool_call_id=call.id,
            tool_name=call.name,
            arguments=dict(call.arguments),
            tool_metadata=call.metadata,
            messages=[
                messages_lib.to_message(message)
                for message in self._conversation
            ],
            run_id=self.tracer.run_id,
            trace_id=self.tracer.trace_id,
            parent_run_id=self.tracer.parent_run_id,
            tags=self.tracer.tags,
            metadata=self.tracer.metadata,
        )

    def _check_decision(
        self, call: _Call, decision: object
    ) -> policies.ToolDecision:
        """Traces a policy's decision on a call and returns it.

        Raises:
            TypeError: The policy returned something other than a decision.
        """
        if not isinstance(decision, policies.ToolDecision):
            raise TypeError(
                "A tool policy must return a ToolDecision, got"
                f" {decision!r} for tool {call.name!r}."
            )
        event_type: tracing.EventType
        match decision.action:
            case "allow":
                event_type = "tool.allowed"
            case "deny":
                event_type = "tool.denied"
            case "defer":
                event_type = "tool.deferred"
            case _:
                assert_never(decision.action)
        self.tracer.emit(
            event_type,
            {
                "tool_call_id": call.id,
                "name": call.name,
                "arguments": tracing.preview(call.arguments),
                "reason": decision.reason,
            },
        )
        return decision

    def _answer_pending(
        self, decisions: Mapping[str, policies.ToolDecision]
    ) -> Generator[_Effect, Any, None]:
        """Answers the calls that the run deferred, as the caller decided."""
        message = self._last_model_message()
        tool_calls = [] if message is None else message.tool_calls or []
        for tool_call in tool_calls:
            decision = decisions.get(tool_call.id)
            if decision is not None:
                call = self._toolbox.prepare(tool_call)
                yield from self._answer(
                    call, self._check_decision(call, decision)
                )

    def _answer(
        self, call: _Call, decision: policies.ToolDecision
    ) -> Generator[_Effect, Any, None]:
        """Answers a call: runs it, or denies it as the decision says."""
        if decision.action == "deny":
            denied_at = tracing.now()
            message = self._add_result(call, _denial(decision.reason))
            self._steps.append(
                results.ToolCallStep(
                    started_at=denied_at,
                    ended_at=denied_at,
                    tool_call_id=call.id,
                    name=call.name,
                    outcome="denied",
                )
            )
            yield _Notify(streaming.ToolResultEvent(message=message))
            return
        span_id = tracing.new_id()
        self.tracer.emit(
            "tool.started",
            {
                "tool_call_id": call.id,
                "name": call.name,
                "arguments": tracing.preview(call.arguments),
            },
            span_id=span_id,
        )
        started_at = tracing.now()
        nested_run_id = None
        try:
            if call.schema_tool is not None:
                content = yield _CallSchemaTool(
                    call.schema_tool, dict(call.arguments)
                )
            elif call.agent_tool is None:
                content = yield _CallFunction(
                    self._toolbox.tools, call.tool_call
                )
            else:
                nested = yield _CallAgent(
                    tool=call.agent_tool,
                    task=call.arguments[agents.AGENT_TOOL_PARAMETER],
                    depth=self.depth,
                    tracer=self.tracer,
                    span_id=span_id,
                )
                nested_run_id = nested.run_id
                self._usage = _add_usage(self._usage, nested.usage)
                content = _nested_content(call.agent_tool, nested)
        except BaseException as e:
            self.tracer.emit(
                "tool.failed",
                {"tool_call_id": call.id, "name": call.name}
                | tracing.error_data(e),
                span_id=span_id,
            )
            raise
        message = self._add_result(call, content)
        self._steps.append(
            results.ToolCallStep(
                started_at=started_at,
                ended_at=tracing.now(),
                tool_call_id=call.id,
                name=call.name,
                outcome="completed",
                run_id=nested_run_id,
            )
        )
        completed: dict[str, Any] = {
            "tool_call_id": call.id,
            "name": call.name,
            "result": tracing.preview(content),
        }
        if nested_run_id is not None:
            completed["run_id"] = nested_run_id
        self.tracer.emit("tool.completed", completed, span_id=span_id)
        yield _Notify(streaming.ToolResultEvent(message=message))

    def _finish(
        self, status: results.RunStatus
    ) -> Generator[_Effect, Any, results.RunResult]:
        """Writes the run's messages to its session and returns its result.

        Raises:
            pydantic.ValidationError: The agent has an `output_type`, and the
                model's answer does not match it.
            errors.SessionConflictError: The session changed since the run
                read it.
        """
        final_output = self._final_output(status)
        session_revision = None
        if self._session is not None:
            session_revision = yield _Save(
                self._session,
                self._conversation[
                    self._unsaved_start : self._saved_end(status)
                ],
                self._session_revision,
            )
        result = results.RunResult(
            agent=self.agent,
            run_id=self.tracer.run_id,
            trace_id=self.tracer.trace_id,
            parent_run_id=self.tracer.parent_run_id,
            status=status,
            final_output=final_output,
            messages=list(self._conversation),
            new_messages=list(self._new_messages),
            responses=list(self._responses),
            steps=list(self._steps),
            usage=self._usage,
            pending_tool_calls=list(self._pending),
            session_revision=session_revision,
            tags=self.tracer.tags,
            metadata=self.tracer.metadata,
        )
        if status == "requires_input":
            self.tracer.emit(
                "run.paused",
                {
                    "status": status,
                    "pending_tool_calls": [
                        call.tool_call_id for call in self._pending
                    ],
                },
            )
        else:
            self.tracer.emit(
                "run.completed",
                {
                    "status": status,
                    "final_output": tracing.preview(final_output),
                    "usage": (
                        None
                        if self._usage is None
                        else self._usage.model_dump(exclude_none=True)
                    ),
                },
            )
        return result

    def _final_output(self, status: results.RunStatus) -> Any:
        """Returns the run's final output.

        Raises:
            pydantic.ValidationError: The agent has an `output_type`, and the
                model's answer does not match it.
        """
        message = self._last_model_message()
        if self.agent.output_type is None:
            return None if message is None else message.content
        if status != "completed":
            return None
        return parsers.PydanticOutputParser(self.agent.output_type).parse(
            messages_lib.AssistantMessage() if message is None else message
        )

    def _saved_end(self, status: results.RunStatus) -> int:
        """Returns where the messages that the session gets end.

        A run that did not complete leaves out the model's last message,
        whose tool calls have no results yet, and the results of its other
        calls: providers refuse tool calls without results.
        """
        if status == "completed":
            return len(self._conversation)
        for index in range(len(self._conversation) - 1, -1, -1):
            if isinstance(
                self._conversation[index], messages_lib.AssistantMessage
            ):
                return max(index, self._unsaved_start)
        return self._unsaved_start

    def _last_model_message(self) -> messages_lib.AssistantMessage | None:
        """Returns the model's last message in the run, or None."""
        for message in reversed(self._new_messages):
            if isinstance(message, messages_lib.AssistantMessage):
                return message
        return None

    def _add(self, message: messages_lib.Message) -> None:
        """Adds a message that the run produced to the conversation."""
        self._conversation.append(message)
        self._new_messages.append(message)

    def _add_result(
        self, call: _Call, content: str
    ) -> messages_lib.ToolMessage:
        """Adds the tool message that answers a call, and returns it."""
        message = messages_lib.ToolMessage(
            content=content, tool_call_id=call.id, name=call.name
        )
        self._add(message)
        return message

    def _start_data(self) -> dict[str, Any]:
        """Returns the details of the run's `run.started` event."""
        return {
            "model": self.agent.model,
            "input": tracing.preview(
                [
                    message.model_dump(exclude_none=True)
                    for message in self._input_messages
                ]
            ),
            "max_turns": self._max_turns,
            "depth": self.depth,
        }


class Runner:
    """An agent runner, which sends the agents' requests through a client.

    The runner keeps no conversation, so it can run any agent in any session,
    and it is as safe to share between threads as its client, policy and
    trace sinks.

    Attributes:
        client: The client that sends the requests.
        max_turns: The most requests that a run makes.
        policy: The policy that decides about each tool call, in every run
            and in the nested runs of agent tools.
        trace_sinks: The sinks that get the trace events of every run.
        max_depth: The most levels of agent tools' nested runs below a run
            that a caller starts.
    """

    def __init__(
        self,
        client: genai.Client | None = None,
        *,
        max_turns: int = DEFAULT_MAX_TURNS,
        policy: policies.ToolPolicy | None = None,
        trace_sinks: Iterable[tracing.TraceSink] = (),
        max_depth: int = DEFAULT_MAX_DEPTH,
    ):
        """Initializes the runner.

        Args:
            client: The client that sends the requests. Without one, the
                runner makes a `genai.Client`, which reads each provider's base
                URL and API key from the environment.
            max_turns: The most requests that a run makes.
            policy: The policy that decides about each tool call. Without
                one, every call runs.
            trace_sinks: The sinks that get the trace events of every run.
            max_depth: The most levels of agent tools' nested runs below a
                run that a caller starts.

        Raises:
            ValueError: `max_turns` is less than 1, or `max_depth` is
                negative.
        """
        if max_turns < 1:
            raise ValueError(f"max_turns must be at least 1, got {max_turns}.")
        if max_depth < 0:
            raise ValueError(f"max_depth must be at least 0, got {max_depth}.")
        self.client = genai.Client() if client is None else client
        self.max_turns = max_turns
        self.policy = policies.AllowAll() if policy is None else policy
        self.trace_sinks = tuple(trace_sinks)
        self.max_depth = max_depth

    def run(
        self,
        agent: agents.Agent,
        input: RunInput,  # pylint: disable=redefined-builtin
        *,
        session: sessions.BaseSession | None = None,
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> results.RunResult:
        """Runs an agent on an input until the model answers.

        Args:
            agent: The agent to run.
            input: The text of the user's message, or the messages to add to
                the conversation, in any form that `messages.to_message`
                takes: message models, genai messages, or dicts in the OpenAI
                format.
            session: The conversation to continue. Once the run ends, the
                session gets the input and the run's new messages, except,
                unless the run completed, the model's last message, whose tool
                calls have no results, and the results of its other calls. A
                run that raises leaves the session as it was.
            trace_id: The ID of the trace, to link the run to the work that
                starts it, or None for a new trace.
            parent_run_id: The ID of the run or workflow that starts this
                run, whose span the run's span belongs to, or None.
            tags: Tags for the run's trace events, after the agent's own.
            metadata: Metadata for the run's trace events, over the agent's
                own.

        Returns:
            The result of the run.

        Raises:
            ValueError: A message of the input is not a valid message, as a
                `pydantic.ValidationError`; the agent's model is not a valid
                model of a supported provider; or the model called a tool
                that is not one of the agent's Python functions, agents or
                schema tools, or with arguments that are not valid for it. An
                exception that a tool raises propagates too.
            pydantic.ValidationError: The agent has an `output_type`, and the
                model's answer does not match it.
            TypeError: A tool cannot be described to the model, or the
                agent's `model_settings` repeat a parameter that runs set:
                `model`, `messages`, `tools`, `max_turns`, `stream`, or, with
                an `output_type`, `response_format`.
            errors.SessionConflictError: The session changed during the run.
            errors.MaxDepthExceededError: Agent tools nested runs deeper than
                `max_depth`.
            ImportError: The provider's SDK is not installed.
            genai.GenAIError: The provider failed to answer a request.
        """
        input_messages = _input_messages(input)
        history = None if session is None else session.read()
        run = self._start(
            agent,
            input_messages,
            session,
            history,
            trace_id=trace_id,
            parent_run_id=parent_run_id,
            tags=tags,
            metadata=metadata,
        )
        return self._drive(run.loop())

    async def arun(
        self,
        agent: agents.Agent,
        input: RunInput,  # pylint: disable=redefined-builtin
        *,
        session: sessions.BaseSession | None = None,
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> results.RunResult:
        """Runs an agent on an input without blocking the event loop.

        Takes the same arguments, and raises the same errors, as `run`. It
        awaits async tools and policies, and runs sync tools in worker
        threads.

        Returns:
            The result of the run.
        """
        input_messages = _input_messages(input)
        history = None if session is None else await session.aread()
        run = self._start(
            agent,
            input_messages,
            session,
            history,
            trace_id=trace_id,
            parent_run_id=parent_run_id,
            tags=tags,
            metadata=metadata,
        )
        return await self._adrive(run.loop())

    def stream(
        self,
        agent: agents.Agent,
        input: RunInput,  # pylint: disable=redefined-builtin
        *,
        session: sessions.BaseSession | None = None,
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> Generator[streaming.StreamEvent]:
        """Runs an agent on an input, streaming each request's response.

        Takes the same arguments, and raises the same errors, as `run`, but
        only once iteration starts. Closing the iterator early stops the run
        before its next request or tool call, and leaves the session as it
        was. Nested runs of agent tools do not stream.

        Some providers report a streamed response's usage only when asked,
        such as OpenAI's through `stream_options={"include_usage": True}` in
        the agent's `model_settings`.

        Yields:
            The run's events, ending with a `streaming.RunResultEvent`.
        """
        input_messages = _input_messages(input)
        history = None if session is None else session.read()
        run = self._start(
            agent,
            input_messages,
            session,
            history,
            trace_id=trace_id,
            parent_run_id=parent_run_id,
            tags=tags,
            metadata=metadata,
        )
        yield from self._drive_stream(run.loop())

    async def astream(
        self,
        agent: agents.Agent,
        input: RunInput,  # pylint: disable=redefined-builtin
        *,
        session: sessions.BaseSession | None = None,
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> AsyncGenerator[streaming.StreamEvent]:
        """Runs an agent on an input, streaming, without blocking.

        Works like `stream`, as `arun` works like `run`. Closing the
        iterator early, with `aclose()`, stops the run before its next
        request or tool call.

        Yields:
            The run's events, ending with a `streaming.RunResultEvent`.
        """
        input_messages = _input_messages(input)
        history = None if session is None else await session.aread()
        run = self._start(
            agent,
            input_messages,
            session,
            history,
            trace_id=trace_id,
            parent_run_id=parent_run_id,
            tags=tags,
            metadata=metadata,
        )
        async with contextlib.aclosing(
            self._adrive_stream(run.loop())
        ) as events:
            async for event in events:
                yield event

    def resume(
        self,
        agent: agents.Agent,
        result: results.RunResult,
        decisions: Decisions,
        *,
        session: sessions.BaseSession | None = None,
    ) -> results.RunResult:
        """Goes on with a run that ended with status "requires_input".

        The run answers its pending tool calls as the caller decided, then
        goes on as any run does, under the same run and trace IDs, with this
        runner's policy for later calls. The result can come from JSON, as
        from another process.

        Args:
            agent: The agent that ran, which the result does not keep in
                JSON.
            result: The result of the run.
            decisions: A decision for each pending call, by its ID: True to
                run the call, False to deny it, or a `ToolDecision` that
                allows or denies it.
            session: The session that the run continued, if it had one, to
                write the rest of the run to.

        Returns:
            The result of the whole run.

        Raises:
            ValueError: The run does not require input; the decisions miss a
                pending call, name another call, or defer one; or the run had
                no session and one was given. The errors of `run` apply too.
            errors.SessionConflictError: The session changed since the run
                wrote to it.
        """
        history = None if session is None else session.read()
        run = self._resume(agent, result, decisions, session, history)
        return self._drive(run.loop())

    async def aresume(
        self,
        agent: agents.Agent,
        result: results.RunResult,
        decisions: Decisions,
        *,
        session: sessions.BaseSession | None = None,
    ) -> results.RunResult:
        """Goes on with a run that requires input, without blocking.

        Takes the same arguments, and raises the same errors, as `resume`.

        Returns:
            The result of the whole run.
        """
        history = None if session is None else await session.aread()
        run = self._resume(agent, result, decisions, session, history)
        return await self._adrive(run.loop())

    def _start(
        self,
        agent: agents.Agent,
        input_messages: list[messages_lib.Message],
        session: sessions.BaseSession | None,
        history: sessions.History | None,
        *,
        trace_id: str | None,
        parent_run_id: str | None,
        tags: Iterable[str],
        metadata: Mapping[str, Any] | None,
    ) -> _Run:
        """Returns a run that starts."""
        earlier = [] if history is None else history.messages
        return _Run(
            agent,
            max_turns=self.max_turns,
            tracer=tracing.Tracer(
                self.trace_sinks,
                name=agent.name,
                trace_id=trace_id,
                parent_run_id=parent_run_id,
                parent_span_id=parent_run_id,
                tags=_merge_tags(agent.tags, tags),
                metadata={**agent.metadata, **(metadata or {})},
            ),
            conversation=[*earlier, *input_messages],
            unsaved_start=len(earlier),
            session=session,
            session_revision=0 if history is None else history.revision,
            input_messages=input_messages,
        )

    def _resume(
        self,
        agent: agents.Agent,
        result: results.RunResult,
        decisions: Decisions,
        session: sessions.BaseSession | None,
        history: sessions.History | None,
    ) -> _Run:
        """Returns a run that resumes.

        Raises:
            ValueError: See `resume`.
            errors.SessionConflictError: The session changed since the run
                wrote to it.
        """
        if result.status != "requires_input":
            raise ValueError(
                "Only a run with status 'requires_input' can resume; this"
                f" run ended with status {result.status!r}."
            )
        checked = _check_decisions(result, decisions)
        unsaved_start = len(result.messages)
        revision = 0
        if session is not None and history is not None:
            if result.session_revision is None:
                raise ValueError(
                    "The run had no session, so it cannot resume with one."
                )
            if history.revision != result.session_revision:
                raise errors.SessionConflictError(
                    result.session_revision, history.revision
                )
            unsaved_start = len(history.messages)
            revision = history.revision
        return _Run(
            agent,
            max_turns=self.max_turns,
            tracer=tracing.Tracer(
                self.trace_sinks,
                name=agent.name,
                trace_id=result.trace_id,
                run_id=result.run_id,
                parent_run_id=result.parent_run_id,
                parent_span_id=result.parent_run_id,
                tags=result.tags,
                metadata=result.metadata,
            ),
            conversation=list(result.messages),
            unsaved_start=unsaved_start,
            session=session,
            session_revision=revision,
            new_messages=result.new_messages,
            responses=result.responses,
            steps=result.steps,
            usage=result.usage,
            decisions=checked,
        )

    def _nested(self, effect: _CallAgent) -> _Run:
        """Returns the nested run of an agent tool's call.

        Raises:
            errors.MaxDepthExceededError: The nested run would be deeper than
                `max_depth`.
        """
        depth = effect.depth + 1
        if depth > self.max_depth:
            raise errors.MaxDepthExceededError(
                f"Agent tool {effect.tool.name!r} would nest a run {depth}"
                f" levels deep; the runner allows {self.max_depth}."
            )
        nested_agent = effect.tool.agent
        task = messages_lib.UserMessage(content=effect.task)
        return _Run(
            nested_agent,
            max_turns=self.max_turns,
            tracer=effect.tracer.child(
                name=nested_agent.name,
                parent_span_id=effect.span_id,
                tags=nested_agent.tags,
                metadata=nested_agent.metadata,
            ),
            conversation=[task],
            unsaved_start=0,
            session=None,
            session_revision=0,
            input_messages=[task],
            depth=depth,
        )

    def _perform(self, effect: _Effect) -> Any:
        """Carries out an effect in a sync run and returns its result."""
        match effect:
            case _Request():
                return self.client.chat.completions.create(
                    model=effect.model,
                    messages=effect.messages,
                    tools=effect.tools,
                    response_format=effect.response_format,
                    **effect.settings,
                )
            case _Decide():
                return self.policy.evaluate(effect.context)
            case _CallFunction():
                return effect.tools.execute_tool([effect.tool_call])[0][
                    "content"
                ]
            case _CallSchemaTool():
                return _tool_content(effect.tool.call(effect.arguments))
            case _CallAgent():
                return self._drive(self._nested(effect).loop())
            case _Save():
                return effect.session.append(
                    effect.messages, revision=effect.revision
                )
            case _Notify():
                return None
            case _:
                assert_never(effect)

    async def _aperform(self, effect: _Effect) -> Any:
        """Carries out an effect in an async run and returns its result."""
        match effect:
            case _Request():
                return await self.client.chat.completions.acreate(
                    model=effect.model,
                    messages=effect.messages,
                    tools=effect.tools,
                    response_format=effect.response_format,
                    **effect.settings,
                )
            case _Decide():
                return await self.policy.aevaluate(effect.context)
            case _CallFunction():
                tool_messages = await effect.tools.aexecute_tool(
                    [effect.tool_call]
                )
                return tool_messages[0]["content"]
            case _CallSchemaTool():
                return _tool_content(await effect.tool.acall(effect.arguments))
            case _CallAgent():
                return await self._adrive(self._nested(effect).loop())
            case _Save():
                return await effect.session.aappend(
                    effect.messages, revision=effect.revision
                )
            case _Notify():
                return None
            case _:
                assert_never(effect)

    def _drive(self, loop: _Loop) -> results.RunResult:
        """Drives a run's loop in a sync run.

        An exception that an effect raises goes into the loop, which records
        it and raises it again.
        """
        value: Any = None
        error: BaseException | None = None
        while True:
            try:
                effect = (
                    loop.send(value) if error is None else loop.throw(error)
                )
            except StopIteration as stop:
                result: results.RunResult = stop.value
                return result
            value, error = None, None
            try:
                value = self._perform(effect)
            except BaseException as e:  # pylint: disable=broad-exception-caught
                error = e

    async def _adrive(self, loop: _Loop) -> results.RunResult:
        """Drives a run's loop in an async run; see `_drive`."""
        value: Any = None
        error: BaseException | None = None
        while True:
            try:
                effect = (
                    loop.send(value) if error is None else loop.throw(error)
                )
            except StopIteration as stop:
                result: results.RunResult = stop.value
                return result
            value, error = None, None
            try:
                value = await self._aperform(effect)
            except BaseException as e:  # pylint: disable=broad-exception-caught
                error = e

    def _drive_stream(self, loop: _Loop) -> Generator[streaming.StreamEvent]:
        """Drives a run's loop in a streaming run, yielding its events.

        Each request streams its response, whose text the driver yields as
        it arrives. When the caller closes the iterator, the exception that
        closes it goes into the loop, which ends.
        """
        try:
            value: Any = None
            error: BaseException | None = None
            while True:
                try:
                    effect = (
                        loop.send(value) if error is None else loop.throw(error)
                    )
                except StopIteration as stop:
                    yield streaming.RunResultEvent(result=stop.value)
                    return
                value, error = None, None
                try:
                    if isinstance(effect, _Request):
                        chunks: list[chat.ChatCompletionChunk] = []
                        chunk_stream = self.client.chat.completions.create(
                            model=effect.model,
                            messages=effect.messages,
                            stream=True,
                            tools=effect.tools,
                            response_format=effect.response_format,
                            **effect.settings,
                        )
                        try:
                            for chunk in chunk_stream:
                                chunks.append(chunk)
                                yield from streaming.delta_events(chunk)
                        finally:
                            close = getattr(chunk_stream, "close", None)
                            if callable(close):
                                close()
                        value = streaming.join_chunks(chunks)
                    elif isinstance(effect, _Notify):
                        yield effect.event
                    else:
                        value = self._perform(effect)
                # pylint: disable-next=broad-exception-caught
                except BaseException as e:
                    error = e
        finally:
            loop.close()

    async def _adrive_stream(
        self, loop: _Loop
    ) -> AsyncGenerator[streaming.StreamEvent]:
        """Drives a run's loop in an async streaming run.

        See `_drive_stream`.
        """
        try:
            value: Any = None
            error: BaseException | None = None
            while True:
                try:
                    effect = (
                        loop.send(value) if error is None else loop.throw(error)
                    )
                except StopIteration as stop:
                    yield streaming.RunResultEvent(result=stop.value)
                    return
                value, error = None, None
                try:
                    if isinstance(effect, _Request):
                        chunks: list[chat.ChatCompletionChunk] = []
                        chunk_stream = (
                            await self.client.chat.completions.acreate(
                                model=effect.model,
                                messages=effect.messages,
                                stream=True,
                                tools=effect.tools,
                                response_format=effect.response_format,
                                **effect.settings,
                            )
                        )
                        try:
                            async for chunk in chunk_stream:
                                chunks.append(chunk)
                                for event in streaming.delta_events(chunk):
                                    yield event
                        finally:
                            aclose = getattr(chunk_stream, "aclose", None)
                            if callable(aclose):
                                await aclose()
                        value = streaming.join_chunks(chunks)
                    elif isinstance(effect, _Notify):
                        yield effect.event
                    else:
                        value = await self._aperform(effect)
                # pylint: disable-next=broad-exception-caught
                except BaseException as e:
                    error = e
        finally:
            loop.close()


def _input_messages(run_input: RunInput) -> list[messages_lib.Message]:
    """Returns the input of a run as new message models."""
    if isinstance(run_input, str):
        return [messages_lib.UserMessage(content=run_input)]
    return [messages_lib.to_message(message) for message in run_input]


def _check_settings(agent: agents.Agent) -> None:
    """Raises TypeError if an agent's model settings conflict with runs."""
    repeated = sorted(_RUNNER_PARAMETERS.intersection(agent.model_settings))
    if repeated:
        raise TypeError(
            f"The model_settings of agent {agent.name!r} set"
            f" {', '.join(repeated)}, which runs set themselves."
        )
    if agent.output_type is not None and "response_format" in (
        agent.model_settings
    ):
        raise TypeError(
            f"Agent {agent.name!r} sets both output_type and"
            " model_settings['response_format']; set one of them."
        )


def _function_name(tool: tooling.Tool) -> str | None:
    """Returns the name that genai gives a Python function tool, or None."""
    if isinstance(tool, tooling.FunctionTool):
        return tool.name
    if isinstance(tool, Mapping):
        return None
    name = getattr(tool, "__name__", None)
    return name if isinstance(name, str) else None


def _schema_arguments(
    tool: tools_lib.SchemaTool,
    tool_call: chat.ChatCompletionMessageToolCall,
) -> dict[str, Any]:
    """Returns the arguments of a schema tool's call.

    Raises:
        ValueError: The arguments are not a JSON object.
    """
    try:
        return converter.parse_arguments(tool_call.function.arguments)
    except ValueError as e:
        raise ValueError(
            f"Invalid arguments for tool {tool.name!r}: {e}"
        ) from e


def _tool_content(result: Any) -> str:
    """Returns a tool's result as the content of its tool message.

    A string is the content as is; any other result is encoded as JSON, with
    the string form of what JSON cannot encode, as genai does for functions.
    """
    if isinstance(result, str):
        return result
    return _ANY_ADAPTER.dump_json(result, fallback=str).decode()


def _merge_tags(*groups: Iterable[str]) -> list[str]:
    """Returns the tags of several groups, in order, each once."""
    return list(dict.fromkeys(tag for group in groups for tag in group))


def _pending(
    call: _Call, decision: policies.ToolDecision
) -> results.PendingToolCall:
    """Returns a deferred call as it waits in a result."""
    return results.PendingToolCall(
        tool_call_id=call.id,
        name=call.name,
        arguments=_ANY_ADAPTER.dump_python(
            call.arguments, mode="json", fallback=str
        ),
        reason=decision.reason,
    )


def _check_decisions(
    result: results.RunResult, decisions: Decisions
) -> dict[str, policies.ToolDecision]:
    """Returns the caller's decisions on a result's pending calls.

    Raises:
        ValueError: The decisions miss a pending call, name another call, or
            defer one.
    """
    pending_ids = [call.tool_call_id for call in result.pending_tool_calls]
    unknown = sorted(set(decisions).difference(pending_ids))
    if unknown:
        raise ValueError(
            f"No pending tool call has the IDs {unknown}; the pending calls"
            f" are {pending_ids}."
        )
    missing = [call_id for call_id in pending_ids if call_id not in decisions]
    if missing:
        raise ValueError(f"No decision for the pending tool calls {missing}.")
    checked = {}
    for call_id in pending_ids:
        decision = decisions[call_id]
        if isinstance(decision, bool):
            decision = (
                policies.ToolDecision.allow("Approved.")
                if decision
                else policies.ToolDecision.deny("Not approved.")
            )
        if decision.action == "defer":
            raise ValueError(
                f"The decision for tool call {call_id!r} defers it again;"
                " allow or deny it."
            )
        checked[call_id] = decision
    return checked


def _denial(reason: str | None) -> str:
    """Returns the result that tells the model that its call was denied."""
    denial: dict[str, str] = {"error": "Tool call denied by policy"}
    if reason is not None:
        denial["reason"] = reason
    return _ANY_ADAPTER.dump_json(denial).decode()


def _nested_content(tool: agents.AgentTool, result: results.RunResult) -> str:
    """Returns the result of an agent tool's call: the agent's answer.

    A nested run that did not complete answers with an error, since nested
    runs cannot wait for input.
    """
    if result.status != "completed":
        return _ANY_ADAPTER.dump_json(
            {
                "error": (f"The {tool.name} agent stopped before it answered."),
                "status": result.status,
            }
        ).decode()
    output = result.final_output
    if isinstance(output, str):
        return output
    if output is None:
        return ""
    return _ANY_ADAPTER.dump_json(output, fallback=str).decode()


def _response_data(
    response: chat.ChatCompletion,
    message: messages_lib.AssistantMessage | None,
) -> dict[str, Any]:
    """Returns the details of a `model.response` event."""
    finish_reason = (
        response.choices[0].finish_reason if response.choices else None
    )
    return {
        "response_id": response.id,
        "finish_reason": finish_reason,
        "usage": (
            None
            if response.usage is None
            else response.usage.model_dump(exclude_none=True)
        ),
        "content": tracing.preview(
            None if message is None else message.content
        ),
        "tool_calls": [
            tool_call.function.name
            for tool_call in (message.tool_calls if message else None) or ()
        ],
    }


def _add_usage(
    total: chat.CompletionUsage | None, usage: chat.CompletionUsage | None
) -> chat.CompletionUsage | None:
    """Returns the sum of two token usages, including the token details.

    Either may be None, for responses that do not report their usage.
    """
    if usage is None:
        return total
    if total is None:
        return usage
    return chat.CompletionUsage.model_validate(
        _add_counts(
            total.model_dump(exclude_none=True),
            usage.model_dump(exclude_none=True),
        )
    )


def _add_counts(
    total: Mapping[str, Any], counts: Mapping[str, Any]
) -> dict[str, Any]:
    """Returns the sum of two token counts, as dicts of a usage's fields."""
    added = dict(total)
    for field, value in counts.items():
        if isinstance(value, Mapping):
            added[field] = _add_counts(added.get(field, {}), value)
        else:
            added[field] = added.get(field, 0) + value
    return added
