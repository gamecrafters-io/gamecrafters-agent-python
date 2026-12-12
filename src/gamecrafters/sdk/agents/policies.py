"""Tool policies: decide, before each tool call, whether the call runs.

A runner asks its policy about every tool call that the model makes, after it
validated the call's arguments and before it runs anything, after aisuite's
`agents/policies.py`. The policy sees a `ToolCallContext` and returns a
`ToolDecision`:

-   "allow" runs the call.
-   "deny" does not run it: the model gets the denial as the call's result,
    and the run goes on.
-   "defer" leaves the decision to the caller: the run ends with status
    "requires_input" and the call among its `pending_tool_calls`, and
    `Runner.resume` goes on once the caller decided.

Typical usage:

    runner = sdk.Runner(policy=sdk.AllowList(["get_weather"]))

    @sdk.tool_metadata(requires_approval=True)
    def delete_file(path: str) -> str:
        ...

    runner = sdk.Runner(policy=sdk.RequireApproval())
    result = runner.run(assistant, "Delete old.log")
    if result.status == "requires_input":
        result = runner.resume(
            assistant,
            result,
            {call.tool_call_id: True for call in result.pending_tool_calls},
        )
"""

import abc
import asyncio
from collections.abc import Awaitable, Callable, Iterable
import inspect
from typing import Any, Literal, Self, TypeAlias, override

import pydantic

from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.framework import messages as messages_lib
from gamecrafters.sdk.utilities import tools as tools_lib

# What happens to a tool call: it runs, it is denied, or the caller decides.
DecisionAction: TypeAlias = Literal["allow", "deny", "defer"]


class ToolDecision(pydantic.BaseModel):
    """A policy's decision on one tool call.

    Attributes:
        action: "allow" to run the call, "deny" to answer it with a denial,
            or "defer" to leave the decision to the caller.
        reason: Why, for the model after a denial and for the caller after a
            deferral, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    action: DecisionAction
    reason: str | None = None

    @classmethod
    def allow(cls, reason: str | None = None) -> Self:
        """Returns a decision that runs the call."""
        return cls(action="allow", reason=reason)

    @classmethod
    def deny(cls, reason: str | None = None) -> Self:
        """Returns a decision that answers the call with a denial."""
        return cls(action="deny", reason=reason)

    @classmethod
    def defer(cls, reason: str | None = None) -> Self:
        """Returns a decision that leaves the call to the caller."""
        return cls(action="defer", reason=reason)


class ToolCallContext(pydantic.BaseModel):
    """What a policy knows about a tool call when it decides.

    Attributes:
        agent: The agent whose model made the call.
        tool_call_id: The ID of the call.
        tool_name: The name of the tool that the call names.
        arguments: The call's arguments, validated against the tool's
            parameters: the values keep their types, such as nested models.
        tool_metadata: What the tool's metadata says about it.
        messages: The conversation so far, a copy, ending with the model's
            message that makes the call. The agent's instructions are not
            among them.
        run_id: The ID of the run.
        trace_id: The ID of the run's trace.
        parent_run_id: The ID of the run that started this one as an agent
            tool, or None.
        tags: The run's tags.
        metadata: The run's metadata.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    agent: agents.Agent
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    tool_metadata: tools_lib.ToolMetadata
    messages: list[messages_lib.Message]
    run_id: str
    trace_id: str
    parent_run_id: str | None = None
    tags: list[str] = pydantic.Field(default_factory=list)
    metadata: dict[str, Any] = pydantic.Field(default_factory=dict)


# What an approval callback returns: True to run the call, False to deny it,
# or a decision; or an awaitable of either.
ApprovalAnswer: TypeAlias = bool | ToolDecision
ApprovalCallback: TypeAlias = Callable[
    [ToolCallContext], ApprovalAnswer | Awaitable[ApprovalAnswer]
]


class ToolPolicy(abc.ABC):
    """A rule that decides, before each tool call, whether the call runs.

    Subclasses implement `evaluate`. One that waits for I/O, such as a
    person's approval, overrides `aevaluate` too, so that async runs don't
    block the event loop.
    """

    @abc.abstractmethod
    def evaluate(self, context: ToolCallContext) -> ToolDecision:
        """Decides whether a tool call runs.

        Args:
            context: The call and its surroundings.

        Returns:
            The decision.
        """

    async def aevaluate(self, context: ToolCallContext) -> ToolDecision:
        """Decides whether a tool call runs, in an async run.

        The default calls `evaluate`.

        Args:
            context: The call and its surroundings.

        Returns:
            The decision.
        """
        return self.evaluate(context)


class AllowAll(ToolPolicy):
    """A policy that runs every call, which runners use by default."""

    @override
    def evaluate(self, context: ToolCallContext) -> ToolDecision:
        del context  # Every call runs.
        return ToolDecision.allow()


class DenyAll(ToolPolicy):
    """A policy that denies every call.

    Attributes:
        reason: The reason that the model gets with each denial.
    """

    def __init__(self, reason: str = "No tool may run."):
        """Initializes the policy.

        Args:
            reason: The reason that the model gets with each denial.
        """
        self.reason = reason

    @override
    def evaluate(self, context: ToolCallContext) -> ToolDecision:
        del context  # No call runs.
        return ToolDecision.deny(self.reason)


class AllowList(ToolPolicy):
    """A policy that runs calls to the tools it names and denies the rest.

    Attributes:
        tool_names: The names of the tools whose calls run.
        reason: The reason that the model gets with each denial.
    """

    def __init__(
        self,
        tool_names: Iterable[str],
        *,
        reason: str = "The tool is not on the allowlist.",
    ):
        """Initializes the policy.

        Args:
            tool_names: The names of the tools whose calls run.
            reason: The reason that the model gets with each denial.
        """
        self.tool_names = frozenset(tool_names)
        self.reason = reason

    @override
    def evaluate(self, context: ToolCallContext) -> ToolDecision:
        if context.tool_name in self.tool_names:
            return ToolDecision.allow()
        return ToolDecision.deny(self.reason)


class RequireApproval(ToolPolicy):
    """A policy that asks for approval of calls to tools that require it.

    Calls to tools whose metadata says `requires_approval` need approval;
    other calls run. With a callback, the policy asks the callback, which
    can ask a person. Without one, it defers each such call to the caller,
    and the run ends with status "requires_input".

    Attributes:
        reason: The reason that a deferral gives the caller.
    """

    def __init__(
        self,
        callback: ApprovalCallback | None = None,
        *,
        reason: str = "The tool requires approval.",
    ):
        """Initializes the policy.

        Args:
            callback: A function, sync or async, that approves a call (True),
                denies it (False), or returns a `ToolDecision`. Without one,
                calls that need approval are deferred.
            reason: The reason that a deferral gives the caller.
        """
        self._callback = callback
        self.reason = reason

    @override
    def evaluate(self, context: ToolCallContext) -> ToolDecision:
        """Decides whether a tool call runs.

        An async callback runs in an event loop of its own, as genai runs an
        async tool in a sync run.

        Args:
            context: The call and its surroundings.

        Returns:
            The decision.

        Raises:
            TypeError: The callback returned something other than a bool or
                a `ToolDecision`.
        """
        if not context.tool_metadata.requires_approval:
            return ToolDecision.allow()
        if self._callback is None:
            return ToolDecision.defer(self.reason)
        answer = self._callback(context)
        if inspect.isawaitable(answer):
            answer = asyncio.run(_wait_for(answer))
        return _to_decision(answer)

    @override
    async def aevaluate(self, context: ToolCallContext) -> ToolDecision:
        """Decides whether a tool call runs, without blocking the event loop.

        A sync callback runs in a worker thread, as genai runs a sync tool in
        an async run.

        Args:
            context: The call and its surroundings.

        Returns:
            The decision.

        Raises:
            TypeError: The callback returned something other than a bool or
                a `ToolDecision`.
        """
        if not context.tool_metadata.requires_approval:
            return ToolDecision.allow()
        if self._callback is None:
            return ToolDecision.defer(self.reason)
        if inspect.iscoroutinefunction(self._callback):
            answer = await self._callback(context)
        else:
            answer = await asyncio.to_thread(self._callback, context)
            if inspect.isawaitable(answer):
                answer = await answer
        return _to_decision(answer)


async def _wait_for(awaitable: Awaitable[ApprovalAnswer]) -> ApprovalAnswer:
    """Returns what an awaitable resolves to."""
    return await awaitable


def _to_decision(answer: object) -> ToolDecision:
    """Returns an approval callback's answer as a decision.

    Raises:
        TypeError: The answer is neither a bool nor a `ToolDecision`.
    """
    if isinstance(answer, ToolDecision):
        return answer
    if isinstance(answer, bool):
        if answer:
            return ToolDecision.allow("Approved.")
        return ToolDecision.deny("Not approved.")
    raise TypeError(
        "An approval callback must return a bool or a ToolDecision, got"
        f" {answer!r}."
    )
