import genai
import pydantic
import pytest

from gamecrafters import sdk


def test_session_starts_empty():
    assert sdk.Session().get_messages() == []


def test_session_keeps_messages_as_models():
    session = sdk.Session(
        [
            genai.Message(role="user", content="Hi"),
            {"role": "assistant", "content": "Hello!"},
            sdk.UserMessage(content="Bye"),
        ]
    )

    assert session.get_messages() == [
        sdk.UserMessage(content="Hi"),
        sdk.AssistantMessage(content="Hello!"),
        sdk.UserMessage(content="Bye"),
    ]


def test_session_adds_messages_to_the_end():
    session = sdk.Session([sdk.UserMessage(content="Hi")])

    session.add_messages(
        [
            {"role": "assistant", "content": "Hello!"},
            sdk.UserMessage(content="Bye"),
        ]
    )

    assert session.get_messages() == [
        sdk.UserMessage(content="Hi"),
        sdk.AssistantMessage(content="Hello!"),
        sdk.UserMessage(content="Bye"),
    ]


def test_session_keeps_copies_of_the_messages_it_gets():
    message = sdk.UserMessage(content=[{"type": "text", "text": "Hi"}])
    session = sdk.Session([message])
    session.add_messages([message])

    assert isinstance(message.content, list)
    message.content[0]["text"] = "Bye"

    assert [
        stored.model_dump(exclude_none=True)
        for stored in session.get_messages()
    ] == [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}] * 2


def test_session_returns_copies_of_its_messages():
    session = sdk.Session([sdk.UserMessage(content="Hi")])

    session.get_messages()[0].content = "Bye"
    session.get_messages().clear()

    assert session.get_messages() == [sdk.UserMessage(content="Hi")]


def test_session_adds_no_messages_when_one_is_not_valid():
    session = sdk.Session([sdk.UserMessage(content="Hi")])

    with pytest.raises(pydantic.ValidationError, match="robot"):
        session.add_messages(
            [
                sdk.AssistantMessage(content="Hello!"),
                {"role": "robot", "content": "Beep."},
            ]
        )

    assert session.get_messages() == [sdk.UserMessage(content="Hi")]


def test_session_clear_removes_every_message():
    session = sdk.Session([sdk.UserMessage(content="Hi")])

    session.clear()

    assert session.get_messages() == []
