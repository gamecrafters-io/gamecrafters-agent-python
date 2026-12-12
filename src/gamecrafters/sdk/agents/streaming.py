"""Streaming runs: the events of `Runner.stream` and `Runner.astream`.

A streamed run yields typed events while it goes: the text and reasoning of
the model's messages as they arrive, each tool call once the model's message
is complete, each tool call's result, and finally the run's `RunResult`:

    for event in runner.stream(assistant, "Is it warm in Paris?"):
        match event:
            case sdk.TextDeltaEvent():
                print(event.delta, end="")
            case sdk.RunResultEvent():
                result = event.result

The runner joins each response's chunks into a completion with
`join_chunks`. genai 0.0.3 has the chunk models but no way to join them, so
the join lives here until genai has one.
"""

from collections.abc import Sequence
from typing import Annotated, Any, Literal, TypeAlias

from genai.framework import chat
import pydantic

from gamecrafters.sdk.agents import results
from gamecrafters.sdk.framework import messages as messages_lib


class TextDeltaEvent(pydantic.BaseModel):
    """A piece of the text of the model's message.

    Attributes:
        type: "text_delta".
        delta: The new text.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["text_delta"] = "text_delta"
    delta: str


class ReasoningDeltaEvent(pydantic.BaseModel):
    """A piece of the reasoning that the model produces before its answer.

    Attributes:
        type: "reasoning_delta".
        delta: The new reasoning text.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["reasoning_delta"] = "reasoning_delta"
    delta: str


class ToolCallEvent(pydantic.BaseModel):
    """A tool call of the model's message, which the run is about to decide.

    Attributes:
        type: "tool_call".
        tool_call: The call, with its complete arguments.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["tool_call"] = "tool_call"
    tool_call: chat.ChatCompletionMessageToolCall


class ToolResultEvent(pydantic.BaseModel):
    """The result of a tool call, or its denial.

    Attributes:
        type: "tool_result".
        message: The tool message that answers the call.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["tool_result"] = "tool_result"
    message: messages_lib.ToolMessage


class RunResultEvent(pydantic.BaseModel):
    """The end of the run, which is always the last event.

    Attributes:
        type: "run_result".
        result: The result of the run.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["run_result"] = "run_result"
    result: results.RunResult


# An event of a streamed run. Pydantic validates an event as the model of
# its `type`.
StreamEvent: TypeAlias = Annotated[
    TextDeltaEvent
    | ReasoningDeltaEvent
    | ToolCallEvent
    | ToolResultEvent
    | RunResultEvent,
    pydantic.Field(discriminator="type"),
]


def delta_events(chunk: chat.ChatCompletionChunk) -> list[StreamEvent]:
    """Returns the text and reasoning events of a chunk's first choice.

    Args:
        chunk: A chunk of a streamed completion.

    Returns:
        A reasoning delta event and a text delta event, for the parts of the
        delta that are not empty, in that order.
    """
    events: list[StreamEvent] = []
    for choice in chunk.choices:
        if choice.index != 0:
            continue
        if choice.delta.reasoning_content:
            events.append(
                ReasoningDeltaEvent(delta=choice.delta.reasoning_content)
            )
        if choice.delta.content:
            events.append(TextDeltaEvent(delta=choice.delta.content))
    return events


class _ToolCallParts:
    """The parts of one tool call, as a stream delivers them."""

    def __init__(self) -> None:
        self.id: str | None = None
        self.names: list[str] = []
        self.arguments: list[str] = []
        self.extra_content: dict[str, Any] | None = None

    def add(self, delta: chat.ChoiceDeltaToolCall) -> None:
        """Adds a delta of the call."""
        if delta.id and self.id is None:
            self.id = delta.id
        if delta.function is not None:
            if delta.function.name:
                self.names.append(delta.function.name)
            if delta.function.arguments:
                self.arguments.append(delta.function.arguments)
        if delta.extra_content is not None:
            self.extra_content = delta.extra_content

    def tool_call(self) -> chat.ChatCompletionMessageToolCall:
        """Returns the joined call."""
        return chat.ChatCompletionMessageToolCall(
            id=self.id or "",
            function=chat.Function(
                name="".join(self.names), arguments="".join(self.arguments)
            ),
            extra_content=self.extra_content,
        )


class _ChoiceParts:
    """The parts of one choice, as a stream delivers them."""

    def __init__(self, index: int):
        self.index = index
        self.role: chat.Role | None = None
        self.content: list[str] = []
        self.reasoning: list[str] = []
        self.refusal: list[str] = []
        self.tool_calls: dict[int, _ToolCallParts] = {}
        self.finish_reason: str | None = None

    def add(self, choice: chat.StreamChoice) -> None:
        """Adds a chunk's delta of the choice."""
        delta = choice.delta
        if delta.role is not None and self.role is None:
            self.role = delta.role
        if delta.content:
            self.content.append(delta.content)
        if delta.reasoning_content:
            self.reasoning.append(delta.reasoning_content)
        if delta.refusal:
            self.refusal.append(delta.refusal)
        for tool_call in delta.tool_calls or ():
            self.tool_calls.setdefault(tool_call.index, _ToolCallParts()).add(
                tool_call
            )
        if choice.finish_reason is not None:
            self.finish_reason = choice.finish_reason

    def choice(self) -> chat.Choice:
        """Returns the joined choice."""
        return chat.Choice(
            index=self.index,
            message=chat.Message(
                role=self.role or "assistant",
                content="".join(self.content) if self.content else None,
                reasoning_content=(
                    "".join(self.reasoning) if self.reasoning else None
                ),
                tool_calls=[
                    self.tool_calls[index].tool_call()
                    for index in sorted(self.tool_calls)
                ]
                or None,
                refusal="".join(self.refusal) if self.refusal else None,
            ),
            finish_reason=self.finish_reason,
        )


def join_chunks(
    chunks: Sequence[chat.ChatCompletionChunk],
) -> chat.ChatCompletion:
    """Joins the chunks of a streamed completion into the completion.

    Texts are joined in order, and the parts of each tool call by its
    index. The completion's ID, model and creation time come from the first
    chunk; the finish reasons and the usage from the last chunk that has
    them. Log probabilities are left out.

    Args:
        chunks: The chunks of one completion, in order.

    Returns:
        The completion that the chunks make up.

    Raises:
        ValueError: There are no chunks.
    """
    if not chunks:
        raise ValueError("Cannot join a stream without chunks.")
    first = chunks[0]
    choices: dict[int, _ChoiceParts] = {}
    usage = None
    service_tier = None
    system_fingerprint = None
    for chunk in chunks:
        for choice in chunk.choices:
            choices.setdefault(choice.index, _ChoiceParts(choice.index)).add(
                choice
            )
        usage = chunk.usage or usage
        service_tier = chunk.service_tier or service_tier
        system_fingerprint = chunk.system_fingerprint or system_fingerprint
    return chat.ChatCompletion(
        id=first.id,
        created=first.created,
        model=first.model,
        choices=[choices[index].choice() for index in sorted(choices)],
        usage=usage,
        service_tier=service_tier,
        system_fingerprint=system_fingerprint,
    )
