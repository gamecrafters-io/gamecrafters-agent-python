import asyncio
import json

import pytest

from gamecrafters import sdk
from gamecrafters.sdk.evaluation import evaluation
from tests.unit import fakes

_CASE = sdk.TestCase(
    id="weather",
    input="What is 2 + 3?",
    description="Add two numbers with the calculator.",
    expected_tools=["add"],
    reference_answer="5",
    max_steps=4,
)


def _verdict(**fields):
    verdict = {
        "task_completed": True,
        "format_correct": True,
        "instructions_followed": True,
        "explanation": "Correct.",
    }
    verdict.update(fields)
    return fakes.answer(json.dumps(verdict))


def _calculator_run(*extra_replies):
    """Returns a run that adds 2 + 3, and the fake that answered it."""
    runner, fake = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}')),
        fakes.answer("2 + 3 = 5"),
        *extra_replies,
    )
    calculator = sdk.Agent(
        name="calculator", model=fakes.MODEL, tools=[fakes.add]
    )
    return runner, fake, runner.run(calculator, _CASE.input)


def test_judge_scores_the_final_response():
    runner, fake, result = _calculator_run(
        _verdict(instructions_followed=False, explanation="No working shown.")
    )
    evaluator = sdk.Evaluator(judge_model=fakes.MODEL, runner=runner)

    evaluated = evaluator.evaluate_final_response(_CASE, result)

    assert evaluated.test_case_id == "weather"
    assert evaluated.overall_score == pytest.approx(2 / 3)
    assert evaluated.feedback == "No working shown."
    assert [(check.name, check.passed) for check in evaluated.checks] == [
        ("task_completed", True),
        ("format_correct", True),
        ("instructions_followed", False),
    ]
    assert not evaluated.passed
    assert evaluated.errors == []
    assert evaluated.tool_interaction is None
    assert evaluated.system_metrics is not None
    assert evaluated.system_metrics.total_tokens == 30
    judge_request = fake.requests[2]
    assert judge_request["response_format"]["type"] == "json_schema"
    prompt = judge_request["messages"][-1]["content"]
    assert "Agent response: 2 + 3 = 5" in prompt
    assert "Reference answer: 5" in prompt
    assert judge_request["messages"][0] == {
        "role": "system",
        "content": evaluation.JUDGE_INSTRUCTIONS,
    }


def test_judge_answer_that_does_not_parse_is_an_error():
    runner, _, result = _calculator_run(fakes.answer("Looks good to me!"))
    evaluator = sdk.Evaluator(judge_model=fakes.MODEL, runner=runner)

    evaluated = evaluator.evaluate_final_response(_CASE, result)

    assert evaluated.overall_score == 0.0
    assert evaluated.checks == []
    assert len(evaluated.errors) == 1
    assert "does not match JudgeVerdict" in evaluated.errors[0]
    assert not evaluated.passed


def test_async_judge_scores_the_final_response():
    runner, _, result = _calculator_run(_verdict())
    evaluator = sdk.Evaluator(judge_model=fakes.MODEL, runner=runner)

    evaluated = asyncio.run(evaluator.aevaluate_final_response(_CASE, result))

    assert evaluated.overall_score == 1.0
    assert evaluated.passed


def test_final_response_needs_a_judge_model():
    runner, _, result = _calculator_run()
    evaluator = sdk.Evaluator(runner=runner)

    with pytest.raises(ValueError, match="needs a judge"):
        evaluator.evaluate_final_response(_CASE, result)


def test_single_step_with_an_expected_tool_scores_1():
    runner, _, result = _calculator_run()
    evaluator = sdk.Evaluator(runner=runner)

    evaluated = evaluator.evaluate_single_step(
        result.messages[:2], ["add", "multiply"]
    )

    assert evaluated.overall_score == 1.0
    assert evaluated.tool_interaction == evaluation.ToolInteractionMetrics(
        correct_tool_selected=True, valid_arguments=True
    )


def test_single_step_with_another_tool_or_bad_arguments_scores_lower():
    evaluator = sdk.Evaluator(runner=fakes.runner()[0])
    step = sdk.AssistantMessage(
        tool_calls=[fakes.tool_call("call-1", "subtract", "{not json")]
    )

    evaluated = evaluator.evaluate_single_step([step], ["add"])

    assert evaluated.overall_score == 0.0
    assert evaluated.tool_interaction == evaluation.ToolInteractionMetrics(
        correct_tool_selected=False, valid_arguments=False
    )


def test_single_step_without_tool_calls_scores_0():
    evaluator = sdk.Evaluator(runner=fakes.runner()[0])

    evaluated = evaluator.evaluate_single_step(
        [{"role": "assistant", "content": "5"}], ["add"]
    )

    assert evaluated.overall_score == 0.0
    assert evaluated.feedback == "No tool calls were made when expected."


def test_trajectory_that_uses_the_expected_tools_passes():
    runner, _, result = _calculator_run()
    evaluator = sdk.Evaluator(runner=runner)

    evaluated = evaluator.evaluate_trajectory(_CASE, result)

    assert evaluated.passed
    assert evaluated.overall_score == 1.0
    assert [check.name for check in evaluated.checks] == [
        "tool_called:add",
        "within_max_steps",
        "run_completed",
    ]
    assert evaluated.task_completion == evaluation.TaskCompletionMetrics(
        task_completed=True, steps_taken=3, expected_steps=4
    )
    assert evaluated.system_metrics is not None
    assert evaluated.system_metrics.total_tokens == 30
    assert evaluated.system_metrics.execution_time >= 0


def test_trajectory_that_skips_an_expected_tool_fails_that_check():
    runner, _, result = _calculator_run()
    evaluator = sdk.Evaluator(runner=runner)
    case = _CASE.model_copy(update={"expected_tools": ["add", "multiply"]})

    evaluated = evaluator.evaluate_trajectory(case, result)

    checks = {check.name: check for check in evaluated.checks}
    assert checks["tool_called:add"].passed
    assert not checks["tool_called:multiply"].passed
    assert checks["tool_called:multiply"].detail == (
        "multiply was not called; the run called ['add']."
    )
    assert not evaluated.passed
    assert evaluated.overall_score < 1.0


def test_trajectory_checks_the_step_limit_and_denied_calls():
    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}')),
        fakes.answer("I may not add."),
        policy=sdk.DenyAll(),
    )
    calculator = sdk.Agent(
        name="calculator", model=fakes.MODEL, tools=[fakes.add]
    )
    result = runner.run(calculator, _CASE.input)
    case = _CASE.model_copy(update={"max_steps": 2})

    evaluated = sdk.Evaluator(runner=runner).evaluate_trajectory(case, result)

    checks = {check.name: check for check in evaluated.checks}
    assert checks["tool_called:add"].detail == (
        "add was called, but its calls were denied."
    )
    assert not checks["within_max_steps"].passed
    assert checks["run_completed"].passed


def test_test_cases_are_not_collected_as_tests():
    assert sdk.TestCase.__test__ is False
