"""Messages: the turns of a conversation, as pydantic models.

Each role of the OpenAI Chat Completions format has a model, which its `role`
field names: `SystemMessage`, `DeveloperMessage`, `UserMessage`,
`AssistantMessage`, and `ToolMessage`, all based on `BaseMessage`. `Message`
stands for any of them, so pydantic makes the model of a message's role when
it validates one. Results and sessions hold their messages as these models,
and `to_message` makes one from a genai message or from a dict in the OpenAI
format.

The models keep the fields that they do not declare, such as a provider's
extensions, so messages go back to the model as they came.

Typical usage:

    conversation = [
        sdk.UserMessage(content="My name is Ada."),
        sdk.AssistantMessage(content="Hello, Ada!"),
        sdk.UserMessage(content="What is my name?"),
    ]
    result = runner.run(assistant, conversation)

Lists of messages go to JSON and back through a `pydantic.TypeAdapter`:

    adapter = pydantic.TypeAdapter(list[sdk.Message])
    saved = adapter.dump_json(result.messages)
    conversation = adapter.validate_json(saved)
"""

from collections.abc import Mapping
import copy
from typing import Annotated, Any, Literal, TypeAlias

from genai.framework import chat
from genai.framework import converter
import pydantic

# The content of a message: its text, or a list of content parts in the OpenAI
# format, such as {"type": "text", "text": "..."} and
# {"type": "image_url", "image_url": {"url": "..."}}.
Content: TypeAlias = str | list[dict[str, Any]]


class BaseMessage(pydantic.BaseModel):
    """The base of the message models, which keep undeclared fields.

    It tells message models from other values, as in
    `isinstance(value, messages.BaseMessage)`. A message itself is a model of
    its role, such as `UserMessage`.
    """

    model_config = pydantic.ConfigDict(extra="allow")


class SystemMessage(BaseMessage):
    """Instructions that the model follows throughout the conversation.

    Attributes:
        role: "system".
        content: The instructions.
        name: The name of the participant who wrote the message, or None.
    """

    role: Literal["system"] = "system"
    content: Content
    name: str | None = None


class DeveloperMessage(BaseMessage):
    """Instructions from the application's developer.

    OpenAI's newer models take developer messages in place of system
    messages. genai's other providers send them as system instructions.

    Attributes:
        role: "developer".
        content: The instructions.
        name: The name of the participant who wrote the message, or None.
    """

    role: Literal["developer"] = "developer"
    content: Content
    name: str | None = None


class UserMessage(BaseMessage):
    """A message from the user.

    Attributes:
        role: "user".
        content: The text of the message, or its content parts, such as text
            and images.
        name: The name of the participant who wrote the message, or None.
    """

    role: Literal["user"] = "user"
    content: Content
    name: str | None = None


class AssistantMessage(BaseMessage):
    """A message from the model: its answer, or the tools that it calls.

    Attributes:
        role: "assistant".
        content: The text of the answer, or None when the message only calls
            tools.
        reasoning_content: The reasoning that the model produced before its
            answer, when the provider returns it.
        tool_calls: The tool calls that the model asked for, or None.
        refusal: The model's refusal, when it declined to answer.
        name: The name of the participant who wrote the message, or None.
    """

    role: Literal["assistant"] = "assistant"
    content: Content | None = None
    reasoning_content: str | None = None
    tool_calls: list[chat.ChatCompletionMessageToolCall] | None = None
    refusal: str | None = None
    name: str | None = None


class ToolMessage(BaseMessage):
    """The result of a tool call, which goes back to the model.

    Attributes:
        role: "tool".
        content: The result, usually as text or JSON text.
        tool_call_id: The ID of the tool call that the message answers.
        name: The name of the function that the call ran, or None.
    """

    role: Literal["tool"] = "tool"
    content: Content
    tool_call_id: str
    name: str | None = None


# Any message. Pydantic validates a message as the model of its `role`.
Message: TypeAlias = Annotated[
    SystemMessage
    | DeveloperMessage
    | UserMessage
    | AssistantMessage
    | ToolMessage,
    pydantic.Field(discriminator="role"),
]

# A message in any form that `to_message` takes: a message model, a genai
# message, or a dict in the OpenAI format. It names `BaseMessage` rather than
# the models of the roles, which a type checker can infer for a list of
# messages of several roles.
MessageLike: TypeAlias = BaseMessage | chat.Message | Mapping[str, Any]

_MESSAGE_ADAPTER: pydantic.TypeAdapter[Message] = pydantic.TypeAdapter(Message)


def to_message(message: MessageLike) -> Message:
    """Returns a message as a new model of its role.

    Args:
        message: A message model, a genai message, or a dict in the OpenAI
            format.

    Returns:
        A new message model, which shares no data with `message`.

    Raises:
        pydantic.ValidationError: The message is not a valid message of one of
            the roles.
    """
    if isinstance(message, BaseMessage):
        message = message.model_copy(deep=True)
    else:
        message = copy.deepcopy(converter.message_to_dict(message))
    return _MESSAGE_ADAPTER.validate_python(message)
