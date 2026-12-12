"""Run results: what a run did and what it ended with.

A `RunResult` holds a run's status, final output, conversation, responses and
usage, and a `RunStep` for each model response and tool call, after `lib`'s
state snapshots and aisuite's `RunStep`. Results are frozen pydantic models
that round-trip through JSON, which is how a run that waits for input can
resume in another process:

    saved = result.model_dump_json()
    ...
    result = sdk.RunResult.model_validate_json(saved)
    result = runner.resume(assistant, result, decisions)
"""

import datetime
from typing import Annotated, Any, Literal, TypeAlias

from genai.framework import chat
import pydantic

from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.framework import messages as messages_lib

# How a run ended: "completed" when the model answered; "max_turns_exceeded"
# when it still called tools in the last request that the run could make; or
# "requires_input" when the policy deferred tool calls to the caller.
RunStatus: TypeAlias = Literal[
    "completed", "max_turns_exceeded", "requires_input"
]


class ModelResponseStep(pydantic.BaseModel):
    """A request to the model and its response.

    Attributes:
        type: "model_response".
        started_at: When the run sent the request, in UTC.
        ended_at: When the response was complete, in UTC.
        response_id: The ID of the response among the result's `responses`.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["model_response"] = "model_response"
    started_at: datetime.datetime
    ended_at: datetime.datetime
    response_id: str


class ToolCallStep(pydantic.BaseModel):
    """A tool call that the run answered, by running it or by a denial.

    Attributes:
        type: "tool_call".
        started_at: When the call started, in UTC.
        ended_at: When it ended, in UTC; a denied call ends as it starts.
        tool_call_id: The ID of the call, which its tool message answers.
        name: The name of the tool.
        outcome: "completed" when the call ran, or "denied" when a policy
            or the caller denied it.
        run_id: The ID of the nested run of an agent tool, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    type: Literal["tool_call"] = "tool_call"
    started_at: datetime.datetime
    ended_at: datetime.datetime
    tool_call_id: str
    name: str
    outcome: Literal["completed", "denied"]
    run_id: str | None = None


# A step of a run. Pydantic validates a step as the model of its `type`.
RunStep: TypeAlias = Annotated[
    ModelResponseStep | ToolCallStep, pydantic.Field(discriminator="type")
]


class PendingToolCall(pydantic.BaseModel):
    """A tool call that waits for the caller's decision.

    Attributes:
        tool_call_id: The ID of the call, which `Runner.resume` takes a
            decision for.
        name: The name of the tool.
        arguments: The call's validated arguments, in their JSON form.
        reason: Why the policy deferred the call, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    tool_call_id: str
    name: str
    arguments: dict[str, Any]
    reason: str | None = None


class RunResult(pydantic.BaseModel):
    """What a run did and what it ended with.

    A result is a frozen pydantic model. Its serialized forms, such as
    `model_dump_json()`, leave out the agent, whose tools are code, so a
    result loaded from JSON has no agent, and an output model's fields come
    back as a dict in `final_output`.

    Attributes:
        agent: The agent that ran, or None for a result loaded from JSON.
        run_id: The ID of the run, which its trace events carry.
        trace_id: The ID of the run's trace, which nested runs share.
        parent_run_id: The ID of the run that started this one as an agent
            tool, or of the workflow that ran it, or None.
        status: How the run ended: "completed" when the model answered;
            "max_turns_exceeded" when the model still called tools in the
            last request that the run could make, which the run did not run;
            or "requires_input" when the policy deferred tool calls, which
            `pending_tool_calls` lists.
        final_output: The model's answer: the content of its last message,
            or, for an agent with an `output_type`, an instance of that model
            once the run completed and None before.
        messages: The conversation after the run: the session's earlier
            messages, the input, and the new messages. The agent's
            instructions are not among them, so the messages can continue the
            conversation as the input of another run. Unless the run
            completed, though, the last model message has tool calls without
            results, which providers refuse in later requests.
        new_messages: The messages that the run added after its input: the
            model's messages and the results of the tool calls.
        responses: The model's responses, one per request, oldest first.
        steps: A step per model response and per tool call that the run
            answered, in the order they ended.
        usage: The token usage of the run's requests together, including its
            nested runs', from the responses that report it, or None when
            none does.
        pending_tool_calls: The tool calls that wait for the caller's
            decision, when the status is "requires_input".
        session_revision: The revision of the run's session after the run
            wrote to it, or None for a run without a session.
        tags: The run's tags: the agent's and the run's own.
        metadata: The run's metadata: the agent's and the run's own.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    agent: agents.Agent | None = pydantic.Field(default=None, exclude=True)
    run_id: str
    trace_id: str
    parent_run_id: str | None = None
    status: RunStatus
    final_output: Any = None
    messages: list[messages_lib.Message]
    new_messages: list[messages_lib.Message]
    responses: list[chat.ChatCompletion]
    steps: list[RunStep] = pydantic.Field(default_factory=list)
    usage: chat.CompletionUsage | None = None
    pending_tool_calls: list[PendingToolCall] = pydantic.Field(
        default_factory=list
    )
    session_revision: int | None = None
    tags: list[str] = pydantic.Field(default_factory=list)
    metadata: dict[str, Any] = pydantic.Field(default_factory=dict)
