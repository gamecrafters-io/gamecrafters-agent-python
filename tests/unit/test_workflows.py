import asyncio
from typing import Any

from genai.utilities import tooling
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.framework import messages
from tests.unit import fakes


class _Review(pydantic.BaseModel):
    """A draft that a workflow writes until it is long enough."""

    draft: str = ""
    approved: bool = False


def _review_workflow(**options):
    workflow = sdk.Workflow(_Review, name="review", **options)

    @workflow.step()
    def write(state: _Review) -> dict[str, Any]:
        return {"draft": state.draft + "More text. "}

    @workflow.step("check")
    def check_length(state: _Review) -> dict[str, Any]:
        return {"approved": len(state.draft) > 20}

    workflow.connect(sdk.START, "write")
    workflow.connect("write", "check")
    workflow.connect(
        "check",
        ["write", sdk.END],
        condition=lambda state: sdk.END if state.approved else "write",
    )
    return workflow


def test_workflow_runs_steps_until_the_end():
    result = _review_workflow().run(_Review())

    assert result.state == _Review(
        draft="More text. More text. ", approved=True
    )
    assert [step.step_id for step in result.steps] == [
        "write",
        "check",
        "write",
        "check",
    ]
    assert result.name == "review"


def test_workflow_records_a_snapshot_after_every_step():
    result = _review_workflow().run(_Review())

    assert [step.state for step in result.steps] == [
        _Review(draft="More text. "),
        _Review(draft="More text. ", approved=False),
        _Review(draft="More text. More text. "),
        _Review(draft="More text. More text. ", approved=True),
    ]
    for step in result.steps:
        assert step.started_at <= step.ended_at
        assert step.run_id is None


def test_workflow_result_comes_back_from_json():
    result = _review_workflow().run(_Review())

    loaded = sdk.WorkflowResult[_Review].model_validate_json(
        result.model_dump_json()
    )

    assert loaded == result
    assert isinstance(loaded.state, _Review)


def test_workflow_with_a_cycle_stops_at_its_step_limit():
    sink = sdk.InMemoryTraceSink()
    workflow = sdk.Workflow(_Review, max_steps=5)
    workflow.add_step("write", lambda state: {"draft": state.draft + "x"})
    workflow.connect(sdk.START, "write")
    workflow.connect("write", "write")

    with pytest.raises(sdk.StepLimitExceededError, match="limit of 5 steps"):
        workflow.run(_Review(), trace_sinks=[sink])

    events = sink.events
    assert [event.event_type for event in events].count("step.completed") == 5
    assert events[-1].event_type == "workflow.failed"
    assert events[-1].data["error_type"] == "StepLimitExceededError"


def test_step_limit_error_is_a_workflow_error():
    assert issubclass(sdk.StepLimitExceededError, sdk.WorkflowError)
    assert issubclass(sdk.WorkflowError, sdk.AgentError)


def test_step_that_returns_an_unknown_field_fails():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: {"title": "Draft"})
    workflow.connect(sdk.START, "write")
    workflow.connect("write", sdk.END)

    with pytest.raises(sdk.WorkflowError, match=r"\['title'\]"):
        workflow.run(_Review())


def test_step_changes_are_validated():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: {"approved": "maybe"})
    workflow.connect(sdk.START, "write")
    workflow.connect("write", sdk.END)

    with pytest.raises(pydantic.ValidationError, match="approved"):
        workflow.run(_Review())


def test_step_that_returns_none_changes_nothing():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("look", lambda state: None)
    workflow.connect(sdk.START, "look")
    workflow.connect("look", sdk.END)

    result = workflow.run(_Review(draft="Kept."))

    assert result.state == _Review(draft="Kept.")


def test_condition_must_pick_one_of_its_targets():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: None)
    workflow.connect(sdk.START, "write")
    workflow.connect(
        "write", ["write", sdk.END], condition=lambda state: "publish"
    )

    with pytest.raises(sdk.WorkflowError, match="picked 'publish'"):
        workflow.run(_Review())


def test_workflow_needs_a_transition_from_every_step_it_reaches():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: None)

    with pytest.raises(sdk.WorkflowError, match="from the start"):
        workflow.run(_Review())

    workflow.connect(sdk.START, "write")

    with pytest.raises(sdk.WorkflowError, match="from step 'write'"):
        workflow.run(_Review())


@pytest.mark.parametrize(
    ("source", "targets", "message"),
    [
        (sdk.END, "write", "has no transition"),
        ("publish", "write", "No step has the ID 'publish'"),
        ("write", "publish", "No step has the ID 'publish'"),
        ("write", ["write", sdk.END], "needs a condition"),
        ("write", [], "needs a target"),
    ],
)
def test_connect_checks_its_steps(source, targets, message):
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: None)

    with pytest.raises(ValueError, match=message):
        workflow.connect(source, targets)


def test_steps_need_free_ids():
    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", lambda state: None)

    for step_id in ("write", sdk.START, sdk.END, ""):
        with pytest.raises(ValueError):
            workflow.add_step(step_id, lambda state: None)


def test_workflow_rejects_a_step_limit_below_one():
    with pytest.raises(ValueError, match="max_steps must be at least 1"):
        sdk.Workflow(_Review, max_steps=0)


def test_async_steps_run_in_both_forms():
    async def write(state: _Review) -> dict[str, Any]:
        del state  # Unused.
        await asyncio.sleep(0)
        return {"draft": "Async.", "approved": True}

    workflow = sdk.Workflow(_Review)
    workflow.add_step("write", write)
    workflow.connect(sdk.START, "write")
    workflow.connect("write", sdk.END)

    assert workflow.run(_Review()).state.draft == "Async."
    assert asyncio.run(workflow.arun(_Review())).state.draft == "Async."


def test_arun_gives_the_same_result_as_run():
    expected = _review_workflow().run(_Review())

    result = asyncio.run(_review_workflow().arun(_Review()))

    assert result.state == expected.state
    assert [step.state for step in result.steps] == [
        step.state for step in expected.steps
    ]


def test_workflow_emits_workflow_and_step_events():
    sink = sdk.InMemoryTraceSink()

    result = _review_workflow().run(
        _Review(), trace_sinks=[sink], tags=["docs"]
    )

    events = sink.events
    assert [event.event_type for event in events] == [
        "workflow.started",
        *["step.started", "step.completed"] * 4,
        "workflow.completed",
    ]
    assert {event.run_id for event in events} == {result.run_id}
    assert {event.trace_id for event in events} == {result.trace_id}
    assert all(event.tags == ["docs"] for event in events)
    assert events[1].data == {"step_id": "write", "index": 0}
    assert events[1].parent_span_id == result.run_id
    assert events[-1].data["step_count"] == 4


class _Answer(pydantic.BaseModel):
    """A question and an agent's answer to it."""

    question: str
    answer: str = ""


def test_agent_step_runs_an_agent_as_a_child_of_the_workflow():
    sink = sdk.InMemoryTraceSink()
    runner, fake = fakes.runner(fakes.answer("Paris."), trace_sinks=[sink])
    geographer = sdk.Agent(name="geographer", model=fakes.MODEL)
    workflow = sdk.Workflow(_Answer, name="quiz")
    workflow.add_agent_step(
        "ask",
        runner,
        geographer,
        input=lambda state: state.question,
        output=lambda state, result: {"answer": result.final_output},
    )
    workflow.connect(sdk.START, "ask")
    workflow.connect("ask", sdk.END)

    result = workflow.run(
        _Answer(question="What is the capital of France?"),
        trace_sinks=[sink],
    )

    assert result.state.answer == "Paris."
    assert fake.requests[0]["messages"] == [
        {"role": "user", "content": "What is the capital of France?"}
    ]
    (step,) = result.steps
    assert step.run_id is not None
    agent_events = [
        event for event in sink.events if event.run_id == step.run_id
    ]
    assert agent_events[0].event_type == "run.started"
    assert agent_events[0].parent_run_id == result.run_id
    assert agent_events[0].trace_id == result.trace_id


def test_agent_step_in_an_async_workflow_uses_arun():
    runner, _ = fakes.runner(fakes.answer("Paris."))
    geographer = sdk.Agent(name="geographer", model=fakes.MODEL)
    workflow = sdk.Workflow(_Answer)
    workflow.add_agent_step(
        "ask",
        runner,
        geographer,
        input=lambda state: state.question,
        output=lambda state, result: {"answer": result.final_output},
    )
    workflow.connect(sdk.START, "ask")
    workflow.connect("ask", sdk.END)

    result = asyncio.run(workflow.arun(_Answer(question="France?")))

    assert result.state.answer == "Paris."


class _AgentState(pydantic.BaseModel):
    """The state of `lib`'s agent: the conversation and its last response."""

    messages: list[sdk.Message] = []
    calls_tools: bool = False


def _lib_agent_workflow(client, calculator):
    """Rebuilds `lib`'s agent: prepare the messages, call the model, run the
    tools, and call the model again until it answers."""
    tools = tooling.Tools(calculator.tools)
    workflow = sdk.Workflow(_AgentState, name="lib-agent")

    @workflow.step()
    def prepare(state: _AgentState) -> dict[str, Any]:
        return {"messages": list(state.messages)}

    @workflow.step()
    def call_model(state: _AgentState) -> dict[str, Any]:
        response = client.chat.completions.create(
            model=calculator.model,
            messages=[
                message.model_dump(exclude_none=True)
                for message in state.messages
            ],
            tools=tools,
        )
        message = messages.to_message(response.choices[0].message)
        return {
            "messages": [*state.messages, message],
            "calls_tools": bool(getattr(message, "tool_calls", None)),
        }

    @workflow.step()
    def run_tools(state: _AgentState) -> dict[str, Any]:
        last = state.messages[-1]
        assert isinstance(last, sdk.AssistantMessage)
        results = tools.execute_tool(last.tool_calls or [])
        return {
            "messages": [
                *state.messages,
                *(messages.to_message(result) for result in results),
            ]
        }

    workflow.connect(sdk.START, "prepare")
    workflow.connect("prepare", "call_model")
    workflow.connect(
        "call_model",
        ["run_tools", sdk.END],
        condition=lambda state: "run_tools" if state.calls_tools else sdk.END,
    )
    workflow.connect("run_tools", "call_model")
    return workflow


def test_workflow_that_rebuilds_lib_s_agent_matches_runner_run():
    def replies():
        return [
            fakes.calls_tools(
                fakes.tool_call("call-1", "add", '{"a": 2, "b": 3}')
            ),
            fakes.calls_tools(
                fakes.tool_call("call-2", "add", '{"a": 5, "b": 4}')
            ),
            fakes.answer("2 + 3 + 4 = 9"),
        ]

    calculator = sdk.Agent(
        name="calculator", model=fakes.MODEL, tools=[fakes.add]
    )
    runner, runner_fake = fakes.runner(*replies())
    workflow_fake = fakes.FakeProvider(replies())
    workflow = _lib_agent_workflow(fakes.client(workflow_fake), calculator)

    expected = runner.run(calculator, "What is 2 + 3 + 4?")
    result = workflow.run(
        _AgentState(messages=[sdk.UserMessage(content="What is 2 + 3 + 4?")])
    )

    assert result.state.messages == expected.messages
    assert workflow_fake.requests == runner_fake.requests
