import genai
from genai.framework import chat
import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.framework import messages


def _picture():
    return {
        "role": "user",
        "content": [
            {
                "type": "image_url",
                "image_url": {"url": "https://example.com/cat.png"},
            }
        ],
    }


@pytest.mark.parametrize(
    ("message", "model"),
    [
        ({"role": "system", "content": "Be brief."}, sdk.SystemMessage),
        ({"role": "developer", "content": "Be brief."}, sdk.DeveloperMessage),
        ({"role": "user", "content": "Hi"}, sdk.UserMessage),
        ({"role": "assistant", "content": "Hello!"}, sdk.AssistantMessage),
        (
            {"role": "tool", "tool_call_id": "call-1", "content": "5"},
            sdk.ToolMessage,
        ),
    ],
)
def test_to_message_makes_the_model_of_the_role(message, model):
    result = messages.to_message(message)

    assert isinstance(result, model)
    assert isinstance(result, messages.BaseMessage)
    assert result.model_dump(exclude_none=True) == message


def test_to_message_takes_a_genai_message():
    tool_call = chat.ChatCompletionMessageToolCall(
        id="call-1",
        function=chat.Function(name="add", arguments='{"a": 2, "b": 3}'),
        extra_content={"google": {"thought_signature": "c2lnbmF0dXJl"}},
    )
    message = genai.Message(
        role="assistant", reasoning_content="I add.", tool_calls=[tool_call]
    )

    assert messages.to_message(message) == sdk.AssistantMessage(
        reasoning_content="I add.", tool_calls=[tool_call]
    )


def test_to_message_keeps_fields_that_the_models_do_not_declare():
    message = {"role": "assistant", "audio": {"id": "audio-1"}}

    result = messages.to_message(message)

    assert result.model_dump(exclude_none=True) == message


def test_to_message_shares_no_data_with_the_message():
    picture = _picture()
    model = sdk.UserMessage(content=_picture()["content"])

    from_dict = messages.to_message(picture)
    from_model = messages.to_message(model)
    picture["content"][0]["image_url"]["url"] = "https://example.com/dog.png"
    assert isinstance(model.content, list)
    model.content[0]["image_url"]["url"] = "https://example.com/dog.png"

    assert from_dict.model_dump(exclude_none=True) == _picture()
    assert from_model.model_dump(exclude_none=True) == _picture()


def test_to_message_rejects_an_unknown_role():
    with pytest.raises(pydantic.ValidationError, match="robot"):
        messages.to_message({"role": "robot", "content": "Beep."})


def test_to_message_rejects_a_message_without_a_required_field():
    with pytest.raises(pydantic.ValidationError, match="tool_call_id"):
        messages.to_message({"role": "tool", "content": "5"})


def test_messages_go_to_json_and_back():
    conversation: list[sdk.Message] = [
        sdk.UserMessage(content="What is 2 + 3?"),
        sdk.AssistantMessage(
            tool_calls=[
                chat.ChatCompletionMessageToolCall(
                    id="call-1",
                    function=chat.Function(
                        name="add", arguments='{"a": 2, "b": 3}'
                    ),
                )
            ]
        ),
        sdk.ToolMessage(tool_call_id="call-1", name="add", content="5"),
        sdk.AssistantMessage(content="2 + 3 = 5"),
    ]
    adapter = pydantic.TypeAdapter(list[sdk.Message])

    assert adapter.validate_json(adapter.dump_json(conversation)) == (
        conversation
    )
