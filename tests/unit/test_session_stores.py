import asyncio
import json
import os
import pathlib
import subprocess
import sys
import textwrap
from typing import Any
import uuid

import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.sessions import sessions
from tests.unit import fakes

_ROOT = pathlib.Path(__file__).resolve().parents[2]
# The PostgreSQL tests run when this variable holds a connection string.
_POSTGRES_DSN = "AGENT_TEST_POSTGRES_DSN"

_HI = sdk.UserMessage(content="Hi")
_HELLO = sdk.AssistantMessage(content="Hello!")
_NAME = sdk.UserMessage(content="My name is Ada.")
_GREETING = sdk.AssistantMessage(content="Hello, Ada!")


@pytest.fixture(name="session", params=["memory", "file", "postgres"])
def _session(request, tmp_path):
    match request.param:
        case "memory":
            yield sdk.Session()
        case "file":
            yield sdk.FileSession(tmp_path / "session.json")
        case _:
            dsn = os.environ.get(_POSTGRES_DSN)
            if not dsn:
                pytest.skip(f"{_POSTGRES_DSN} is not set.")
            postgres = pytest.importorskip("gamecrafters.sdk.sessions.postgres")
            session_id = f"test-{uuid.uuid4().hex}"
            with postgres.PostgresSession.connect(dsn, session_id) as session:
                try:
                    yield session
                finally:
                    _delete_postgres_session(session)


def _delete_postgres_session(session):
    """Deletes a test session's row, which deletes its messages too."""
    connection = session._connection  # pylint: disable=protected-access
    with connection.transaction():
        connection.execute(
            "DELETE FROM agent_sessions WHERE session_id = %s",
            (session.session_id,),
        )


def test_new_session_is_empty_at_revision_0(session):
    assert session.read() == sdk.History(messages=[], revision=0)
    assert session.get_messages() == []


def test_append_adds_messages_and_raises_the_revision(session):
    assert session.append([_HI, _HELLO]) == 1
    assert session.append([{"role": "user", "content": "Bye"}]) == 2

    assert session.read() == sdk.History(
        messages=[_HI, _HELLO, sdk.UserMessage(content="Bye")], revision=2
    )


def test_append_at_the_read_revision_succeeds(session):
    session.append([_HI])
    history = session.read()

    assert session.append([_HELLO], revision=history.revision) == 2


def test_append_at_an_old_revision_fails_without_writing(session):
    session.append([_HI])
    session.append([_HELLO])

    with pytest.raises(sdk.SessionConflictError) as raised:
        session.append([_NAME], revision=1)

    assert raised.value.expected_revision == 1
    assert raised.value.actual_revision == 2
    assert "Read the session again and retry." in str(raised.value)
    assert session.read() == sdk.History(messages=[_HI, _HELLO], revision=2)


def test_append_of_no_messages_changes_nothing(session):
    session.append([_HI])

    assert session.append([]) == 1
    assert session.append([], revision=1) == 1
    assert session.read().revision == 1


def test_append_validates_every_message_before_writing(session):
    with pytest.raises(pydantic.ValidationError):
        session.append([_HI, {"role": "robot", "content": "Beep."}])

    assert session.read() == sdk.History(messages=[], revision=0)


def test_pop_turn_removes_the_last_turn(session):
    session.append([_HI, _HELLO, _NAME, _GREETING])

    assert session.pop_turn() == [_NAME, _GREETING]
    assert session.read() == sdk.History(messages=[_HI, _HELLO], revision=2)


def test_pop_turn_without_a_user_message_changes_nothing(session):
    session.append([sdk.SystemMessage(content="Be brief."), _HELLO])

    assert session.pop_turn() == []
    assert session.read().revision == 1


def test_clear_removes_every_message(session):
    session.append([_HI, _HELLO])

    session.clear()
    session.clear()

    assert session.read() == sdk.History(messages=[], revision=2)


def test_add_messages_appends_at_any_revision(session):
    session.add_messages([_HI])
    session.add_messages([_HELLO])

    assert session.get_messages() == [_HI, _HELLO]


def test_session_keeps_tool_calls_and_undeclared_fields(session):
    message = sdk.AssistantMessage.model_validate(
        {
            "role": "assistant",
            "tool_calls": [fakes.tool_call("call-1", "add", '{"a": 1}')],
            "provider_field": "kept",
        }
    )

    session.append([message])

    assert session.get_messages() == [message]


def test_session_shares_no_data_with_its_messages(session):
    parts: list[dict[str, Any]] = [{"type": "text", "text": "Look."}]
    session.append([sdk.UserMessage(content=parts)])
    parts[0]["text"] = "Changed."

    read = session.get_messages()
    assert isinstance(read[0].content, list)
    read[0].content[0]["text"] = "Changed again."

    assert session.get_messages() == [
        sdk.UserMessage(content=[{"type": "text", "text": "Look."}])
    ]


def test_async_forms_work_like_the_sync_ones(session):
    async def use():
        assert await session.aappend([_HI, _HELLO, _NAME]) == 1
        assert await session.apop_turn() == [_NAME]
        history = await session.aread()
        await session.aclear()
        return history, await session.aread()

    history, cleared = asyncio.run(use())

    assert history == sdk.History(messages=[_HI, _HELLO], revision=2)
    assert cleared == sdk.History(messages=[], revision=3)


def test_runs_continue_the_conversation_of_the_session(session):
    runner, fake = fakes.runner(
        fakes.answer("Hello, Ada!"), fakes.answer("You are Ada.")
    )
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)

    first = runner.run(assistant, "My name is Ada.", session=session)
    second = runner.run(assistant, "What is my name?", session=session)

    assert first.session_revision == 1
    assert second.session_revision == 2
    assert fake.requests[1]["messages"][:2] == [
        {"role": "user", "content": "My name is Ada."},
        {"role": "assistant", "content": "Hello, Ada!"},
    ]
    assert session.get_messages() == second.messages


def test_of_two_runs_at_once_one_fails_without_writing(session):
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)
    fake = fakes.FakeProvider(
        [fakes.answer("Second answer."), fakes.answer("First answer.")]
    )
    runner = sdk.Runner(fakes.client(fake))
    second = []

    def run_another_first(request_number):
        # While the first run waits for its answer, a second run continues
        # the same session and writes to it.
        if request_number == 1:
            second.append(runner.run(assistant, "Second.", session=session))

    fake.before_reply = run_another_first

    with pytest.raises(sdk.SessionConflictError):
        runner.run(assistant, "First.", session=session)

    assert session.get_messages() == [
        sdk.UserMessage(content="Second."),
        sdk.AssistantMessage(content="Second answer."),
    ]
    assert second[0].session_revision == 1
    assert session.read().revision == 1


def test_session_conflict_error_is_an_agent_error():
    error = sdk.SessionConflictError(1, 2)

    assert isinstance(error, sdk.AgentError)
    assert error.args == (1, 2)


def test_memory_session_starts_with_messages_at_revision_0():
    session = sdk.Session([_HI, {"role": "assistant", "content": "Hello!"}])

    assert session.read() == sdk.History(messages=[_HI, _HELLO], revision=0)


def test_file_session_writes_a_versioned_json_file(tmp_path):
    path = tmp_path / "conversations" / "ada.json"
    session = sdk.FileSession(path)

    session.append([_HI, _HELLO])

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "revision": 1,
        "messages": [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello!"},
        ],
    }
    assert sorted(item.name for item in path.parent.iterdir()) == [
        "ada.json",
        "ada.json.lock",
    ]


def test_file_session_times_out_while_another_holder_has_the_lock(tmp_path):
    path = tmp_path / "session.json"
    holder = sdk.FileSession(path)
    waiter = sdk.FileSession(path, lock_timeout=0.05)

    with holder._locked():  # pylint: disable=protected-access
        with pytest.raises(TimeoutError, match="Could not lock"):
            waiter.read()

    assert waiter.read().revision == 0


_OTHER_PROCESS_SCRIPT = textwrap.dedent("""
    import sys

    sys.path.insert(0, sys.argv[1])

    from gamecrafters import sdk
    from tests.unit import fakes

    session = sdk.FileSession(sys.argv[2])
    runner, _ = fakes.runner(fakes.answer("You are Ada."))
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)
    result = runner.run(assistant, "What is my name?", session=session)
    print(result.session_revision)
    """)


def test_file_session_continues_in_another_process(tmp_path):
    path = tmp_path / "session.json"
    runner, _ = fakes.runner(fakes.answer("Hello, Ada!"))
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)
    runner.run(assistant, "My name is Ada.", session=sdk.FileSession(path))

    other = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            _OTHER_PROCESS_SCRIPT,
            str(_ROOT),
            str(path),
        ],
        capture_output=True,
        check=True,
        text=True,
    )

    assert other.stdout.strip() == "2"
    assert sdk.FileSession(path).get_messages() == [
        _NAME,
        _GREETING,
        sdk.UserMessage(content="What is my name?"),
        sdk.AssistantMessage(content="You are Ada."),
    ]


def test_postgres_sessions_on_two_connections_check_revisions():
    dsn = os.environ.get(_POSTGRES_DSN)
    if not dsn:
        pytest.skip(f"{_POSTGRES_DSN} is not set.")
    postgres = pytest.importorskip("gamecrafters.sdk.sessions.postgres")
    session_id = f"test-{uuid.uuid4().hex}"
    with (
        postgres.PostgresSession.connect(dsn, session_id) as first,
        postgres.PostgresSession.connect(
            dsn, session_id, create_schema=False
        ) as second,
    ):
        try:
            revision = first.read().revision
            assert second.read().revision == revision

            first.append([_HI], revision=revision)
            with pytest.raises(sdk.SessionConflictError):
                second.append([_NAME], revision=revision)

            assert second.read() == sdk.History(messages=[_HI], revision=1)
        finally:
            _delete_postgres_session(first)


def test_last_turn_start_finds_the_last_user_message():
    assert sessions.last_turn_start([_HI, _HELLO, _NAME, _GREETING]) == 2
    assert sessions.last_turn_start([_HELLO]) is None
