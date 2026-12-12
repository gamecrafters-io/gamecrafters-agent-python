import json

import pydantic
import pytest

from gamecrafters import sdk
from tests.unit import fakes


class Capital(pydantic.BaseModel):
    """The answer of a geographer."""

    country: str
    city: str


_PARIS = '{"country": "France", "city": "Paris"}'


def _answer(content):
    return sdk.AssistantMessage(content=content)


def _calls(*calls):
    """Returns a model message that calls tools, given (id, name, arguments)."""
    return sdk.AssistantMessage(
        tool_calls=[
            fakes.tool_call(call_id, name, arguments)
            for call_id, name, arguments in calls
        ]
    )


def test_str_output_parser_returns_the_text_of_a_message():
    parser = sdk.StrOutputParser()

    assert parser.parse(_answer("Paris.")) == "Paris."
    assert (
        parser.parse(
            _answer(
                [
                    {"type": "text", "text": "Paris"},
                    {"type": "image_url", "image_url": {"url": "x.png"}},
                    {"type": "text", "text": "is the capital."},
                ]
            )
        )
        == "Paris\nis the capital."
    )
    # A message that only calls tools has no text.
    assert parser.parse(_calls(("call-1", "add", "{}"))) == ""


@pytest.mark.parametrize(
    "content",
    [
        _PARIS,
        f"```json\n{_PARIS}\n```",
        f"```\n{_PARIS}\n```",
        f"  ```json\n{_PARIS}```\n",
    ],
)
def test_json_output_parser_returns_the_json_value_of_the_text(content):
    assert sdk.JsonOutputParser().parse(_answer(content)) == {
        "country": "France",
        "city": "Paris",
    }


def test_json_output_parser_returns_any_json_value():
    parser = sdk.JsonOutputParser()

    assert parser.parse(_answer("[1, 2]")) == [1, 2]
    assert parser.parse(_answer('"Paris"')) == "Paris"
    assert parser.parse(_answer('{"code": "```py\\nx\\n```"}')) == {
        "code": "```py\nx\n```"
    }


@pytest.mark.parametrize(
    "content",
    [
        "Paris.",
        f"Here is the JSON:\n```json\n{_PARIS}\n```",
        None,
    ],
)
def test_json_output_parser_refuses_text_that_is_not_json(content):
    with pytest.raises(json.JSONDecodeError):
        sdk.JsonOutputParser().parse(_answer(content))


def test_pydantic_output_parser_returns_an_instance_of_its_model():
    parser = sdk.PydanticOutputParser(Capital)

    capital = parser.parse(_answer(f"```json\n{_PARIS}\n```"))

    assert parser.model_class is Capital
    assert capital == Capital(country="France", city="Paris")


@pytest.mark.parametrize("content", ['{"country": "France"}', "Paris.", None])
def test_pydantic_output_parser_refuses_text_of_another_shape(content):
    with pytest.raises(pydantic.ValidationError):
        sdk.PydanticOutputParser(Capital).parse(_answer(content))


def test_tool_output_parser_returns_the_tool_calls_of_a_message():
    message = _calls(
        ("call-1", "add", '{"a": 1, "b": 2}'),
        ("call-2", "now", ""),
    )

    assert sdk.ToolOutputParser().parse(message) == [
        {
            "tool_call_id": "call-1",
            "args": {"a": 1, "b": 2},
            "function_name": "add",
        },
        {"tool_call_id": "call-2", "args": {}, "function_name": "now"},
    ]
    assert sdk.ToolOutputParser().parse(_answer("Paris.")) == []
    assert sdk.ToolOutputParser().parse(sdk.UserMessage(content="Hi")) == []


def test_tool_output_parser_refuses_arguments_that_are_not_an_object():
    with pytest.raises(ValueError, match="must be a JSON object"):
        sdk.ToolOutputParser().parse(_calls(("call-1", "add", "[1, 2]")))


def test_output_parser_takes_parsers_of_other_kinds():
    class WordCount(sdk.OutputParser[int]):
        """A parser that counts the words of a message."""

        def parse(self, message):
            return len(sdk.StrOutputParser().parse(message).split())

    with pytest.raises(TypeError, match="abstract"):
        # pylint: disable-next=abstract-class-instantiated
        sdk.OutputParser()  # type: ignore[abstract]
    assert WordCount().parse(_answer("Paris is the capital.")) == 4


def test_parsers_read_the_last_message_of_a_result():
    runner, _ = fakes.runner(fakes.answer(_PARIS))
    assistant = sdk.Agent(name="assistant", model=fakes.MODEL)

    result = runner.run(assistant, "Answer in JSON.")

    assert sdk.JsonOutputParser().parse(result.messages[-1]) == {
        "country": "France",
        "city": "Paris",
    }
    assert sdk.StrOutputParser().parse(result.messages[0]) == "Answer in JSON."


def test_run_reads_an_output_type_from_a_code_block():
    runner, _ = fakes.runner(fakes.answer(f"```json\n{_PARIS}\n```"))
    geographer = sdk.Agent(
        name="geographer", model=fakes.MODEL, output_type=Capital
    )

    result = runner.run(geographer, "What is the capital of France?")

    assert result.final_output == Capital(country="France", city="Paris")
