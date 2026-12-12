import asyncio
import os

import pydantic
import pytest

from gamecrafters import sdk

# A provider's live tests run only when one of its API key variables is set.
# AGENT_TEST_<PROVIDER>_MODEL, such as AGENT_TEST_OPENAI_MODEL, overrides the
# model they use.
_PROVIDERS = {
    "anthropic": (("ANTHROPIC_API_KEY",), "claude-haiku-5-5"),
    "deepseek": (("DEEPSEEK_API_KEY",), "deepseek-flash"),
    "google": (("GEMINI_API_KEY", "GOOGLE_API_KEY"), "gemini-flash-latest"),
    "openai": (("OPENAI_API_KEY",), "gpt-5-mini"),
}


def _models():
    models = []
    for provider_key, (variables, default_model) in _PROVIDERS.items():
        model = os.environ.get(
            f"AGENT_TEST_{provider_key.upper()}_MODEL", default_model
        )
        has_key = any(os.environ.get(variable) for variable in variables)
        models.append(
            pytest.param(
                f"{provider_key}/{model}",
                id=provider_key,
                marks=pytest.mark.skipif(
                    not has_key, reason=f"{' or '.join(variables)} is not set"
                ),
            )
        )
    return models


_MODELS = _models()


def get_weather(city: str) -> dict[str, str | int]:
    """Returns the current weather in a city.

    Args:
        city: The city's name.
    """
    return {"city": city, "forecast": "sunny", "celsius": 21}


@pytest.mark.parametrize("model", _MODELS)
def test_run_answers_with_a_tool(model):
    assistant = sdk.Agent(
        name="assistant",
        model=model,
        instructions="Answer in one sentence.",
        tools=[get_weather],
    )

    result = sdk.Runner().run(
        assistant, "Use the tool: what is the weather in Paris?"
    )

    assert result.status == "completed"
    assert any(
        isinstance(message, sdk.ToolMessage) for message in result.new_messages
    )
    assert result.final_output is not None
    answer = result.final_output.lower()
    assert "21" in answer or "sunny" in answer
    assert result.usage is not None
    assert result.usage.total_tokens > 0


@pytest.mark.parametrize("model", _MODELS)
def test_arun_continues_a_session(model):
    assistant = sdk.Agent(
        name="assistant", model=model, instructions="Answer in one sentence."
    )
    runner = sdk.Runner()
    session = sdk.Session()

    async def converse():
        await runner.arun(assistant, "My name is Ada.", session=session)
        return await runner.arun(assistant, "What is my name?", session=session)

    result = asyncio.run(converse())

    assert "ada" in result.final_output.lower()


class _Capital(pydantic.BaseModel):
    """A country's capital city."""

    country: str
    city: str


@pytest.mark.parametrize("model", _MODELS)
def test_run_answers_in_its_output_type(model):
    geographer = sdk.Agent(
        name="geographer",
        model=model,
        instructions="Answer with the country and its capital city.",
        output_type=_Capital,
    )

    result = sdk.Runner().run(geographer, "What is the capital of France?")

    assert isinstance(result.final_output, _Capital)
    assert result.final_output.city.lower() == "paris"


def _text(events):
    return "".join(
        event.delta for event in events if isinstance(event, sdk.TextDeltaEvent)
    )


@pytest.mark.parametrize("model", _MODELS)
def test_stream_runs_tools_and_ends_with_the_result(model):
    assistant = sdk.Agent(
        name="assistant",
        model=model,
        instructions="Answer in one sentence.",
        tools=[get_weather],
    )

    events = list(
        sdk.Runner().stream(
            assistant, "Use the tool: what is the weather in Paris?"
        )
    )

    assert isinstance(events[-1], sdk.RunResultEvent)
    result = events[-1].result
    assert result.status == "completed"
    assert any(isinstance(event, sdk.ToolCallEvent) for event in events)
    assert any(isinstance(event, sdk.ToolResultEvent) for event in events)
    assert result.final_output
    assert _text(events).endswith(result.final_output)


@pytest.mark.parametrize("model", _MODELS)
def test_astream_yields_the_answer_as_it_arrives(model):
    assistant = sdk.Agent(
        name="assistant", model=model, instructions="Answer in one sentence."
    )

    async def collect():
        return [
            event
            async for event in sdk.Runner().astream(
                assistant, "Name a primary color."
            )
        ]

    events = asyncio.run(collect())

    assert isinstance(events[-1], sdk.RunResultEvent)
    assert _text(events) == events[-1].result.final_output
