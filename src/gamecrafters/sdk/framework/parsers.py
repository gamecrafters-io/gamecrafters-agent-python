"""Output parsers: values from a model's messages, after `lib`'s parsers.

A parser reads a model's message, such as the last message of a run's
result, and returns a Python value: `StrOutputParser` the message's text,
`JsonOutputParser` the JSON value of its text, `PydanticOutputParser` an
instance of a pydantic model, and `ToolOutputParser` its tool calls. Runs
parse the answers of agents with an `output_type` with `PydanticOutputParser`.

The JSON parsers also read JSON that a Markdown code block holds, as models
often write it when a request asks for JSON without a `response_format`.

Typical usage:

    parser = sdk.JsonOutputParser()
    data = parser.parse(result.messages[-1])

A parser of a pydantic model returns its instances:

    class Capital(pydantic.BaseModel):
        country: str
        city: str

    capital = sdk.PydanticOutputParser(Capital).parse(message)
"""

import abc
import json
import re
from typing import Any, Generic, TypeVar, override

from genai.framework import converter
import pydantic

from gamecrafters.sdk.framework import messages as messages_lib

_T = TypeVar("_T")
_ModelT = TypeVar("_ModelT", bound=pydantic.BaseModel)

# A Markdown code block that is the whole text, such as "```json\n{}\n```".
_CODE_BLOCK = re.compile(r"\A\s*```[\w+-]*[ \t]*\n(.*?)\n?```\s*\Z", re.DOTALL)


class OutputParser(abc.ABC, Generic[_T]):
    """A parser of a model's messages into values of one type.

    Parsers take messages of any role, such as the last message of a run's
    `messages`, though they are made for the model's.
    """

    @abc.abstractmethod
    def parse(self, message: messages_lib.Message) -> _T:
        """Returns the value that a model's message holds.

        Args:
            message: A message of the model.

        Returns:
            The value.

        Raises:
            ValueError: The message does not hold a value of the parser's
                type.
        """


class StrOutputParser(OutputParser[str]):
    """A parser that returns the text of a message."""

    @override
    def parse(self, message: messages_lib.Message) -> str:
        """Returns the text of a message.

        Args:
            message: A message of the model.

        Returns:
            The message's text, or the texts of its text parts joined by
            newlines. A message that only calls tools has an empty text.
        """
        return converter.content_text(message.content)


class JsonOutputParser(OutputParser[Any]):
    """A parser that returns the JSON value of a message's text."""

    @override
    def parse(self, message: messages_lib.Message) -> Any:
        """Returns the JSON value of a message's text.

        Args:
            message: A message of the model.

        Returns:
            The value, as `json.loads` returns it.

        Raises:
            json.JSONDecodeError: The text is not JSON. It is a `ValueError`.
        """
        return json.loads(_json_text(message))


class PydanticOutputParser(OutputParser[_ModelT]):
    """A parser that returns an instance of a pydantic model.

    Attributes:
        model_class: The pydantic model class whose JSON the message holds.
    """

    def __init__(self, model_class: type[_ModelT]):
        """Initializes the parser.

        Args:
            model_class: The pydantic model class whose JSON the message
                holds.
        """
        self.model_class = model_class

    @override
    def parse(self, message: messages_lib.Message) -> _ModelT:
        """Returns the instance of the model that a message's text holds.

        Args:
            message: A message of the model.

        Returns:
            The instance.

        Raises:
            pydantic.ValidationError: The text is not JSON of the model. It
                is a `ValueError`.
        """
        return self.model_class.model_validate_json(_json_text(message))


class ToolOutputParser(OutputParser[list[dict[str, Any]]]):
    """A parser that returns the tool calls of a message."""

    @override
    def parse(self, message: messages_lib.Message) -> list[dict[str, Any]]:
        """Returns the tool calls of a message, with their arguments parsed.

        Args:
            message: A message of the model.

        Returns:
            A dict per call, in order, with the call's `tool_call_id`, its
            `args` as a dict, and the `function_name`. A message that calls
            no tools, such as one of another role, gives an empty list.

        Raises:
            ValueError: The arguments of a call are not a JSON object.
        """
        if not isinstance(message, messages_lib.AssistantMessage):
            return []
        return [
            {
                "tool_call_id": call.id,
                "args": converter.parse_arguments(call.function.arguments),
                "function_name": call.function.name,
            }
            for call in message.tool_calls or ()
        ]


def _json_text(message: messages_lib.Message) -> str:
    """Returns a message's text, without a code block around it."""
    text = converter.content_text(message.content)
    block = _CODE_BLOCK.match(text)
    return text if block is None else block.group(1)
