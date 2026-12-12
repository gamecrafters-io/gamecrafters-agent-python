import genai
import pydantic
import pytest

from gamecrafters import sdk


def _no_op() -> None:
    """Does nothing."""


def test_agent_needs_only_a_name_and_a_model():
    assistant = sdk.Agent(name="assistant", model="openai/gpt-5-mini")

    assert assistant.instructions is None
    assert assistant.tools == []
    assert assistant.model_settings == {}


def test_agent_keeps_its_tools():
    decorated = genai.tool(_no_op)
    definition = {"type": "web_search"}

    assistant = sdk.Agent(
        name="assistant",
        model="openai/gpt-5-mini",
        tools=[_no_op, decorated, definition],
    )

    assert assistant.tools[0] is _no_op
    assert assistant.tools[1] is decorated
    assert assistant.tools[2] == definition


def test_agents_do_not_share_their_tools_or_model_settings():
    first = sdk.Agent(name="first", model="openai/gpt-5-mini")
    second = sdk.Agent(name="second", model="openai/gpt-5-mini")

    first.model_settings["temperature"] = 0.2

    assert first.tools is not second.tools
    assert second.model_settings == {}


def test_agent_keeps_any_sequence_of_tools_as_a_list():
    tools = (_no_op, {"type": "web_search"})

    assistant = sdk.Agent(
        name="assistant", model="openai/gpt-5-mini", tools=tools
    )

    assert assistant.tools == [_no_op, {"type": "web_search"}]
    assert isinstance(assistant.tools, list)


def test_agent_rejects_a_field_that_it_does_not_have():
    with pytest.raises(pydantic.ValidationError, match="instruction"):
        sdk.Agent(  # type: ignore[call-arg]
            name="assistant", model="openai/gpt-5-mini", instruction="Hi."
        )


def test_agent_rejects_a_field_of_the_wrong_type():
    with pytest.raises(pydantic.ValidationError, match="model"):
        sdk.Agent(name="assistant", model=None)  # type: ignore[arg-type]


def test_agent_takes_keyword_arguments_only():
    with pytest.raises(TypeError):
        sdk.Agent("assistant", "openai/gpt-5-mini")  # type: ignore[call-arg]  # pylint: disable=too-many-function-args
