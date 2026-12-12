"""Evaluation: score agents on test cases.

After `lib`'s `AgentEvaluator`, an `Evaluator` scores a run three ways:

-   `evaluate_final_response` asks a judge, an agent with a structured
    answer on any model, whether the final output completes the test case.
-   `evaluate_single_step` checks a model message's tool calls against the
    tools that the step should call.
-   `evaluate_trajectory` checks a whole run's steps: that each expected tool
    ran, that the run stayed within its step limit, and that it completed.

Each evaluation returns an `EvaluationResult` with `lib`'s metrics, where
they apply, and named checks. Unlike `lib`, a judge answer that does not
parse is reported as an error instead of scored by keywords, and there is no
cost estimate.

Typical usage:

    case = sdk.TestCase(
        id="weather",
        input="Is it warm in Paris?",
        expected_tools=["get_weather"],
    )
    result = runner.run(assistant, case.input)
    evaluator = sdk.Evaluator(judge_model="openai/gpt-5-mini")
    print(evaluator.evaluate_final_response(case, result).overall_score)
    print(evaluator.evaluate_trajectory(case, result).checks)
"""

from collections.abc import Sequence
import json
from typing import Any, ClassVar

import pydantic

from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.agents import results
from gamecrafters.sdk.agents import runner as runner_lib
from gamecrafters.sdk.framework import messages as messages_lib

# The instructions of the judge agent.
JUDGE_INSTRUCTIONS = (
    "You evaluate an AI agent's response to a task. Judge only what the"
    " response says, against the task and the reference answer if there is"
    " one, and answer in the requested format."
)


class TaskCompletionMetrics(pydantic.BaseModel):
    """Whether the agent completed the task.

    Attributes:
        task_completed: Whether the task was completed.
        steps_taken: How many steps the run took.
        expected_steps: The test case's step limit, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    task_completed: bool
    steps_taken: int
    expected_steps: int | None = None


class QualityControlMetrics(pydantic.BaseModel):
    """Whether the agent's answer is well made.

    Attributes:
        format_correct: Whether the answer's format suits the task.
        instructions_followed: Whether the answer follows the instructions.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    format_correct: bool
    instructions_followed: bool


class ToolInteractionMetrics(pydantic.BaseModel):
    """How well the agent used its tools.

    Attributes:
        correct_tool_selected: Whether the model called the expected tools.
        valid_arguments: Whether every call's arguments were a JSON object.
        tool_result_useful: Whether every expected tool ran and returned a
            result, or None when the evaluation saw no results.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    correct_tool_selected: bool
    valid_arguments: bool
    tool_result_useful: bool | None = None


class SystemMetrics(pydantic.BaseModel):
    """What the run cost in tokens and time.

    Attributes:
        total_tokens: The tokens of the run's requests, including nested
            runs', or 0 when no response reported its usage.
        execution_time: Seconds from the run's first step to its last.
        tool_call_latency: The average seconds of the run's tool calls that
            ran, or 0 when none ran.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    total_tokens: int
    execution_time: float
    tool_call_latency: float


class Check(pydantic.BaseModel):
    """One named check of an evaluation.

    Attributes:
        name: What the check checks, such as "tool_called:get_weather".
        passed: Whether the check passed.
        detail: What the check found, or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    name: str
    passed: bool
    detail: str | None = None


class EvaluationResult(pydantic.BaseModel):
    """The outcome of an evaluation.

    The metric groups that an evaluation does not measure are None: a final
    response evaluation sees no tool calls, and a single step evaluation
    sees only tool calls.

    Attributes:
        test_case_id: The ID of the test case, or None.
        task_completion: Whether the agent completed the task.
        quality_control: Whether the agent's answer is well made.
        tool_interaction: How well the agent used its tools.
        system_metrics: What the run cost in tokens and time.
        checks: The evaluation's named checks.
        overall_score: The share of the evaluation's scored criteria that
            passed, from 0 to 1, as `lib` scores them.
        feedback: An explanation, such as the judge's.
        errors: What kept the evaluation from scoring, such as a judge
            answer that did not parse. An evaluation with errors scores 0.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    test_case_id: str | None = None
    task_completion: TaskCompletionMetrics | None = None
    quality_control: QualityControlMetrics | None = None
    tool_interaction: ToolInteractionMetrics | None = None
    system_metrics: SystemMetrics | None = None
    checks: list[Check] = pydantic.Field(default_factory=list)
    overall_score: float = pydantic.Field(ge=0, le=1)
    feedback: str = ""
    errors: list[str] = pydantic.Field(default_factory=list)

    @property
    def passed(self) -> bool:
        """Whether every check passed without errors."""
        return not self.errors and all(check.passed for check in self.checks)


class TestCase(pydantic.BaseModel):
    """A task to evaluate an agent on.

    Attributes:
        id: The ID of the test case.
        input: The user's message to run the agent on.
        description: What the task is, for the judge.
        expected_tools: The names of the tools that the run should call.
        reference_answer: A good answer, for the judge, or None.
        max_steps: The most steps that the run should take, or None.
        metadata: Other data about the test case.
    """

    # Tells pytest that this is not a test class.
    __test__: ClassVar[bool] = False

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    id: str
    input: str
    description: str = ""
    expected_tools: list[str] = pydantic.Field(default_factory=list)
    reference_answer: str | None = None
    max_steps: int | None = None
    metadata: dict[str, Any] = pydantic.Field(default_factory=dict)


class JudgeVerdict(pydantic.BaseModel):
    """The judge's structured answer about a response."""

    task_completed: bool = pydantic.Field(
        description="Whether the response fully completes the task."
    )
    format_correct: bool = pydantic.Field(
        description="Whether the response's format suits the task."
    )
    instructions_followed: bool = pydantic.Field(
        description=(
            "Whether the response follows the task's explicit and implicit"
            " instructions."
        )
    )
    explanation: str = pydantic.Field(
        description="A brief explanation of the verdict."
    )


class Evaluator:
    """Scores agent runs on test cases.

    Attributes:
        judge: The judge agent, or None for an evaluator without a judge
            model, which can still check steps and trajectories.
        runner: The runner that runs the judge.
    """

    def __init__(
        self,
        *,
        judge_model: str | None = None,
        runner: runner_lib.Runner | None = None,
    ):
        """Initializes the evaluator.

        Args:
            judge_model: The model of the judge, as `"<provider>/<model>"`,
                which must take genai's `response_format`. Without one,
                `evaluate_final_response` raises `ValueError`.
            runner: The runner that runs the judge. Without one, the
                evaluator makes a `Runner`.
        """
        self.judge = (
            None
            if judge_model is None
            else agents.Agent(
                name="judge",
                model=judge_model,
                instructions=JUDGE_INSTRUCTIONS,
                output_type=JudgeVerdict,
            )
        )
        self.runner = runner_lib.Runner() if runner is None else runner

    def evaluate_final_response(
        self, test_case: TestCase, result: results.RunResult
    ) -> EvaluationResult:
        """Asks the judge whether a run's final output completes a task.

        Args:
            test_case: The task.
            result: The run of the agent on the test case's input.

        Returns:
            The evaluation, scored by the judge's three criteria. A judge
            answer that does not match `JudgeVerdict` is reported in the
            evaluation's errors.

        Raises:
            ValueError: The evaluator has no judge model. The errors of
                `Runner.run`, other than a judge answer that does not parse,
                propagate too.
        """
        judge = self._judge()
        try:
            judged = self.runner.run(judge, _judge_prompt(test_case, result))
        except pydantic.ValidationError as e:
            return _unparsed_verdict(test_case, result, e)
        return _judged(test_case, result, judged.final_output)

    async def aevaluate_final_response(
        self, test_case: TestCase, result: results.RunResult
    ) -> EvaluationResult:
        """Asks the judge about a final output without blocking.

        Takes the same arguments, and raises the same errors, as
        `evaluate_final_response`.

        Returns:
            The evaluation.
        """
        judge = self._judge()
        try:
            judged = await self.runner.arun(
                judge, _judge_prompt(test_case, result)
            )
        except pydantic.ValidationError as e:
            return _unparsed_verdict(test_case, result, e)
        return _judged(test_case, result, judged.final_output)

    def evaluate_single_step(
        self,
        messages: Sequence[messages_lib.MessageLike],
        expected_tools: Sequence[str],
    ) -> EvaluationResult:
        """Checks the tool calls of a step against the tools it should call.

        The step is the last model message with tool calls, as in `lib`. It
        selected the right tool if it called at least one of the expected
        tools.

        Args:
            messages: A conversation, such as a run's `messages`.
            expected_tools: The names of the tools that the step may call.

        Returns:
            The evaluation of the step's tool calls, scored by whether the
            step selected an expected tool and gave valid arguments.

        Raises:
            pydantic.ValidationError: A message is not a valid message.
        """
        message = None
        for converted in reversed(
            [messages_lib.to_message(message) for message in messages]
        ):
            if (
                isinstance(converted, messages_lib.AssistantMessage)
                and converted.tool_calls
            ):
                message = converted
                break
        if message is None or not message.tool_calls:
            return EvaluationResult(
                tool_interaction=ToolInteractionMetrics(
                    correct_tool_selected=False, valid_arguments=False
                ),
                checks=[
                    Check(
                        name="selected_expected_tool",
                        passed=False,
                        detail="No model message calls a tool.",
                    )
                ],
                overall_score=0.0,
                feedback="No tool calls were made when expected.",
            )
        called = [tool_call.function.name for tool_call in message.tool_calls]
        selected = any(name in expected_tools for name in called)
        valid = all(
            _is_json_object(tool_call.function.arguments)
            for tool_call in message.tool_calls
        )
        return EvaluationResult(
            tool_interaction=ToolInteractionMetrics(
                correct_tool_selected=selected, valid_arguments=valid
            ),
            checks=[
                Check(
                    name="selected_expected_tool",
                    passed=selected,
                    detail=(
                        f"Called {called}; expected one of"
                        f" {list(expected_tools)}."
                    ),
                ),
                Check(name="valid_arguments", passed=valid),
            ],
            overall_score=(selected + valid) / 2,
            feedback=(
                f"Selected tools: {called};"
                f" expected: {list(expected_tools)}."
            ),
        )

    def evaluate_trajectory(
        self, test_case: TestCase, result: results.RunResult
    ) -> EvaluationResult:
        """Checks a whole run's steps against a test case.

        It checks that each expected tool ran (one check per tool, named
        "tool_called:<name>"), that the run took no more than the test
        case's `max_steps` steps ("within_max_steps"), and that it completed
        ("run_completed").

        Args:
            test_case: The task.
            result: The run of the agent on the test case's input.

        Returns:
            The evaluation, scored as `lib` scores trajectories: by task
            completion, a final answer, followed instructions (the expected
            tools ran), and tool selection.
        """
        tool_steps = [
            step
            for step in result.steps
            if isinstance(step, results.ToolCallStep)
        ]
        called = [step.name for step in tool_steps]
        ran = {step.name for step in tool_steps if step.outcome == "completed"}
        checks = [
            Check(
                name=f"tool_called:{tool}",
                passed=tool in ran,
                detail=_tool_detail(tool, called, ran),
            )
            for tool in test_case.expected_tools
        ]
        steps_taken = len(result.steps)
        within_limit = (
            test_case.max_steps is None or steps_taken <= test_case.max_steps
        )
        checks.append(
            Check(
                name="within_max_steps",
                passed=within_limit,
                detail=f"{steps_taken} steps; limit {test_case.max_steps}.",
            )
        )
        checks.append(
            Check(
                name="run_completed",
                passed=result.status == "completed",
                detail=f"Status {result.status!r}.",
            )
        )
        expected_ran = all(tool in ran for tool in test_case.expected_tools)
        selected = set(test_case.expected_tools).issubset(called)
        has_answer = bool(_output_text(result.final_output).strip())
        task_completed = all(check.passed for check in checks)
        scores = [task_completed, has_answer, expected_ran, selected]
        return EvaluationResult(
            test_case_id=test_case.id,
            task_completion=TaskCompletionMetrics(
                task_completed=task_completed,
                steps_taken=steps_taken,
                expected_steps=test_case.max_steps,
            ),
            quality_control=QualityControlMetrics(
                format_correct=has_answer, instructions_followed=expected_ran
            ),
            tool_interaction=ToolInteractionMetrics(
                correct_tool_selected=selected,
                valid_arguments=_arguments_valid(result.new_messages),
                tool_result_useful=expected_ran,
            ),
            system_metrics=_system_metrics(result),
            checks=checks,
            overall_score=sum(scores) / len(scores),
            feedback=(
                f"Trajectory: {steps_taken} steps; tools called: {called};"
                f" expected: {test_case.expected_tools}."
            ),
        )

    def _judge(self) -> agents.Agent:
        """Returns the judge agent.

        Raises:
            ValueError: The evaluator has no judge model.
        """
        if self.judge is None:
            raise ValueError(
                "Evaluating a final response needs a judge: pass judge_model"
                " to the Evaluator."
            )
        return self.judge


def _judge_prompt(test_case: TestCase, result: results.RunResult) -> str:
    """Returns the judge's input for a run of a test case."""
    reference = test_case.reference_answer or "No reference answer."
    return (
        "Evaluate this agent response for the given task.\n\n"
        f"Task: {test_case.description or 'Answer the user input.'}\n"
        f"User input: {test_case.input}\n"
        f"Agent response: {_output_text(result.final_output)}\n"
        f"Reference answer: {reference}\n\n"
        "Decide whether the response completes the task, whether its format"
        " suits the task, and whether it follows the task's instructions,"
        " and explain briefly."
    )


def _judged(
    test_case: TestCase, result: results.RunResult, verdict: JudgeVerdict
) -> EvaluationResult:
    """Returns the evaluation of a final output from the judge's verdict."""
    scores = [
        verdict.task_completed,
        verdict.format_correct,
        verdict.instructions_followed,
    ]
    return EvaluationResult(
        test_case_id=test_case.id,
        task_completion=TaskCompletionMetrics(
            task_completed=verdict.task_completed,
            steps_taken=len(result.steps),
            expected_steps=test_case.max_steps,
        ),
        quality_control=QualityControlMetrics(
            format_correct=verdict.format_correct,
            instructions_followed=verdict.instructions_followed,
        ),
        system_metrics=_system_metrics(result),
        checks=[
            Check(name="task_completed", passed=verdict.task_completed),
            Check(name="format_correct", passed=verdict.format_correct),
            Check(
                name="instructions_followed",
                passed=verdict.instructions_followed,
            ),
        ],
        overall_score=sum(scores) / len(scores),
        feedback=verdict.explanation,
    )


def _unparsed_verdict(
    test_case: TestCase,
    result: results.RunResult,
    error: pydantic.ValidationError,
) -> EvaluationResult:
    """Returns the evaluation of a judge answer that did not parse."""
    return EvaluationResult(
        test_case_id=test_case.id,
        system_metrics=_system_metrics(result),
        overall_score=0.0,
        feedback="The judge's answer did not parse.",
        errors=[f"The judge's answer does not match JudgeVerdict: {error}"],
    )


def _system_metrics(result: results.RunResult) -> SystemMetrics:
    """Returns a run's tokens and times, from its usage and steps."""
    total_tokens = 0 if result.usage is None else result.usage.total_tokens
    execution_time = 0.0
    if result.steps:
        started = min(step.started_at for step in result.steps)
        ended = max(step.ended_at for step in result.steps)
        execution_time = (ended - started).total_seconds()
    durations = [
        (step.ended_at - step.started_at).total_seconds()
        for step in result.steps
        if isinstance(step, results.ToolCallStep)
        and step.outcome == "completed"
    ]
    return SystemMetrics(
        total_tokens=total_tokens,
        execution_time=execution_time,
        tool_call_latency=sum(durations) / len(durations) if durations else 0.0,
    )


def _tool_detail(tool: str, called: Sequence[str], ran: set[str]) -> str:
    """Returns what a trajectory did with an expected tool."""
    if tool in ran:
        return f"{tool} ran."
    if tool in called:
        return f"{tool} was called, but its calls were denied."
    return f"{tool} was not called; the run called {list(called)}."


def _arguments_valid(conversation: Sequence[messages_lib.Message]) -> bool:
    """Returns whether every tool call's arguments are a JSON object."""
    return all(
        _is_json_object(tool_call.function.arguments)
        for message in conversation
        if isinstance(message, messages_lib.AssistantMessage)
        for tool_call in message.tool_calls or ()
    )


def _is_json_object(text: str) -> bool:
    """Returns whether text is a JSON object; empty text counts as {}."""
    if not text.strip():
        return True
    try:
        return isinstance(json.loads(text), dict)
    except json.JSONDecodeError:
        return False


def _output_text(output: Any) -> str:
    """Returns a final output as text: as is, as JSON, or empty for None."""
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    if isinstance(output, pydantic.BaseModel):
        return output.model_dump_json()
    return json.dumps(output, default=str)
