import asyncio
import json
import pathlib
import subprocess
import sys
import textwrap
from typing import Any, override

import genai
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.utilities import tools as tools_lib
from tests.unit import fakes

_ROOT = pathlib.Path(__file__).resolve().parents[2]


class _Janitor:
    """An agent with a tool that needs approval, and the paths it deleted."""

    def __init__(self):
        self.deleted: list[str] = []

        @sdk.tool_metadata(requires_approval=True, risk_level="high")
        def delete_file(path: str) -> str:
            """Deletes a file.

            Args:
                path: The file.
            """
            self.deleted.append(path)
            return f"Deleted {path}."

        self.agent = sdk.Agent(
            name="janitor",
            model=fakes.MODEL,
            tools=[delete_file, fakes.add],
        )


def _deletes(*paths):
    return fakes.calls_tools(
        *(
            fakes.tool_call(
                f"call-{index}", "delete_file", json.dumps({"path": path})
            )
            for index, path in enumerate(paths, start=1)
        )
    )


class _RecordingPolicy(sdk.ToolPolicy):
    """A policy that allows every call and keeps what it saw."""

    def __init__(self):
        self.contexts: list[sdk.ToolCallContext] = []

    @override
    def evaluate(self, context):
        self.contexts.append(context)
        return sdk.ToolDecision.allow()


def test_tool_metadata_defaults_to_low_risk_without_approval():
    assert sdk.ToolMetadata() == sdk.ToolMetadata(
        risk_level="low", requires_approval=False, category=None
    )
    assert tools_lib.get_tool_metadata(fakes.add) == sdk.ToolMetadata()


def test_tool_metadata_attaches_to_functions_and_genai_tools():
    @sdk.tool_metadata(requires_approval=True, category="files")
    @genai.tool(description="Removes a file.")
    def remove(path: str) -> str:
        return path

    @genai.tool(description="Moves a file.")
    @sdk.tool_metadata(risk_level="medium")
    def move(path: str) -> str:
        return path

    assert tools_lib.get_tool_metadata(remove) == sdk.ToolMetadata(
        requires_approval=True, category="files"
    )
    assert tools_lib.get_tool_metadata(move).risk_level == "medium"


def test_tool_metadata_rejects_unknown_risk_levels():
    level: Any = "extreme"

    with pytest.raises(pydantic.ValidationError):
        sdk.tool_metadata(risk_level=level)


def test_allow_all_is_the_default_policy():
    runner = sdk.Runner(fakes.client(fakes.FakeProvider([])))

    assert isinstance(runner.policy, sdk.AllowAll)


def test_policy_sees_the_call_with_validated_arguments():
    policy = _RecordingPolicy()
    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}')),
        fakes.answer("3"),
        policy=policy,
    )
    calculator = sdk.Agent(
        name="calculator",
        model=fakes.MODEL,
        tools=[fakes.add],
        tags=["math"],
        metadata={"team": "numbers"},
    )

    result = runner.run(calculator, "What is 1 + 2?", tags=["test"])

    assert len(policy.contexts) == 1
    context = policy.contexts[0]
    assert context.agent is calculator
    assert context.tool_call_id == "call-1"
    assert context.tool_name == "add"
    assert context.arguments == {"a": 1, "b": 2}
    assert context.tool_metadata == sdk.ToolMetadata()
    assert context.messages == result.messages[:2]
    assert context.run_id == result.run_id
    assert context.trace_id == result.trace_id
    assert context.tags == ["math", "test"]
    assert context.metadata == {"team": "numbers"}


def test_deny_all_answers_each_call_with_the_denial():
    janitor = _Janitor()
    runner, fake = fakes.runner(
        _deletes("a.log"),
        fakes.answer("I may not delete files."),
        policy=sdk.DenyAll(),
    )

    result = runner.run(janitor.agent, "Delete a.log.")

    assert not janitor.deleted
    assert result.status == "completed"
    assert result.final_output == "I may not delete files."
    denial = fake.requests[1]["messages"][-1]
    assert denial["role"] == "tool"
    assert denial["tool_call_id"] == "call-1"
    assert json.loads(denial["content"]) == {
        "error": "Tool call denied by policy",
        "reason": "No tool may run.",
    }
    assert [step.type for step in result.steps] == [
        "model_response",
        "tool_call",
        "model_response",
    ]
    assert fakes.tool_outcomes(result) == ["denied"]


def test_allow_list_runs_only_the_listed_tools():
    janitor = _Janitor()
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}'),
            fakes.tool_call("call-2", "delete_file", '{"path": "a.log"}'),
        ),
        fakes.answer("Added, but not deleted."),
        policy=sdk.AllowList(["add"]),
    )

    result = runner.run(janitor.agent, "Add, then delete a.log.")

    assert not janitor.deleted
    tool_messages = fake.requests[1]["messages"][-2:]
    assert tool_messages[0]["content"] == "3"
    assert json.loads(tool_messages[1]["content"])["reason"] == (
        "The tool is not on the allowlist."
    )
    assert fakes.tool_outcomes(result) == ["completed", "denied"]


@pytest.mark.parametrize(
    ("answer", "deleted"),
    [
        (True, ["a.log"]),
        (False, []),
        (sdk.ToolDecision.deny("Not today."), []),
    ],
)
def test_require_approval_asks_the_callback(answer, deleted):
    janitor = _Janitor()
    asked: list[str] = []

    def approve(context):
        asked.append(context.tool_name)
        return answer

    runner, _ = fakes.runner(
        _deletes("a.log"),
        fakes.answer("Done."),
        policy=sdk.RequireApproval(approve),
    )

    runner.run(janitor.agent, "Delete a.log.")

    assert asked == ["delete_file"]
    assert janitor.deleted == deleted


def test_require_approval_runs_tools_that_need_no_approval():
    asked: list[str] = []

    def approve(context: sdk.ToolCallContext) -> bool:
        asked.append(context.tool_name)
        return True

    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}')),
        fakes.answer("3"),
        policy=sdk.RequireApproval(approve),
    )

    result = runner.run(_Janitor().agent, "What is 1 + 2?")

    assert not asked
    assert fakes.tool_outcomes(result) == ["completed"]


def test_require_approval_awaits_async_callbacks():
    async def approve(context):
        await asyncio.sleep(0)
        return context.arguments["path"] == "a.log"

    for run in ("sync", "async"):
        janitor = _Janitor()
        runner, _ = fakes.runner(
            _deletes("a.log", "b.log"),
            fakes.answer("Done."),
            policy=sdk.RequireApproval(approve),
        )
        if run == "sync":
            runner.run(janitor.agent, "Delete both.")
        else:
            asyncio.run(runner.arun(janitor.agent, "Delete both."))

        assert janitor.deleted == ["a.log"], run


def test_require_approval_rejects_answers_that_are_not_decisions():
    callback: Any = lambda context: "yes"
    runner, _ = fakes.runner(
        _deletes("a.log"), policy=sdk.RequireApproval(callback)
    )

    with pytest.raises(TypeError, match="must return a bool or a ToolDecision"):
        runner.run(_Janitor().agent, "Delete a.log.")


def test_policy_that_returns_no_decision_fails_the_run():
    class _Broken(sdk.ToolPolicy):
        @override
        def evaluate(self, context):
            return True

    runner, _ = fakes.runner(_deletes("a.log"), policy=_Broken())

    with pytest.raises(TypeError, match="must return a ToolDecision"):
        runner.run(_Janitor().agent, "Delete a.log.")


def test_deferred_calls_end_the_run_with_pending_calls():
    janitor = _Janitor()
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}'),
            fakes.tool_call("call-2", "delete_file", '{"path": "a.log"}'),
        ),
        policy=sdk.RequireApproval(),
    )

    result = runner.run(janitor.agent, "Add, then delete a.log.")

    assert not janitor.deleted
    assert len(fake.requests) == 1
    assert result.status == "requires_input"
    assert result.final_output is None
    assert result.pending_tool_calls == [
        sdk.PendingToolCall(
            tool_call_id="call-2",
            name="delete_file",
            arguments={"path": "a.log"},
            reason="The tool requires approval.",
        )
    ]
    assert [message.role for message in result.new_messages] == [
        "assistant",
        "tool",
    ]


def test_resume_runs_the_approved_calls_and_denies_the_rest():
    janitor = _Janitor()
    runner, fake = fakes.runner(
        _deletes("a.log", "b.log"),
        fakes.answer("Deleted a.log only."),
        policy=sdk.RequireApproval(),
    )
    paused = runner.run(janitor.agent, "Delete a.log and b.log.")

    result = runner.resume(
        janitor.agent,
        paused,
        {"call-1": True, "call-2": sdk.ToolDecision.deny("Keep b.log.")},
    )

    assert janitor.deleted == ["a.log"]
    assert result.status == "completed"
    assert result.final_output == "Deleted a.log only."
    assert result.run_id == paused.run_id
    assert result.pending_tool_calls == []
    assert [step.type for step in result.steps] == [
        "model_response",
        "tool_call",
        "tool_call",
        "model_response",
    ]
    assert fakes.tool_outcomes(result) == ["completed", "denied"]
    tool_messages = fake.requests[1]["messages"][-2:]
    assert tool_messages[0]["content"] == "Deleted a.log."
    assert json.loads(tool_messages[1]["content"])["reason"] == "Keep b.log."


def test_aresume_goes_on_without_blocking():
    janitor = _Janitor()
    runner, _ = fakes.runner(
        _deletes("a.log"),
        fakes.answer("Deleted."),
        policy=sdk.RequireApproval(),
    )
    paused = runner.run(janitor.agent, "Delete a.log.")

    result = asyncio.run(
        runner.aresume(janitor.agent, paused, {"call-1": True})
    )

    assert janitor.deleted == ["a.log"]
    assert result.status == "completed"


@pytest.mark.parametrize(
    ("decisions", "message"),
    [
        ({}, "No decision for the pending tool calls"),
        ({"call-1": True, "call-9": True}, "No pending tool call has the IDs"),
        (
            {"call-1": sdk.ToolDecision.defer()},
            "defers it again",
        ),
    ],
)
def test_resume_checks_the_decisions(decisions, message):
    janitor = _Janitor()
    runner, _ = fakes.runner(_deletes("a.log"), policy=sdk.RequireApproval())
    paused = runner.run(janitor.agent, "Delete a.log.")

    with pytest.raises(ValueError, match=message):
        runner.resume(janitor.agent, paused, decisions)

    assert not janitor.deleted


def test_resume_refuses_a_run_that_does_not_require_input():
    runner, _ = fakes.runner(fakes.answer("Hello!"))
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)
    result = runner.run(assistant, "Hi")

    with pytest.raises(ValueError, match="status 'completed'"):
        runner.resume(assistant, result, {})


def test_resume_writes_the_rest_of_the_run_to_its_session():
    janitor = _Janitor()
    runner, _ = fakes.runner(
        _deletes("a.log"),
        fakes.answer("Deleted."),
        policy=sdk.RequireApproval(),
    )
    session = sdk.Session()
    paused = runner.run(janitor.agent, "Delete a.log.", session=session)

    assert session.get_messages() == [sdk.UserMessage(content="Delete a.log.")]
    assert paused.session_revision == 1

    result = runner.resume(
        janitor.agent, paused, {"call-1": True}, session=session
    )

    assert session.get_messages() == result.messages
    assert result.session_revision == 2


def test_resume_fails_when_the_session_changed_since_the_pause():
    janitor = _Janitor()
    runner, _ = fakes.runner(
        _deletes("a.log"),
        fakes.answer("Deleted."),
        policy=sdk.RequireApproval(),
    )
    session = sdk.Session()
    paused = runner.run(janitor.agent, "Delete a.log.", session=session)
    session.add_messages([sdk.UserMessage(content="Never mind.")])

    with pytest.raises(sdk.SessionConflictError) as raised:
        runner.resume(janitor.agent, paused, {"call-1": True}, session=session)

    assert (raised.value.expected_revision, raised.value.actual_revision) == (
        1,
        2,
    )
    assert not janitor.deleted


def test_resume_with_a_session_refuses_a_run_that_had_none():
    janitor = _Janitor()
    runner, _ = fakes.runner(_deletes("a.log"), policy=sdk.RequireApproval())
    paused = runner.run(janitor.agent, "Delete a.log.")

    with pytest.raises(ValueError, match="had no session"):
        runner.resume(
            janitor.agent, paused, {"call-1": True}, session=sdk.Session()
        )


_RESUME_SCRIPT = textwrap.dedent("""
    import json
    import pathlib
    import sys

    sys.path.insert(0, sys.argv[1])

    from gamecrafters import sdk
    from tests.unit import fakes

    deleted = []

    @sdk.tool_metadata(requires_approval=True)
    def delete_file(path: str) -> str:
        '''Deletes a file.

        Args:
            path: The file.
        '''
        deleted.append(path)
        return f"Deleted {path}."

    janitor = sdk.Agent(
        name="janitor", model=fakes.MODEL, tools=[delete_file, fakes.add]
    )
    runner, _ = fakes.runner(
        fakes.answer("Deleted a.log."), policy=sdk.RequireApproval()
    )
    paused = sdk.RunResult.model_validate_json(
        pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")
    )
    result = runner.resume(janitor, paused, {"call-1": True, "call-2": False})
    print(json.dumps({"deleted": deleted, "status": result.status}))
    """)


def test_deferred_run_resumes_in_another_process(tmp_path):
    janitor = _Janitor()
    runner, _ = fakes.runner(
        _deletes("a.log", "b.log"), policy=sdk.RequireApproval()
    )
    paused = runner.run(janitor.agent, "Delete a.log and b.log.")
    saved = tmp_path / "paused.json"
    saved.write_text(paused.model_dump_json(), encoding="utf-8")

    resumed = subprocess.run(
        [sys.executable, "-I", "-c", _RESUME_SCRIPT, str(_ROOT), str(saved)],
        capture_output=True,
        check=True,
        text=True,
    )

    assert json.loads(resumed.stdout) == {
        "deleted": ["a.log"],
        "status": "completed",
    }
    assert not janitor.deleted
