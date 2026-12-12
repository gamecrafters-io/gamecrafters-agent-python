import asyncio

import pydantic
import pytest

from gamecrafters import sdk
from tests.unit import fakes


class _Capital(pydantic.BaseModel):
    """A country's capital city."""

    country: str
    city: str


_PARIS = '{"country": "France", "city": "Paris"}'


def _geographer(**fields):
    return sdk.Agent(
        name="geographer", model=fakes.MODEL, output_type=_Capital, **fields
    )


def test_output_type_goes_as_the_response_format():
    runner, fake = fakes.runner(fakes.answer(_PARIS))

    runner.run(_geographer(), "What is the capital of France?")

    response_format = fake.requests[0]["response_format"]
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]["schema"]
    assert sorted(schema["properties"]) == ["city", "country"]


def test_run_validates_the_answer_into_the_output_type():
    runner, _ = fakes.runner(fakes.answer(_PARIS))

    result = runner.run(_geographer(), "What is the capital of France?")

    assert result.status == "completed"
    assert result.final_output == _Capital(country="France", city="Paris")
    assert result.messages[-1] == sdk.AssistantMessage(content=_PARIS)


def test_arun_validates_the_answer_into_the_output_type():
    runner, _ = fakes.runner(fakes.answer(_PARIS))

    result = asyncio.run(
        runner.arun(_geographer(), "What is the capital of France?")
    )

    assert result.final_output == _Capital(country="France", city="Paris")


def test_invalid_answer_raises_and_leaves_the_session_unchanged():
    runner, _ = fakes.runner(fakes.answer("Paris, of course."))
    conversation: list[sdk.Message] = [
        sdk.UserMessage(content="Hi"),
        sdk.AssistantMessage(content="Hello!"),
    ]
    session = sdk.Session(conversation)

    with pytest.raises(pydantic.ValidationError, match="Invalid JSON"):
        runner.run(
            _geographer(), "What is the capital of France?", session=session
        )

    assert session.read() == sdk.History(messages=conversation, revision=0)


def test_answer_with_missing_fields_raises():
    runner, _ = fakes.runner(fakes.answer('{"country": "France"}'))

    with pytest.raises(pydantic.ValidationError, match="city"):
        runner.run(_geographer(), "What is the capital of France?")


def test_output_agent_that_does_not_complete_has_no_final_output():
    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "add", '{"a": 1, "b": 2}')),
        max_turns=1,
    )

    result = runner.run(_geographer(tools=[fakes.add]), "Add, then answer.")

    assert result.status == "max_turns_exceeded"
    assert result.final_output is None


def test_output_type_and_response_format_setting_conflict():
    runner, fake = fakes.runner(fakes.answer(_PARIS))
    geographer = _geographer(
        model_settings={"response_format": {"type": "json_object"}}
    )

    with pytest.raises(TypeError, match="output_type and"):
        runner.run(geographer, "What is the capital of France?")

    assert not fake.requests


def test_final_output_comes_back_from_json_as_a_dict():
    runner, _ = fakes.runner(fakes.answer(_PARIS))
    result = runner.run(_geographer(), "What is the capital of France?")

    loaded = sdk.RunResult.model_validate_json(result.model_dump_json())

    assert loaded.agent is None
    assert loaded.final_output == {"country": "France", "city": "Paris"}
    assert _Capital.model_validate(loaded.final_output) == result.final_output
