"""Workflows: typed state machines of function and agent steps.

After `lib`'s `StateMachine`, a `Workflow` runs steps that update a pydantic
state model. Each step takes the state and returns the fields that it
changes; transitions pick the next step, by a fixed target or by a condition
on the state. A run records a snapshot of the state after every step, and
emits `workflow.*` and `step.*` trace events. Unlike `lib`'s machine, a
workflow stops at a step limit, so a cycle cannot run forever.

Typical usage:

    class Review(pydantic.BaseModel):
        draft: str = ""
        approved: bool = False

    workflow = sdk.Workflow(Review, name="review")

    @workflow.step()
    def write(state: Review) -> dict[str, Any]:
        return {"draft": state.draft + "More text. "}

    @workflow.step()
    def check(state: Review) -> dict[str, Any]:
        return {"approved": len(state.draft) > 20}

    workflow.connect(sdk.START, "write")
    workflow.connect("write", "check")
    workflow.connect(
        "check",
        ["write", sdk.END],
        condition=lambda state: sdk.END if state.approved else "write",
    )
    result = workflow.run(Review())
"""

import asyncio
from collections.abc import (
    Awaitable,
    Callable,
    Generator,
    Iterable,
    Mapping,
    Sequence,
)
import dataclasses
import datetime
import inspect
from typing import Any, Generic, TypeAlias, TypeVar

import pydantic

from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.agents import results
from gamecrafters.sdk.agents import runner as runner_lib
from gamecrafters.sdk.errors import errors
from gamecrafters.sdk.observability import tracing

# The ID of the start of a workflow, which a transition leaves.
START = "__start__"
# The ID of the end of a workflow, which a transition reaches.
END = "__end__"

DEFAULT_MAX_STEPS = 100

StateT = TypeVar("StateT", bound=pydantic.BaseModel)

# The changes that a step returns: the new values of the state's fields that
# it changes, by field name, or None for no change.
Changes: TypeAlias = Mapping[str, Any] | None

# A step's function: it takes the state and returns its changes, or an
# awaitable of them.
StepFunction: TypeAlias = Callable[[StateT], Changes | Awaitable[Changes]]

_FunctionT = TypeVar("_FunctionT", bound=Callable[..., Any])


class WorkflowStep(pydantic.BaseModel, Generic[StateT]):
    """A step that a workflow run took, with the state after it.

    Attributes:
        step_id: The ID of the step.
        started_at: When the step started, in UTC.
        ended_at: When the step ended, in UTC.
        state: A snapshot of the state after the step.
        run_id: The ID of the agent run of an agent step, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    step_id: str
    started_at: datetime.datetime
    ended_at: datetime.datetime
    state: StateT
    run_id: str | None = None


class WorkflowResult(pydantic.BaseModel, Generic[StateT]):
    """What a workflow run did and the state it ended with.

    `WorkflowResult[State].model_validate_json` reads a result back.

    Attributes:
        name: The name of the workflow.
        run_id: The ID of the workflow run, which its trace events carry.
        trace_id: The ID of the run's trace, which its agent runs share.
        parent_run_id: The ID of the run that started the workflow, or None.
        state: The state when the run reached the end.
        steps: The steps that the run took, in order.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    name: str
    run_id: str
    trace_id: str
    parent_run_id: str | None = None
    state: StateT
    steps: list[WorkflowStep[StateT]]


@dataclasses.dataclass(frozen=True)
class _Transition:
    """Where a workflow goes after a step."""

    targets: tuple[str, ...]
    condition: Callable[[Any], str] | None


@dataclasses.dataclass(frozen=True)
class _FunctionStep:
    """A step that calls a function."""

    function: Callable[[Any], Changes | Awaitable[Changes]]


@dataclasses.dataclass(frozen=True)
class _AgentStep:
    """A step that runs an agent."""

    runner: runner_lib.Runner
    agent: agents.Agent
    input: Callable[[Any], runner_lib.RunInput]
    output: Callable[[Any, results.RunResult], Changes]


_Step: TypeAlias = _FunctionStep | _AgentStep


@dataclasses.dataclass(frozen=True)
class _Perform:
    """An effect: run a step, and send back its changes and run ID."""

    step: _Step
    state: pydantic.BaseModel
    tracer: tracing.Tracer


class Workflow(Generic[StateT]):
    """A state machine of steps that update a pydantic state model.

    Declare the steps and transitions, then run the workflow on an initial
    state. A workflow keeps no run's state, so it can run many times at
    once.

    Attributes:
        state_type: The pydantic model class of the state.
        name: The name of the workflow, which its trace events carry.
        max_steps: The most steps that a run takes.
    """

    def __init__(
        self,
        state_type: type[StateT],
        *,
        name: str = "workflow",
        max_steps: int = DEFAULT_MAX_STEPS,
    ):
        """Initializes a workflow without steps.

        Args:
            state_type: The pydantic model class of the state.
            name: The name of the workflow.
            max_steps: The most steps that a run takes.

        Raises:
            ValueError: `max_steps` is less than 1.
        """
        if max_steps < 1:
            raise ValueError(f"max_steps must be at least 1, got {max_steps}.")
        self.state_type = state_type
        self.name = name
        self.max_steps = max_steps
        self._steps: dict[str, _Step] = {}
        self._transitions: dict[str, _Transition] = {}
        # Snapshots and results validate and serialize their states as the
        # state's own class, which only the parametrized models know.
        generic_step: Any = WorkflowStep
        generic_result: Any = WorkflowResult
        self._step_type: type[WorkflowStep[StateT]] = generic_step[state_type]
        self._result_type: type[WorkflowResult[StateT]] = generic_result[
            state_type
        ]

    def add_step(self, step_id: str, function: StepFunction[StateT]) -> None:
        """Adds a step that calls a function.

        Args:
            step_id: The ID of the step.
            function: A function, sync or async, that takes the state and
                returns the new values of the fields that it changes, or
                None for no change. In `arun`, a sync function runs in the
                event loop's thread, so it should not block.

        Raises:
            ValueError: The ID is empty, reserved, or already taken.
        """
        self._add(step_id, _FunctionStep(function))

    def step(
        self, step_id: str | None = None
    ) -> Callable[[_FunctionT], _FunctionT]:
        """Returns a decorator that adds a function as a step.

        Args:
            step_id: The ID of the step, or None for the function's name.

        Returns:
            A decorator that adds the function and returns it unchanged.
        """

        def decorator(function: _FunctionT) -> _FunctionT:
            self.add_step(
                function.__name__ if step_id is None else step_id, function
            )
            return function

        return decorator

    def add_agent_step(  # pylint: disable=redefined-builtin
        self,
        step_id: str,
        runner: runner_lib.Runner,
        agent: agents.Agent,
        *,
        input: Callable[[StateT], runner_lib.RunInput],
        output: Callable[[StateT, results.RunResult], Changes],
    ) -> None:
        """Adds a step that runs an agent.

        The agent runs with the runner, under the workflow run's trace ID
        and tags, as a child of the workflow run.

        Args:
            step_id: The ID of the step.
            runner: The runner that runs the agent.
            agent: The agent.
            input: A function that takes the state and returns the run's
                input.
            output: A function that takes the state and the run's result and
                returns the state's changes.

        Raises:
            ValueError: The ID is empty, reserved, or already taken.
        """
        self._add(step_id, _AgentStep(runner, agent, input, output))

    def connect(
        self,
        source: str,
        targets: str | Sequence[str],
        *,
        condition: Callable[[StateT], str] | None = None,
    ) -> None:
        """Sets where the workflow goes after a step.

        Args:
            source: The ID of the step, or `START` for the first step.
            targets: The ID of the next step, or `END`; or, with a
                condition, the IDs that the condition can pick from.
            condition: A function that takes the state and returns the ID of
                the next step, one of `targets`; or None to go to the only
                target.

        Raises:
            ValueError: The source is `END`, already has a transition, or is
                not a step; a target is `START` or not a step; or there are
                several targets without a condition, or none.
        """
        target_ids = (targets,) if isinstance(targets, str) else tuple(targets)
        if source == END:
            raise ValueError("The end of a workflow has no transition.")
        if source != START and source not in self._steps:
            raise ValueError(f"No step has the ID {source!r}.")
        if source in self._transitions:
            raise ValueError(f"Step {source!r} already has a transition.")
        if not target_ids:
            raise ValueError("A transition needs a target.")
        for target in target_ids:
            if target != END and target not in self._steps:
                raise ValueError(f"No step has the ID {target!r}.")
        if condition is None and len(target_ids) > 1:
            raise ValueError(
                "A transition with several targets needs a condition that"
                " picks one; workflows have no parallel branches."
            )
        self._transitions[source] = _Transition(target_ids, condition)

    def run(
        self,
        state: StateT,
        *,
        trace_sinks: Iterable[tracing.TraceSink] = (),
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> WorkflowResult[StateT]:
        """Runs the workflow from `START` until it reaches `END`.

        Args:
            state: The initial state.
            trace_sinks: The sinks that get the run's trace events.
            trace_id: The ID of the trace, or None for a new trace.
            parent_run_id: The ID of the run that starts the workflow, or
                None.
            tags: Tags for the run's trace events and agent runs.
            metadata: Metadata for the run's trace events and agent runs.

        Returns:
            The result of the run.

        Raises:
            errors.WorkflowError: The workflow has no transition from
                `START` or from a step it reached, a step returned a field
                that the state does not have, or a condition picked an ID
                that is not one of its targets.
            errors.StepLimitExceededError: The run would take more than
                `max_steps` steps.
            pydantic.ValidationError: A step's changes are not valid for the
                state's fields.
        """
        loop = self._loop(
            state,
            self._tracer(trace_sinks, trace_id, parent_run_id, tags, metadata),
        )
        value: Any = None
        error: BaseException | None = None
        while True:
            try:
                effect = (
                    loop.send(value) if error is None else loop.throw(error)
                )
            except StopIteration as stop:
                result: WorkflowResult[StateT] = stop.value
                return result
            value, error = None, None
            try:
                value = _perform(effect)
            except BaseException as e:  # pylint: disable=broad-exception-caught
                error = e

    async def arun(
        self,
        state: StateT,
        *,
        trace_sinks: Iterable[tracing.TraceSink] = (),
        trace_id: str | None = None,
        parent_run_id: str | None = None,
        tags: Iterable[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> WorkflowResult[StateT]:
        """Runs the workflow without blocking the event loop.

        Takes the same arguments, and raises the same errors, as `run`. It
        awaits async steps and runs agent steps with `Runner.arun`.

        Returns:
            The result of the run.
        """
        loop = self._loop(
            state,
            self._tracer(trace_sinks, trace_id, parent_run_id, tags, metadata),
        )
        value: Any = None
        error: BaseException | None = None
        while True:
            try:
                effect = (
                    loop.send(value) if error is None else loop.throw(error)
                )
            except StopIteration as stop:
                result: WorkflowResult[StateT] = stop.value
                return result
            value, error = None, None
            try:
                value = await _aperform(effect)
            except BaseException as e:  # pylint: disable=broad-exception-caught
                error = e

    def _add(self, step_id: str, step: _Step) -> None:
        """Adds a step.

        Raises:
            ValueError: The ID is empty, reserved, or already taken.
        """
        if not step_id:
            raise ValueError("A step needs an ID.")
        if step_id in (START, END):
            raise ValueError(f"The step ID {step_id!r} is reserved.")
        if step_id in self._steps:
            raise ValueError(f"A step already has the ID {step_id!r}.")
        self._steps[step_id] = step

    def _tracer(
        self,
        sinks: Iterable[tracing.TraceSink],
        trace_id: str | None,
        parent_run_id: str | None,
        tags: Iterable[str],
        metadata: Mapping[str, Any] | None,
    ) -> tracing.Tracer:
        """Returns the tracer of a workflow run."""
        return tracing.Tracer(
            sinks,
            name=self.name,
            trace_id=trace_id,
            parent_run_id=parent_run_id,
            parent_span_id=parent_run_id,
            tags=tags,
            metadata=metadata,
        )

    def _loop(
        self, state: StateT, tracer: tracing.Tracer
    ) -> Generator[_Perform, Any, WorkflowResult[StateT]]:
        """Runs the workflow, yielding its steps for a driver to run.

        Returns:
            The result of the run.
        """
        tracer.emit(
            "workflow.started",
            {"state": tracing.preview(state.model_dump(mode="json"))},
        )
        steps: list[WorkflowStep[StateT]] = []
        try:
            step_id = self._next(START, state)
            while step_id != END:
                if len(steps) >= self.max_steps:
                    raise errors.StepLimitExceededError(
                        f"Workflow {self.name!r} reached its limit of"
                        f" {self.max_steps} steps before its end; the next"
                        f" step was {step_id!r}."
                    )
                span_id = tracing.new_id()
                tracer.emit(
                    "step.started",
                    {"step_id": step_id, "index": len(steps)},
                    span_id=span_id,
                )
                started_at = tracing.now()
                try:
                    changes, run_id = yield _Perform(
                        self._steps[step_id], state, tracer
                    )
                    state = self._apply(step_id, state, changes)
                except BaseException as e:
                    tracer.emit(
                        "step.failed",
                        {"step_id": step_id} | tracing.error_data(e),
                        span_id=span_id,
                    )
                    raise
                steps.append(
                    self._step_type(
                        step_id=step_id,
                        started_at=started_at,
                        ended_at=tracing.now(),
                        state=state.model_copy(deep=True),
                        run_id=run_id,
                    )
                )
                completed: dict[str, Any] = {
                    "step_id": step_id,
                    "changes": tracing.preview(
                        None if changes is None else dict(changes)
                    ),
                }
                if run_id is not None:
                    completed["run_id"] = run_id
                tracer.emit("step.completed", completed, span_id=span_id)
                step_id = self._next(step_id, state)
        except BaseException as e:
            tracer.emit("workflow.failed", tracing.error_data(e))
            raise
        tracer.emit(
            "workflow.completed",
            {
                "state": tracing.preview(state.model_dump(mode="json")),
                "step_count": len(steps),
            },
        )
        return self._result_type(
            name=self.name,
            run_id=tracer.run_id,
            trace_id=tracer.trace_id,
            parent_run_id=tracer.parent_run_id,
            state=state,
            steps=steps,
        )

    def _next(self, source: str, state: StateT) -> str:
        """Returns the ID of the step after `source`.

        Raises:
            errors.WorkflowError: `source` has no transition, or its
                condition picked an ID that is not one of its targets.
        """
        transition = self._transitions.get(source)
        if transition is None:
            where = "the start" if source == START else f"step {source!r}"
            raise errors.WorkflowError(
                f"Workflow {self.name!r} has no transition from {where}."
            )
        if transition.condition is None:
            return transition.targets[0]
        target = transition.condition(state)
        if target not in transition.targets:
            raise errors.WorkflowError(
                f"The condition after step {source!r} picked {target!r},"
                f" which is not one of its targets {list(transition.targets)}."
            )
        return target

    def _apply(self, step_id: str, state: StateT, changes: Changes) -> StateT:
        """Returns the state with a step's changes, validated.

        Raises:
            errors.WorkflowError: The changes name a field that the state
                does not have, or are not a mapping.
            pydantic.ValidationError: A change is not valid for its field.
        """
        if changes is None:
            return state
        if not isinstance(changes, Mapping):
            raise errors.WorkflowError(
                f"Step {step_id!r} returned {changes!r}; a step returns a"
                " mapping of the fields that it changes, or None."
            )
        unknown = sorted(set(changes).difference(type(state).model_fields))
        if unknown:
            raise errors.WorkflowError(
                f"Step {step_id!r} returned fields that the state does not"
                f" have: {unknown}."
            )
        return type(state).model_validate({**dict(state), **changes})


def _perform(effect: _Perform) -> tuple[Changes, str | None]:
    """Runs a step in a sync workflow run."""
    step = effect.step
    if isinstance(step, _FunctionStep):
        changes = step.function(effect.state)
        if inspect.isawaitable(changes):
            changes = asyncio.run(_wait_for(changes))
        return changes, None
    result = step.runner.run(
        step.agent,
        step.input(effect.state),
        trace_id=effect.tracer.trace_id,
        parent_run_id=effect.tracer.run_id,
        tags=effect.tracer.tags,
        metadata=effect.tracer.metadata,
    )
    return step.output(effect.state, result), result.run_id


async def _aperform(effect: _Perform) -> tuple[Changes, str | None]:
    """Runs a step in an async workflow run."""
    step = effect.step
    if isinstance(step, _FunctionStep):
        changes = step.function(effect.state)
        if inspect.isawaitable(changes):
            changes = await changes
        return changes, None
    result = await step.runner.arun(
        step.agent,
        step.input(effect.state),
        trace_id=effect.tracer.trace_id,
        parent_run_id=effect.tracer.run_id,
        tags=effect.tracer.tags,
        metadata=effect.tracer.metadata,
    )
    return step.output(effect.state, result), result.run_id


async def _wait_for(awaitable: Awaitable[Changes]) -> Changes:
    """Returns what an awaitable resolves to."""
    return await awaitable
